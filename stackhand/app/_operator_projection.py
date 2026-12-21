"""Trace step projection and top-level task digest builders for ``/api/operator/traces/{trace_id}``."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from stackhand.app._operator_schemas import (
    OperatorTaskDigestResponse,
    OperatorTraceStepResponse,
)
from stackhand.app.metrics import (
    classify_tool_name,
    coerce_binary_flag,
    extract_measured_gpu_seconds,
    extract_ttft_ns,
    extract_usage_counts,
    is_non_neg_int,
    resolve_event_utc,
)
from stackhand.observability.contracts import normalize_role_name
from stackhand.observability.redaction import scrub_private_keys_value
from stackhand.observability.safe_log import contains_secret_or_forbidden_material

_SAFE_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
_MSG_TYPE_TO_ROLE: dict[str, str] = {
    "system": "system",
    "human": "user",
    "user": "user",
    "ai": "assistant",
    "assistant": "assistant",
    "tool": "tool",
}
_CARD_PUBLIC_FIELDS = (
    "server_name",
    "short_desc",
    "tags",
    "tags_short_desc",
    "consent_text",
    "revision",
    "wait_id",
    "operation_id",
)
_STRUCTURED_NON_RAW_KINDS = frozenset(
    {"model.started", "model.finished", "tool.started", "tool.finished", "tool.rejected", "message"}
)


def scrub_private_keys_only(value: Any) -> Any:
    """Recursively scrub ONLY raw SSH/PEM private key blocks and explicit private-key dict fields.

    Used exclusively inside ``/api/operator/traces/{trace_id}`` so testers can inspect unredacted
    thinking, prompts, replies, tool args/results/wire_str, first_problem, cards, stand IPs,
    hostnames, file paths, and error texts verbatim.
    """
    return scrub_private_keys_value(value)


def parse_first_problem(raw: Any) -> dict[str, Any] | str | None:
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        return dict(scrub_private_keys_only(dict(raw)))
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, Mapping):
                return dict(scrub_private_keys_only(dict(parsed)))
            if isinstance(parsed, str) and parsed.strip():
                return str(scrub_private_keys_only(parsed))
        except ValueError:
            pass
        return str(scrub_private_keys_only(raw))
    return None


def extract_model_input_messages(payload: Mapping[str, Any]) -> list[dict[str, Any]] | None:
    raw_input = payload.get("input")
    in_msgs = raw_input.get("messages") if isinstance(raw_input, Mapping) else None
    raw_http = payload.get("sent_http_json")
    http_msgs = raw_http.get("messages") if isinstance(raw_http, Mapping) else None

    source_msgs: list[Any] | None = None
    if isinstance(in_msgs, list) and len(in_msgs) > 0:
        source_msgs = in_msgs
    elif isinstance(http_msgs, list) and len(http_msgs) > 0:
        source_msgs = http_msgs

    if source_msgs is None:
        return None

    normalized: list[dict[str, Any]] = []
    for item in source_msgs:
        if not isinstance(item, Mapping):
            continue
        cleaned = scrub_private_keys_only(dict(item))
        if not isinstance(cleaned, dict):
            continue
        raw_role = cleaned.get("role")
        if not (isinstance(raw_role, str) and raw_role.strip()):
            raw_type = cleaned.get("type")
            if isinstance(raw_type, str) and raw_type.strip():
                t_low = raw_type.strip().lower()
                cleaned["role"] = _MSG_TYPE_TO_ROLE.get(t_low, t_low)
        normalized.append(cleaned)
    return normalized or None


def safe_code(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped or not _SAFE_ERROR_CODE_RE.fullmatch(stripped):
        return None
    if contains_secret_or_forbidden_material(stripped):
        return None
    return stripped


def project_safe_trace_step(
    ev: Mapping[str, Any],
    *,
    mdv_by_key: Mapping[tuple[str, str, str], Mapping[str, Any]],
    verified_span_ids: set[str] | None,
    phoenix_trace_url: str | None,
    phoenix_span_urls: Mapping[str, str] | None = None,
) -> OperatorTraceStepResponse:
    """Project ONE journal event into a rich tester-grade trace step (PEM-only scrubbed)."""
    kind = str(ev["kind"])
    p = ev["payload"] if isinstance(ev.get("payload"), Mapping) else {}
    eff_utc, _ = resolve_event_utc(ev)

    norm_role: str | None = None
    if isinstance(ev.get("role"), str):
        try:
            norm_role = normalize_role_name(ev["role"])
        except ValueError:
            norm_role = None

    dur_ns = ev.get("duration_ns")
    if not is_non_neg_int(dur_ns) and kind == "model.finished" and is_non_neg_int(p.get("elapsed_ns")):
        dur_ns = int(p["elapsed_ns"])
    dur_ms = (float(dur_ns) / 1e6) if is_non_neg_int(dur_ns) else None

    tool_name: str | None = None
    tool_class: str | None = None
    outcome: str | None = None
    status: str | None = None
    http_status: int | None = None
    error_code: str | None = None
    error_subcode: str | None = None
    reject_reason: str | None = None
    ttft_ms: float | None = None
    ttft_missing_reason: str | None = None
    gpu_seconds: float | None = None
    gpu_complete: bool | None = None
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    format_valid: bool | None = None
    fmt_json: bool | None = None
    fmt_schema: bool | None = None
    executed: bool | None = None
    ssh_outcome: str | None = None
    add_step: str | None = None
    escalation_kind: str | None = None
    close_reason: str | None = None

    # U-P15 rich structured fields (PEM-only scrubbed)
    thinking: str | None = None
    model_output: dict[str, Any] | None = None
    model_input_messages: list[dict[str, Any]] | None = None
    tool_args: dict[str, Any] | None = None
    tool_result: Any | None = None
    tool_wire_str: str | None = None
    tool_error: dict[str, Any] | None = None
    first_problem: dict[str, Any] | str | None = None
    message_kind: str | None = None
    message_content: dict[str, Any] | str | None = None
    raw_payload: dict[str, Any] | None = None

    mcid_raw = ev.get("model_call_id")
    mdv_lookup = (
        mdv_by_key.get((str(ev["scope_kind"]), str(ev["scope_id"]), str(mcid_raw)))
        if mcid_raw
        else None
    )

    if kind in ("tool.started", "tool.finished", "tool.rejected"):
        raw_tname = p.get("name")
        if isinstance(raw_tname, str) and raw_tname.strip():
            scrubbed_tname = str(scrub_private_keys_only(raw_tname.strip()))
            tool_name = scrubbed_tname
            tool_class = classify_tool_name(tool_name, p.get("tool_class"))
        raw_args = p.get("args") if ("args" in p and p.get("args") is not None) else p.get("arguments")
        if isinstance(raw_args, Mapping):
            tool_args = dict(scrub_private_keys_only(dict(raw_args)))
        elif raw_args is not None:
            tool_args = {"_raw": scrub_private_keys_only(raw_args)}

        if kind == "tool.finished":
            outcome = safe_code(p.get("outcome"))
            executed = bool(p.get("executed", True))
            if "result" in p and p.get("result") is not None:
                tool_result = scrub_private_keys_only(p["result"])
            if isinstance(p.get("wire_str"), str):
                tool_wire_str = str(scrub_private_keys_only(p["wire_str"]))
            err_obj = p.get("error")
            if isinstance(err_obj, Mapping):
                error_code = safe_code(err_obj.get("code"))
                error_subcode = safe_code(err_obj.get("subcode"))
                tool_error = dict(scrub_private_keys_only(dict(err_obj)))
            elif isinstance(err_obj, str) and err_obj.strip():
                tool_error = {"message": str(scrub_private_keys_only(err_obj))}
        elif kind == "tool.rejected":
            outcome = "rejected"
            executed = False
            reject_reason = safe_code(p.get("reason"))
            fv_r = coerce_binary_flag(p.get("format_valid"))
            fj_r = coerce_binary_flag(p.get("fmt_json"))
            fs_r = coerce_binary_flag(p.get("fmt_schema"))
            format_valid = fv_r if isinstance(fv_r, bool) else None
            fmt_json = fj_r if isinstance(fj_r, bool) else None
            fmt_schema = fs_r if isinstance(fs_r, bool) else None
            first_problem = parse_first_problem(p.get("first_problem"))
            if first_problem is None and mdv_lookup is not None:
                first_problem = parse_first_problem(mdv_lookup.get("first_problem"))
            if p:
                raw_payload = dict(scrub_private_keys_only(dict(p)))

    elif kind == "model.started":
        model_input_messages = extract_model_input_messages(p)
        if model_input_messages is None and p:
            raw_payload = dict(scrub_private_keys_only(dict(p)))

    elif kind == "model.finished":
        status = safe_code(p.get("status"))
        raw_http = p.get("http_status")
        if isinstance(raw_http, int) and not isinstance(raw_http, bool):
            http_status = raw_http
        ttft_ns_val, ttft_miss = extract_ttft_ns(p)
        if ttft_ns_val is not None:
            ttft_ms = ttft_ns_val / 1e6
        else:
            ttft_missing_reason = safe_code(ttft_miss)
        gpu_seconds = extract_measured_gpu_seconds(p)
        if isinstance(p.get("gpu_complete"), bool):
            gpu_complete = bool(p["gpu_complete"])
        elif gpu_seconds is not None:
            gpu_complete = True
        prompt_eval_count, eval_count = extract_usage_counts(p)

        raw_out = p.get("output")
        if isinstance(raw_out, Mapping):
            model_output = dict(scrub_private_keys_only(dict(raw_out)))
        raw_think = p.get("thinking")
        if raw_think is None and isinstance(raw_out, Mapping):
            raw_think = raw_out.get("thinking")
        if isinstance(raw_think, str) and raw_think != "":
            thinking = str(scrub_private_keys_only(raw_think))

        first_problem = parse_first_problem(p.get("first_problem"))
        if mdv_lookup is not None:
            fv = coerce_binary_flag(mdv_lookup.get("format_valid"))
            fj = coerce_binary_flag(mdv_lookup.get("fmt_json"))
            fs = coerce_binary_flag(mdv_lookup.get("fmt_schema"))
            ex = coerce_binary_flag(mdv_lookup.get("executed"))
            format_valid = fv if isinstance(fv, bool) else None
            fmt_json = fj if isinstance(fj, bool) else None
            fmt_schema = fs if isinstance(fs, bool) else None
            executed = ex if isinstance(ex, bool) else None
            if first_problem is None:
                first_problem = parse_first_problem(mdv_lookup.get("first_problem"))
        elif int(ev.get("schema_version", 2)) < 2:
            fv_leg = coerce_binary_flag(p.get("format_valid"))
            format_valid = fv_leg if isinstance(fv_leg, bool) else None

        if status != "ok" and p:
            compact_err_p = {
                k: v for k, v in p.items() if k not in ("input", "sent_http_json") and v is not None
            }
            if compact_err_p:
                raw_payload = dict(scrub_private_keys_only(compact_err_p))

    elif kind == "message":
        pub_kind_raw = p.get("public_kind")
        pub_kind = str(pub_kind_raw).strip() if isinstance(pub_kind_raw, str) and pub_kind_raw.strip() else "message"
        if pub_kind == "card":
            message_kind = "card"
            card_obj = {k: p[k] for k in _CARD_PUBLIC_FIELDS if k in p}
            message_content = dict(scrub_private_keys_only(card_obj))
        elif pub_kind == "question":
            message_kind = "question"
            q_obj = {k: p[k] for k in ("text", "options", "wait_id") if k in p}
            message_content = dict(scrub_private_keys_only(q_obj))
        else:
            raw_speaker = p.get("speaker") or p.get("author") or p.get("role")
            speaker = (
                str(raw_speaker).strip()
                if isinstance(raw_speaker, str) and raw_speaker.strip()
                else "message"
            )
            message_kind = speaker
            msg_obj: dict[str, Any] = {"speaker": speaker, "text": p.get("text", "")}
            for opt_k in ("message_id", "step", "close_reason"):
                if p.get(opt_k) is not None:
                    msg_obj[opt_k] = p[opt_k]
            message_content = dict(scrub_private_keys_only(msg_obj))

    elif kind == "model.preflight":
        outcome = "sent" if p.get("sent") is True else "rejected"
        reject_reason = safe_code(p.get("reason"))

    elif kind == "agent.finished":
        res_obj = p.get("result")
        raw_out_a = p.get("outcome") or (res_obj.get("action") if isinstance(res_obj, Mapping) else None)
        outcome = safe_code(raw_out_a)
        raw_ek = p.get("escalation_kind") or (res_obj.get("kind") if isinstance(res_obj, Mapping) else None)
        escalation_kind = safe_code(raw_ek)
        close_reason = safe_code(p.get("close_reason"))

    elif kind == "ssh.attempt":
        ssh_outcome = safe_code(p.get("outcome"))
        outcome = ssh_outcome
        error_code = safe_code(p.get("error_code"))

    elif kind == "add.step":
        add_step = safe_code(p.get("step"))
        outcome = safe_code(p.get("outcome"))
        error_code = safe_code(p.get("code"))

    elif kind == "turn.finished":
        outcome = safe_code(p.get("outcome"))
        first_problem = parse_first_problem(p.get("first_problem"))

    elif kind == "request.finished":
        outcome = safe_code(p.get("outcome"))
        close_reason = safe_code(p.get("close_reason"))

    elif kind == "session.closed":
        close_reason = safe_code(p.get("reason"))
        outcome = close_reason

    elif kind == "feedback":
        outcome = safe_code(p.get("rating"))

    elif kind == "system.error":
        outcome = "error"
        error_code = safe_code(p.get("code"))

    if kind not in _STRUCTURED_NON_RAW_KINDS and p:
        raw_payload = dict(scrub_private_keys_only(dict(p)))
        if first_problem is None and "first_problem" in p:
            first_problem = parse_first_problem(p.get("first_problem"))

    raw_span_id = ev.get("span_id")
    span_id = str(raw_span_id).strip() if raw_span_id is not None and str(raw_span_id).strip() else None
    parent_span_id = str(ev["parent_span_id"]) if ev.get("parent_span_id") is not None else None
    phx_span_verified: bool | None = None
    phx_span_url: str | None = None
    if span_id is not None:
        lower_sid = span_id.lower()
        if verified_span_ids is not None:
            phx_span_verified = lower_sid in verified_span_ids
        if phoenix_trace_url is not None:
            if phoenix_span_urls is not None and lower_sid in phoenix_span_urls:
                phx_span_url = phoenix_span_urls[lower_sid]
            else:
                phx_span_url = phoenix_trace_url

    return OperatorTraceStepResponse(
        event_id=str(ev["event_id"]),
        seq=int(ev["seq"]),
        kind=kind,
        observed_at_utc=eff_utc,
        role=norm_role,
        turn_id=str(ev["turn_id"]) if ev.get("turn_id") is not None else None,
        run_id=str(ev["run_id"]) if ev.get("run_id") is not None else None,
        call_id=str(ev["call_id"]) if ev.get("call_id") is not None else None,
        parent_call_id=str(ev["parent_call_id"]) if ev.get("parent_call_id") is not None else None,
        model_call_id=str(ev["model_call_id"]) if ev.get("model_call_id") is not None else None,
        attempt_no=int(ev["attempt_no"]) if isinstance(ev.get("attempt_no"), int) else None,
        span_id=span_id,
        parent_span_id=parent_span_id,
        duration_ms=dur_ms,
        duration_reason=safe_code(ev.get("duration_reason")),
        is_fixture=bool(ev.get("is_fixture", False) or p.get("is_fixture") is True),
        tool_name=tool_name,
        tool_class=tool_class,
        outcome=outcome,
        status=status,
        http_status=http_status,
        error_code=error_code,
        error_subcode=error_subcode,
        reject_reason=reject_reason,
        ttft_ms=ttft_ms,
        ttft_missing_reason=ttft_missing_reason,
        gpu_seconds=gpu_seconds,
        gpu_complete=gpu_complete,
        prompt_eval_count=prompt_eval_count,
        eval_count=eval_count,
        format_valid=format_valid,
        fmt_json=fmt_json,
        fmt_schema=fmt_schema,
        executed=executed,
        ssh_outcome=ssh_outcome,
        add_step=add_step,
        escalation_kind=escalation_kind,
        close_reason=close_reason,
        phoenix_span_verified=phx_span_verified,
        phoenix_span_url=phx_span_url,
        thinking=thinking,
        model_output=model_output,
        model_input_messages=model_input_messages,
        tool_args=tool_args,
        tool_result=tool_result,
        tool_wire_str=tool_wire_str,
        tool_error=tool_error,
        first_problem=first_problem,
        message_kind=message_kind,
        message_content=message_content,
        raw_payload=raw_payload,
    )


def build_task_digest(
    norm_events: Sequence[Mapping[str, Any]],
    steps: Sequence[OperatorTraceStepResponse],
    *,
    gpu_hourly_rate_usd: float | None,
) -> OperatorTaskDigestResponse:
    """Build PEM-scrubbed top-level task digest over a trace's ordered SQLite events."""
    user_prompts: list[str] = []
    seen_prompts: set[str] = set()
    questions_asked: list[str] = []
    seen_questions: set[str] = set()
    cards_shown: list[dict[str, Any]] = []
    agents_invoked: list[str] = []
    seen_agents: set[str] = set()

    last_assistant_msg: str | None = None
    last_answer_tool_reply: str | None = None
    last_agent_reply: str | None = None

    tool_keys: set[tuple[str, str, str, str]] = set()
    started_att: dict[tuple[str, str, str, int], Mapping[str, Any]] = {}
    finished_att: dict[tuple[str, str, str, int], Mapping[str, Any]] = {}

    for ev in norm_events:
        kind = str(ev["kind"])
        p = ev["payload"] if isinstance(ev.get("payload"), Mapping) else {}
        sk = str(ev["scope_kind"])
        sid = str(ev["scope_id"])

        if kind in (
            "turn.started",
            "turn.finished",
            "agent.started",
            "agent.finished",
            "model.started",
            "model.finished",
            "tool.started",
            "tool.finished",
            "tool.rejected",
        ):
            raw_r = ev.get("role")
            if isinstance(raw_r, str) and raw_r.strip():
                try:
                    nr = normalize_role_name(raw_r)
                except ValueError:
                    nr = None
                if nr is not None and nr not in seen_agents:
                    seen_agents.add(nr)
                    agents_invoked.append(nr)

        if kind == "message":
            pub_kind = str(p.get("public_kind") or "message").strip().lower()
            if pub_kind == "card":
                card_obj = {k: p[k] for k in _CARD_PUBLIC_FIELDS if k in p}
                cards_shown.append(dict(scrub_private_keys_only(card_obj)))
            elif pub_kind == "question":
                q_txt = p.get("text")
                if isinstance(q_txt, str) and q_txt.strip():
                    cleaned_q = str(scrub_private_keys_only(q_txt))
                    if cleaned_q not in seen_questions:
                        seen_questions.add(cleaned_q)
                        questions_asked.append(cleaned_q)
            else:
                speaker = str(p.get("speaker") or p.get("author") or p.get("role") or "").strip().lower()
                m_txt = p.get("text")
                if isinstance(m_txt, str) and m_txt.strip():
                    cleaned_m = str(scrub_private_keys_only(m_txt))
                    if speaker == "user":
                        if cleaned_m not in seen_prompts:
                            seen_prompts.add(cleaned_m)
                            user_prompts.append(cleaned_m)
                    elif speaker == "assistant":
                        last_assistant_msg = cleaned_m

        elif kind in ("tool.started", "tool.finished"):
            cid = str(ev["call_id"]) if ev.get("call_id") else str(ev["event_id"])
            rid = str(ev["run_id"]) if ev.get("run_id") else ""
            tool_keys.add((sk, sid, rid, cid))

            tname = p.get("name")
            raw_targs = p.get("args")
            targs: Mapping[str, Any] = raw_targs if isinstance(raw_targs, Mapping) else {}
            if tname == "ask-user":
                ask_txt = targs.get("text") or targs.get("question")
                if isinstance(ask_txt, str) and ask_txt.strip():
                    cleaned_ask = str(scrub_private_keys_only(ask_txt))
                    if cleaned_ask not in seen_questions:
                        seen_questions.add(cleaned_ask)
                        questions_asked.append(cleaned_ask)
            elif tname in ("answer-user", "reject"):
                rep_txt = targs.get("text") or targs.get("message") or targs.get("reason")
                if isinstance(rep_txt, str) and rep_txt.strip():
                    last_answer_tool_reply = str(scrub_private_keys_only(rep_txt))

        elif kind == "agent.finished":
            res_obj = p.get("result")
            if isinstance(res_obj, Mapping) and res_obj.get("action") in ("answer", "reject"):
                a_txt = res_obj.get("text")
                if isinstance(a_txt, str) and a_txt.strip():
                    last_agent_reply = str(scrub_private_keys_only(a_txt))

        elif kind in ("model.started", "model.finished"):
            mcid = str(ev["model_call_id"]) if ev.get("model_call_id") else str(ev["event_id"])
            att_no = int(ev["attempt_no"]) if isinstance(ev.get("attempt_no"), int) else 1
            akey = (sk, sid, mcid, att_no)
            if kind == "model.started":
                started_att[akey] = ev
            else:
                finished_att[akey] = ev

    final_reply = last_assistant_msg or last_answer_tool_reply or last_agent_reply

    # Format retries & error steps over projected steps (consistent with mdv join!)
    ev_by_id = {str(e["event_id"]): e for e in norm_events}
    retry_keys: set[tuple[str, str, str, str]] = set()
    errors_count = 0

    for st in steps:
        raw_ev = ev_by_id.get(st.event_id)
        sk = str(raw_ev["scope_kind"]) if raw_ev is not None else ""
        sid = str(raw_ev["scope_id"]) if raw_ev is not None else ""
        rid = st.run_id or ""

        if (st.kind == "turn.finished" and st.outcome == "retry") or (
            st.kind == "tool.rejected" and (st.format_valid is False or st.reject_reason != "limit")
        ):
            retry_keys.add((sk, sid, rid, st.turn_id or st.event_id))
        elif st.kind == "model.finished" and st.format_valid is False:
            retry_keys.add((sk, sid, rid, st.turn_id or st.model_call_id or st.event_id))

        is_err = (
            (st.kind == "tool.finished" and st.outcome == "error")
            or st.kind == "tool.rejected"
            or (st.kind == "model.finished" and st.status is not None and st.status != "ok")
            or (
                st.kind == "ssh.attempt"
                and (
                    (st.ssh_outcome is not None and st.ssh_outcome != "ok")
                    or (st.outcome is not None and st.outcome != "ok")
                )
            )
            or st.kind == "system.error"
            or (
                st.kind == "add.step"
                and st.outcome is not None
                and (st.outcome.startswith("failed") or st.outcome == "error")
            )
        )
        if is_err:
            errors_count += 1

    # Single-source GPU seconds & USD cost over unique physical model attempts (RD-003)
    all_att = set(started_att.keys()) | set(finished_att.keys())
    unterminated_att = len(set(started_att.keys()) - set(finished_att.keys()))
    gpu_secs: list[float] = []
    for akey in sorted(all_att):
        fev = finished_att.get(akey)
        if fev is None:
            continue
        fp = fev["payload"] if isinstance(fev.get("payload"), Mapping) else {}
        g_s = extract_measured_gpu_seconds(fp)
        if g_s is not None:
            gpu_secs.append(g_s)

    total_gpu_seconds: float | None = None
    total_gpu_cost_usd: float | None = None
    if len(all_att) > 0 and len(gpu_secs) == len(all_att) and unterminated_att == 0:
        total_gpu_seconds = sum(gpu_secs)
        if gpu_hourly_rate_usd is not None:
            total_gpu_cost_usd = total_gpu_seconds * gpu_hourly_rate_usd / 3600.0

    return OperatorTaskDigestResponse(
        user_prompts=user_prompts,
        final_reply=final_reply,
        cards_shown=cards_shown,
        questions_asked=questions_asked,
        agents_invoked=agents_invoked,
        tools_invoked_count=len(tool_keys),
        model_calls_count=len(all_att),
        format_retries_count=len(retry_keys),
        errors_count=errors_count,
        total_gpu_seconds=total_gpu_seconds,
        total_gpu_cost_usd=total_gpu_cost_usd,
    )


__all__ = [
    "build_task_digest",
    "extract_model_input_messages",
    "parse_first_problem",
    "project_safe_trace_step",
    "safe_code",
    "scrub_private_keys_only",
]

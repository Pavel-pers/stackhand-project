"""Deterministic OpenAPI exporter and canonical U03/U04 protocol examples for A-03..A-06 & U-P3+."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from stackhand.app.api import create_app
from stackhand.app.schemas import (
    CardEventData,
    ClosedEventData,
    CommandReceipt,
    ConfirmInput,
    CreateSessionRequest,
    DeclineInput,
    MessageEventData,
    PendingWait,
    PromptInput,
    PublicEventEnvelope,
    QuestionEventData,
    RemarkInput,
    ReplyInput,
    SessionInputRequest,
    StatusEventData,
    StopInput,
)


def build_openapi_schema() -> dict[str, Any]:
    """Build the canonical FastAPI OpenAPI 3.1 schema for Stackhand U03."""
    app = create_app()
    return app.openapi()


def export_openapi_schema(output_path: str | Path) -> Path:
    """Write formatted deterministic OpenAPI JSON to ``output_path``."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    schema = build_openapi_schema()
    rendered = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    target.write_text(rendered, encoding="utf-8")
    return target


def build_protocol_examples() -> dict[str, Any]:
    """Return validated canonical examples of U03 commands, waits, receipts, and public events.

    Intended as a living handoff artifact for Group A (`A-03..A-06`) and frontend phases (`U-P3+`).
    """
    return {
        "create_work": CreateSessionRequest(
            mode="work",
            command_id="cmd-create-work-1",
        ).model_dump(),
        "create_add_replace": CreateSessionRequest(
            mode="add",
            command_id="cmd-create-add-1",
            admission_id="adm-example-1",
            replace_session_id="sess-work-1",
        ).model_dump(),
        "receipt": CommandReceipt(session_id="sess-work-1", cursor=1).model_dump(),
        "waits": {
            "prompt": PendingWait(id="wait-prompt-1", kind="prompt").model_dump(),
            "question": PendingWait(id="wait-question-1", kind="question").model_dump(),
            "card": PendingWait(id="wait-card-1", kind="card").model_dump(),
        },
        "inputs": {
            "prompt": SessionInputRequest(
                command_id="cmd-prompt-1",
                input=PromptInput(
                    kind="prompt",
                    wait_id="wait-prompt-1",
                    text="Проверь свободное место на дисках веб-сервера.",
                ),
            ).model_dump(),
            "reply": SessionInputRequest(
                command_id="cmd-reply-1",
                input=ReplyInput(
                    kind="reply",
                    wait_id="wait-question-1",
                    text="Сервер web-prod (192.0.2.10).",
                ),
            ).model_dump(),
            "remark": SessionInputRequest(
                command_id="cmd-remark-1",
                input=RemarkInput(
                    kind="remark",
                    wait_id="wait-card-1",
                    text="Назовите сервер «Веб-портал».",
                ),
            ).model_dump(),
            "confirm": SessionInputRequest(
                command_id="cmd-confirm-1",
                input=ConfirmInput(kind="confirm", wait_id="wait-card-2"),
            ).model_dump(),
            "decline": SessionInputRequest(
                command_id="cmd-decline-1",
                input=DeclineInput(kind="decline", wait_id="wait-card-1"),
            ).model_dump(),
            "stop": SessionInputRequest(
                command_id="cmd-stop-1",
                input=StopInput(kind="stop"),
            ).model_dump(),
        },
        "events": [
            PublicEventEnvelope(
                seq=1,
                data=StatusEventData(
                    kind="status",
                    text="Опрашиваю сервер…",
                    can_stop=True,
                ),
            ).model_dump(),
            PublicEventEnvelope(
                seq=2,
                data=QuestionEventData(
                    kind="question",
                    wait_id="wait-question-1",
                    text="Какой сервер проверить?",
                    options=["web-prod (192.0.2.10)", "web-stage (192.0.2.11)"],
                ),
            ).model_dump(),
            PublicEventEnvelope(
                seq=3,
                data=CardEventData(
                    kind="card",
                    wait_id="wait-card-1",
                    revision=1,
                    server_name="Бухгалтерия",
                    short_desc="Сервер бухгалтерии",
                    tags=["host", "unsupported:db"],
                    tags_short_desc={
                        "host": "Linux-сервер бухгалтерии",
                        "unsupported:db": "На сервере установлена PostgreSQL.",
                    },
                    consent_text="Подтверждение карточки разрешает установку компонентов мониторинга для поддерживаемых профилей: host.",
                ),
            ).model_dump(),
            PublicEventEnvelope(
                seq=4,
                data=MessageEventData(
                    kind="message",
                    message_id="msg-example-1",
                    speaker="assistant",
                    text="Свободно 42% на корневом разделе /.",
                ),
            ).model_dump(),
            PublicEventEnvelope(
                seq=5,
                data=ClosedEventData(kind="closed", reason="answer_limit"),
            ).model_dump(),
        ],
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    output_path = Path(args[0]) if args else Path("frontend/openapi.json")
    written = export_openapi_schema(output_path)
    print(f"Exported OpenAPI schema to {written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

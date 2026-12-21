"""Shared subprocess & Influx-line helpers for Group H collector tests."""

from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _unescape_influx_tag(raw: str) -> str:
    return raw.replace("\\ ", " ").replace("\\=", "=").replace("\\,", ",").replace("\\\\", "\\")


def _split_influx_unescaped(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    escaped = False
    in_quotes = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == sep and not in_quotes:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def influx_line_to_telegraf_json(line: str) -> str:
    """Convert one Influx Line Protocol line emitted by our collectors into Telegraf 1s JSONL."""
    sections: list[str] = []
    buf: list[str] = []
    escaped = False
    in_quotes = False
    for ch in line.strip():
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            buf.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == " " and not in_quotes:
            if buf:
                sections.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        sections.append("".join(buf))

    assert len(sections) == 3, f"Invalid Influx line: {line!r}"
    head, field_part, ts_ns_str = sections

    head_parts = _split_influx_unescaped(head, ",")
    name = _unescape_influx_tag(head_parts[0])
    tags: dict[str, str] = {}
    for kv in head_parts[1:]:
        k, v = _split_influx_unescaped(kv, "=")
        tags[_unescape_influx_tag(k)] = _unescape_influx_tag(v)

    fields: dict[str, Any] = {}
    for kv in _split_influx_unescaped(field_part, ","):
        idx = kv.index("=")
        k = kv[:idx]
        raw_v = kv[idx + 1 :]
        if raw_v.startswith('"') and raw_v.endswith('"'):
            fields[k] = raw_v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        elif raw_v.endswith("i"):
            fields[k] = int(raw_v[:-1])
        elif raw_v == "true":
            fields[k] = True
        elif raw_v == "false":
            fields[k] = False
        else:
            fields[k] = float(raw_v)

    ts_s = int(ts_ns_str) // 1_000_000_000
    return json.dumps({"name": name, "tags": tags, "fields": fields, "timestamp": ts_s}, ensure_ascii=False)


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)
    return path


def _terminate_and_collect(proc: subprocess.Popen[bytes], timeout: float = 5.0) -> tuple[str, str]:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
    try:
        out_b, err_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out_b, err_b = proc.communicate(timeout=2.0)
    return out_b.decode("utf-8", errors="replace"), err_b.decode("utf-8", errors="replace")


def _wait_for_lines(
    proc: subprocess.Popen[bytes],
    collected: list[str],
    predicate: Callable[[list[str]], bool],
    timeout_s: float = 8.0,
) -> bool:
    deadline = time.monotonic() + timeout_s
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    buf = bytearray()
    while time.monotonic() < deadline:
        if predicate(collected):
            return True
        ready, _, _ = select.select([fd], [], [], 0.05)
        if ready:
            chunk = os.read(fd, 4096)
            if chunk:
                buf.extend(chunk)
                while b"\n" in buf:
                    raw_line, _, rest = buf.partition(b"\n")
                    buf = bytearray(rest)
                    text = raw_line.decode("utf-8", errors="replace").strip()
                    if text:
                        collected.append(text)
            elif proc.poll() is not None:
                if buf:
                    text = buf.decode("utf-8", errors="replace").strip()
                    if text:
                        collected.append(text)
                return bool(predicate(collected))
        elif proc.poll() is not None:
            return bool(predicate(collected))
    return bool(predicate(collected))


__all__ = [
    "_terminate_and_collect",
    "_wait_for_lines",
    "_write_exec",
    "influx_line_to_telegraf_json",
]

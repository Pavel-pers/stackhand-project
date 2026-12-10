"""U02. Проверка фрагмента журнала Python 3.11+, только стандартная библиотека.

Скачайте replay_fixture.jsonl рядом с этим файлом. Запуск: python replay_fixture.py
Путь к другому файлу того же тестового сценария можно передать аргументом.
"""
import json
import sqlite3
import sys
from pathlib import Path


def read_events(db, path):
    db.executescript("""
        CREATE TABLE event (
            event_id TEXT PRIMARY KEY NOT NULL, scope_id TEXT NOT NULL, seq INTEGER NOT NULL,
            kind TEXT NOT NULL, role TEXT, turn_id TEXT, run_id TEXT, call_id TEXT,
            payload TEXT NOT NULL CHECK(json_valid(payload)), UNIQUE(scope_id, seq)
        );
        CREATE UNIQUE INDEX single_return ON event(scope_id, call_id)
            WHERE kind = 'tool.finished';
        CREATE UNIQUE INDEX single_close ON event(scope_id) WHERE kind = 'session.closed';
    """)
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    for r in reversed(rows):  # Порядок импорта произвольный.
        assert r["schema_version"] == 1 and r["env"] == "eval"
        db.execute("INSERT INTO event VALUES(?,?,?,?,?,?,?,?,?)", (
            r["event_id"], r["scope_id"], r["seq"], r["kind"], r.get("role"),
            r.get("turn_id"), r.get("run_id"), r.get("call_id"),
            json.dumps(r["payload"], ensure_ascii=False)))


def replay(db, scope, run, call, tool, args):
    """Вернуть тот же конверт, только если совпали адрес вызова, имя и аргументы."""
    row = db.execute("""
        SELECT payload FROM event WHERE scope_id=? AND run_id=? AND call_id=?
            AND role='local' AND kind='tool.finished'""", (scope, run, call)).fetchone()
    if row is None:
        raise LookupError("missing return")
    p = json.loads(row[0])
    if p["name"] != tool or p["args"] != args:
        raise ValueError("call signature mismatch")
    return p


def check(path):
    with sqlite3.connect(":memory:") as db:
        read_events(db, path)
        query = "SELECT payload FROM event WHERE scope_id=? AND kind=? ORDER BY seq"

        def events(scope, kind):
            return [json.loads(r[0]) for r in db.execute(query, (scope, kind))]

        scope = "work-01"
        name = "host.volumes_usage"
        first_window = {"start": "2026-10-26T08:00:00Z", "end": "2026-10-26T09:00:00Z"}
        second_window = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}
        first = replay(db, scope, "run-1", "read-1", name, {"window": first_window})
        second = replay(db, scope, "run-2", "read-2", name, {"window": second_window})
        assert first["result"]["data"][0]["used_pct"] == 45
        assert second["result"]["data"] == [{"volume": "/", "used_pct": 81}]
        assert second["result"]["period"] == second_window
        assert second["result"]["truncated"] and second["result"]["warnings"]
        assert second["is_fixture"] and second["fixture_id"] == "u02.disk.2"
        attempts = events(scope, "model.finished")
        target = next(r for r in attempts if r["next_call_id"] == "answer-2")
        assert json.loads(target["input"]["messages"][-1]["content"]) == second["result"]
        assert all(len(target[k]) == 64 for k in ("model_hash", "prompt_hash"))
        expected = f'{second["result"]["data"][0]["used_pct"]} %'
        emitted = target["output"]["message"]["tool_calls"][0]["function"]["arguments"]["text"]
        assert expected not in emitted and "45 %" in emitted
        assert events(scope, "agent.finished")[-1]["result"]["text"] == emitted
        assert events(scope, "session.closed") == [{"reason": "new_chat"}]
        history = events(scope, "message")
        assert [m["speaker"] for m in history] == ["user", "assistant"]
        assert "45 %" in history[1]["text"] and events(scope, "status")
        # Разница между отсутствующим вызовом и изменившимся вводом.
        for run, args, error in [
                ("run-1", {"window": second_window}, LookupError),
                ("run-2", {"window": first_window}, ValueError)]:
            try:
                replay(db, scope, run, "read-2", name, args)
            except error:
                pass
            else:
                raise AssertionError("a different call was accepted for replay")
        invalid = events("bad-format", "tool.rejected")[0]
        quota = events("at-limit", "tool.rejected")[0]
        infra = events("unreachable", "tool.finished")[0]
        exc = events("exception", "system.error")[0]
        assert invalid["reason"] == "schema" and invalid["first_problem"]["path"] == ["window"]
        assert quota["reason"] == "limit" and quota["executed"] is False
        assert infra["error"]["code"] == "infra" and infra["error"]["subcode"] == "timeout"
        assert exc["step"] == "handle.execute" and exc["exception_type"] == "RuntimeError"
        assert events("exception", "session.closed")[0]["reason"] == "internal_error"
        assert events("over-budget", "model.preflight")[0]["sent"] is False
        assert not events("over-budget", "model.finished")
        assert [e["attempt_no"] for e in events("retry","model.finished")] == [1,2]
        print("U02 OK: run-1/read-1 = 45 %, run-2/read-2 = 81 %; warning and truncation retained.")
        print("First wrong handoff: local model answer in run-2 (45 %); its input contains 81 %.")
        print("Archive: 2 messages, reason=new_chat. Negative examples and mismatched lookups OK.")


if __name__ == "__main__":
    check(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("replay_fixture.jsonl"))

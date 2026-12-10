"""A02, Stackhand v0.4. Run with Python 3: python3 a02_context_fixture.py.

The inputs and prompt projections below are synthetic. The tests describe what
to check again through U01 and the production prompt builder.
"""
import json


def select(record, *fields):
    return {field: record[field] for field in fields}


def server(label, tag):
    return {
        "server-name": f"name-{label}", "short-desc": f"short-{label}",
        "tags": ["host", tag], "tags-short-desc": {tag: f"tag-short-{label}"},
        "full-desc": f"full-{label}", "tags-full-desc": {tag: f"tag-full-{label}"},
        "conn-info": {"ip": f"addr-{label}", "user": f"user-{label}", "ssh_key": f"key-{label}"},
        "inspection_date": f"date-{label}",
    }


def main():
    records = {"A": server("A", "web"), "B": server("B", "docker")}
    sessions = {
        "W1": ["old-question", "old-tool-result", "old-thinking"],
        "W2": ["new-question", "new-parent-thinking", "new-delegate-result"],
    }
    runs = {
        "B1": ("B", "task-B1", ["result-B1", "thinking-B1"]),
        "A1": ("A", "task-A1", ["result-A1", "thinking-A1"]),
        "A2": ("A", "task-A2", []),
    }
    catalog = {"host": "read-host", "web": "read-web", "docker": "read-docker"}
    form = {"conn-ip": "form-addr", "conn-user": "form-user", "description": "form-desc",
            "conn-ssh-key": "form-key"}
    submit = {"full-desc": "inspected-fact", "tags": ["host"],
              "tags-full-desc": {"host": "inspected-tag-fact"}}

    def orchestrator(session):
        brief = []
        for record in records.values():
            fields = select(record, "server-name", "short-desc", "tags", "tags-short-desc")
            fields.update(select(record["conn-info"], "ip", "user"))
            brief.append(fields)
        return {"servers": brief, "history": sessions[session],
                "tools": ["delegate", "ask-user", "answer-user", "reject"]}

    def local_agent(run):
        server_id, task, history = runs[run]
        record = records[server_id]
        return {"server": select(record, "full-desc", "tags-full-desc"), "task": task,
                "tools": [catalog[tag] for tag in record["tags"]] + ["answer", "escalate"],
                "history": history}

    inspector = {"form": select(form, "conn-ip", "conn-user", "description"),
                 "tools": ["inspect-host", "ask-user", "submit"], "checklist": "inspection-list",
                 "history": ["inspection-dialog", "raw-observation", "inspector-thinking"]}
    curator = {"artifact": submit, "others": [select(s, "server-name", "tags", "short-desc")
                                             for s in records.values()],
               "tools": ["QA", "confirmation", "deny"], "history": ["card-remark"]}

    # Expectations are independent of the implementation of the projections.
    brief = {f"{prefix}-{label}" for prefix in ("name", "short", "tag-short", "addr", "user")
             for label in ("A", "B")}
    expected = {
        "W2": brief | {"host", "web", "docker", "new-question", "new-parent-thinking",
                       "new-delegate-result", "delegate", "ask-user", "answer-user", "reject"},
        "B1": {"docker", "full-B", "tag-full-B", "task-B1", "read-host", "read-docker",
               "result-B1", "thinking-B1", "answer", "escalate"},
        "A1": {"web", "full-A", "tag-full-A", "task-A1", "read-host", "read-web",
               "result-A1", "thinking-A1", "answer", "escalate"},
        "A2": {"web", "full-A", "tag-full-A", "task-A2", "read-host", "read-web", "answer", "escalate"},
        "inspector": {"form-addr", "form-user", "form-desc", "inspect-host", "ask-user", "submit",
                      "inspection-list", "inspection-dialog", "raw-observation", "inspector-thinking"},
        "curator": {"inspected-fact", "host", "inspected-tag-fact", "name-A", "name-B", "short-A",
                    "short-B", "web", "docker", "QA", "confirmation", "deny", "card-remark"},
    }
    # Match complete JSON strings, so "full-A" cannot accidentally match "tag-full-A".
    markers = set.union(*expected.values()) | set(sessions["W1"]) | {
        "key-A", "key-B", "form-key", "date-A", "date-B"
    }
    prompts = {"W2": orchestrator("W2"), "B1": local_agent("B1"), "A1": local_agent("A1"),
               "A2": local_agent("A2"), "inspector": inspector, "curator": curator}
    for name, prompt in prompts.items():
        wire = json.dumps(prompt, ensure_ascii=False)
        present = {marker for marker in markers if json.dumps(marker, ensure_ascii=False) in wire}
        wanted = expected[name]
        if present != wanted:
            raise AssertionError(f"{name}: missing={wanted - present}, unexpected={present - wanted}")
        print(f"{name}: OK")


if __name__ == "__main__":
    main()

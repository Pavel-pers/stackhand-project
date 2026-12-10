"""U01. Исполняемый пример контракта, Python 3.12, SQLAlchemy 2, FastAPI + httpx.

Один локальный процесс; адреса, описания и ключ синтетические. /probe — только
вход в проверку сериализации. SSH, установщик и Ollama здесь не вызываются.
Запуск: python u01_a02_projections.py
"""
import json
import logging
from datetime import date
from io import StringIO
from ipaddress import ip_address
from uuid import uuid4

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import JSON, Date, String, Text, create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


class Server(Base):
    __tablename__ = "servers"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: str(uuid4()))
    server_name: Mapped[str]
    conn_ip: Mapped[str] = mapped_column(unique=True)
    conn_user: Mapped[str]
    ssh_key: Mapped[str] = mapped_column(Text, deferred=True, deferred_raiseload=True)
    short_desc: Mapped[str]
    full_desc: Mapped[str]
    tags: Mapped[list[str]] = mapped_column(JSON)
    tags_short_desc: Mapped[dict[str, str]] = mapped_column(JSON)
    tags_full_desc: Mapped[dict[str, str]] = mapped_column(JSON)
    inspected_on: Mapped[date] = mapped_column(Date)


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ip: str = Field(alias="conn-ip")
    user: str = Field(alias="conn-user", min_length=1)
    key: SecretStr = Field(alias="conn-ssh-key", min_length=1)
    description: str = Field(min_length=1)


class Card(BaseModel):
    server_name: str
    short_desc: str
    tags: list[str]
    tags_short_desc: dict[str, str]


def public_card(s):
    return Card(server_name=s.server_name, short_desc=s.short_desc,
                tags=s.tags, tags_short_desc=s.tags_short_desc)


def orchestrator(s):
    return {"server-name": s.server_name, "short-desc": s.short_desc, "tags": s.tags,
            "tags-short-desc": s.tags_short_desc, "ip": s.conn_ip, "user": s.conn_user}


def local_agent(s):
    return {"full-desc": s.full_desc, "tags-full-desc": s.tags_full_desc}


def inspector(f):
    return {"conn-ip": str(ip_address(f.ip)), "conn-user": f.user, "description": f.description}


def curator(artifact, existing):
    return {"artifact": artifact, "others": [{"server-name": s.server_name, "tags": s.tags,
                                          "short-desc": s.short_desc} for s in existing]}


def validate_descriptions(name, short, tags, short_by_tag, full_by_tag):
    if not (0 < len(name.split()) < 5 and 0 < len(short.split()) < 50):
        raise ValueError("name or summary length")
    if ("host" not in tags or len(tags) != len(set(tags))
            or set(tags) != set(short_by_tag) or set(tags) != set(full_by_tag)):
        raise ValueError("tag coverage")
    if any(not 0 < len(v.split()) <= 30 for v in short_by_tag.values()):
        raise ValueError("tag summary length")


def check():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False}, hide_parameters=True)
    Base.metadata.create_all(engine)
    form_log = StringIO()
    audit = logging.Logger("u01-form")
    audit.addHandler(logging.StreamHandler(form_log))
    orm_log = StringIO()
    sql_logger = logging.getLogger("sqlalchemy.engine")
    listener = logging.StreamHandler(orm_log)
    sql_logger.setLevel(logging.INFO)
    sql_logger.addHandler(listener)
    marker = "SYNTHETIC-U01-CANARY-7c91"
    other_full = "U01-FOREIGN-FULL-144e"
    mine_full = "U01-OWN-FULL-206a"
    calls, model_log, transport = [], [], []
    tag_map = {"host": "Четыре ядра"}
    artifact = {"full-desc": mine_full, "tags": ["host"], "tags-full-desc": tag_map}
    def check_bounds(name_words, short_words, tag_words):
        validate_descriptions("я " * name_words, "я " * short_words, ["host"],
                              {"host": "я " * tag_words}, tag_map)
    check_bounds(4, 49, 30)
    for sizes in [(5, 49, 30), (4, 50, 30), (4, 49, 31), (4, 49, 0)]:
        try:
            check_bounds(*sizes)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid word counts accepted: {sizes}")
    with Session(engine) as db:
        db.add(Server(server_name="Архив", conn_ip="192.0.2.20", conn_user="arch",
                      ssh_key="SYNTHETIC-FOREIGN-KEY", short_desc="Хранит копии",
                      full_desc=other_full, tags=["host"], tags_short_desc=tag_map,
                      tags_full_desc={"host": other_full}, inspected_on=date(2026, 12, 7)))
        db.commit()

    def fake_model(role, projection):
        request = {"model": "fixture", "messages": [{"role": "user", "content":
                   json.dumps(projection, ensure_ascii=False)}]}
        calls.append((role, request))
        model_log.append({"role": role, "request": request, "response": {"fixture": True}})

    app = FastAPI()

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, _error):
        audit.info(json.dumps({"event": "form.check", "outcome": "invalid"}))
        return JSONResponse({"message": "Проверьте поля формы."}, 422)

    @app.post("/probe", response_model=Card)
    def probe(f: Form):
        try:
            addr = str(ip_address(f.ip))
        except ValueError:
            audit.info(json.dumps({"event": "form.check", "outcome": "invalid_ip"}))
            return JSONResponse({"message": "Проверьте IP-адрес."}, 422)
        with Session(engine) as db:
            old = list(db.scalars(select(Server)))
            if any(s.conn_ip == addr for s in old):
                audit.info(json.dumps({"event": "form.check", "outcome": "duplicate"}))
                return JSONResponse({"message": "Этот сервер уже добавлен."}, 409)
            transport.append(f.key.get_secret_value())  # Тестовый приёмник SSH.
            audit.info(json.dumps({"event": "form.check", "outcome": "accepted"}))
            fake_model("inspector", inspector(f))
            fake_model("curator", curator(artifact, old))
            s = Server(server_name="Веб", conn_ip=addr, conn_user=f.user,
                       ssh_key=f.key.get_secret_value(), short_desc="Обслуживает сайт",
                       full_desc=mine_full, tags=["host"], tags_short_desc=tag_map,
                       tags_full_desc=tag_map, inspected_on=date(2026, 12, 7))
            validate_descriptions(s.server_name, s.short_desc, s.tags, s.tags_short_desc,
                                  s.tags_full_desc)
            db.add(s)  # В этой пробе успех установщика задан фикстурой.
            db.commit()
            new_id = s.id
        with Session(engine) as db:
            rows = list(db.scalars(select(Server).order_by(Server.conn_ip)))
            mine = db.get(Server, new_id)
            fake_model("orchestrator", [orchestrator(item) for item in rows])
            fake_model("local", local_agent(mine))
            transport.append(db.scalar(select(Server.ssh_key).where(Server.id == new_id)))
            return public_card(mine)

    form = {"conn-ip": "192.0.2.30", "conn-user": "fixture", "conn-ssh-key": marker,
            "description": "Публичный сайт"}
    with TestClient(app) as client:
        ok = client.post("/probe", json=form)
        invalid_field = client.post("/probe", json={**form, "description": ""})
        invalid_type = client.post("/probe", json={**form, "conn-ssh-key": {"value": marker}})
        invalid_ip = client.post("/probe", json={**form, "conn-ip": "bad"})
        duplicate = client.post("/probe", json=form)
    assert [r.status_code for r in (ok, invalid_field, invalid_type, invalid_ip, duplicate)] == [
        200, 422, 422, 422, 409]
    assert set(ok.json()) == {"server_name", "short_desc", "tags", "tags_short_desc"}
    assert transport == [marker, marker]
    prompts = {r: json.loads(q["messages"][0]["content"]) for r, q in calls}
    assert list(prompts) == ["inspector", "curator", "orchestrator", "local"] and len(calls) == 4
    assert prompts["inspector"] == {"conn-ip": form["conn-ip"], "conn-user": "fixture", "description": form["description"]}
    assert prompts["curator"]["artifact"] == artifact
    assert prompts["curator"]["others"] == [
        {"server-name":"Архив", "short-desc":"Хранит копии", "tags":["host"]}]
    assert len(prompts["orchestrator"]) == 2
    assert all(set(s) == {"server-name","short-desc","tags","tags-short-desc","ip","user"} for s in prompts["orchestrator"])
    assert prompts["local"] == {"full-desc": mine_full, "tags-full-desc": tag_map}
    assert other_full not in json.dumps(prompts)
    with engine.begin() as conn:
        try:
            conn.exec_driver_sql("UPDATE servers SET conn_ip=? WHERE conn_ip=?",
                                 (form["conn-ip"], "192.0.2.20"))
        except IntegrityError:
            pass
        else:
            raise AssertionError("SQLite allowed duplicate address")
    assert "SELECT" in orm_log.getvalue()
    assert {json.loads(line)["outcome"] for line in form_log.getvalue().splitlines()} == {
        "accepted", "invalid", "invalid_ip", "duplicate"}
    surfaces = [r.text for r in (ok, invalid_field, invalid_type, invalid_ip, duplicate)]
    surfaces += [json.dumps(calls), json.dumps(model_log), form_log.getvalue(), orm_log.getvalue()]
    assert all(marker not in value for value in surfaces)
    sql_logger.removeHandler(listener)
    engine.dispose()
    print("U01 OK: 5 HTTP responses, 4 model requests, form/model/SQL logs, SQLite uniqueness;"
          " marker reached both SSH test inputs only among the inspected outputs.")


def check_a02():
    """Шесть входов A02 с проекциями прочитанных ORM-строк U01."""
    engine = create_engine("sqlite://", hide_parameters=True)
    Base.metadata.create_all(engine)
    ips = {"A": "192.0.2.11", "B": "192.0.2.12"}
    with Session(engine) as db:
        for label, tag in (("A", "web"), ("B", "docker")):
            db.add(Server(server_name=f"name-{label}", conn_ip=ips[label], conn_user=f"user-{label}",
                          ssh_key=f"key-{label}", short_desc=f"short-{label}", full_desc=f"full-{label}",
                          tags=["host",tag], tags_short_desc={"host":"host-сводка",tag:f"tag-short-{label}"},
                          tags_full_desc={"host":"host-детали",tag:f"tag-full-{label}"}, inspected_on=date(2026,12,7)))
        db.commit()
    with Session(engine) as db:
        a, b = rows = list(db.scalars(select(Server).order_by(Server.conn_ip)))
        form = Form.model_validate({"conn-ip":"192.0.2.13","conn-user":"form-user",
                                    "conn-ssh-key":"form-key","description":"form-desc"})
        prompts = {"W2": {"servers":[orchestrator(s) for s in rows],
                          "history":["new-question","new-parent-thinking","new-delegate-result"],
                          "tools":["delegate","ask-user","answer-user","reject"]}}
        for run, host, history in [("B1",b,["result-B1","thinking-B1"]),
                                   ("A1",a,["result-A1","thinking-A1"]),("A2",a,[])]:
            prompts[run] = {"server":local_agent(host), "task":f"task-{run}", "history":history,
                            "tools":[f"read-{t}" for t in host.tags] + ["answer","escalate"]}
        prompts["inspector"] = {"form":inspector(form),"tools":["inspect-host","ask-user","submit"],
                                "checklist":"inspection-list","history":["inspection-dialog","raw-observation","inspector-thinking"]}
        submit = {"full-desc":"inspected-fact","tags":["host"],"tags-full-desc":{"host":"inspected-tag-fact"}}
        prompts["curator"] = {**curator(submit, rows), "tools":["QA","confirmation","deny"],"history":["card-remark"]}
    brief = {f"{prefix}-{label}" for prefix in ("name","short","tag-short","user") for label in ips}
    expected = {
        "W2": brief | set(ips.values()) | {"host","web","docker","new-question","new-parent-thinking",
                 "new-delegate-result","delegate","ask-user","answer-user","reject","host-сводка"},
        "B1":{"host","docker","full-B","tag-full-B","host-детали","task-B1","read-host","read-docker",
              "result-B1","thinking-B1","answer","escalate"},
        "A1":{"host","web","full-A","tag-full-A","host-детали","task-A1","read-host","read-web",
              "result-A1","thinking-A1","answer","escalate"},
        "A2":{"host","web","full-A","tag-full-A","host-детали","task-A2","read-host","read-web","answer","escalate"},
        "inspector":{"192.0.2.13","form-user","form-desc","inspect-host","ask-user","submit",
                     "inspection-list","inspection-dialog","raw-observation","inspector-thinking"},
        "curator":{"inspected-fact","host","inspected-tag-fact","name-A","name-B","short-A","short-B",
                   "web","docker","QA","confirmation","deny","card-remark"},
    }
    markers=set.union(*expected.values()) | {"key-A","key-B","form-key","old-question","old-thinking","old-tool-result"}
    for name, prompt in prompts.items():
        serialized=json.dumps(prompt, ensure_ascii=False)
        actual={m for m in markers if json.dumps(m,ensure_ascii=False) in serialized}
        assert actual == expected[name], (name,expected[name]-actual,actual-expected[name])
    engine.dispose()
    print("A02 OK: 6/6 serialized inputs from two SQLAlchemy records: W2, B1, A1, A2, inspector, curator.")


if __name__ == "__main__":
    check()
    check_a02()

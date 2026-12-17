"""Профиль проекта: сервисы, коннекторы, ранбуки, сценарии. Хранится в БД; начальное наполнение — profiles/*.yaml.

  DATABASE_URL=... python -m app.profiles import profiles/oguxkorndoc.yaml
В коде приложения нет имён сервисов конкретного стенда: всё проект-специфичное живёт здесь."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import sqlalchemy as sa
import yaml

from .db import projects as P
from connectors.base import catalog

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SECRET_KEY = re.compile(r"(?i)(key|token|secret|passw|credential)")
ACTIONS = {"restart"}


class ProfileError(ValueError):
    pass


def validate(d: dict) -> dict:
    if not isinstance(d, dict) or not NAME_RE.match(str(d.get("name", ""))):
        raise ProfileError("name: строчные буквы, цифры, - и _")
    cat = {m.name: m for m in catalog()}
    for c in d.get("connectors", []):
        m = cat.get(c.get("connector"))
        if not m:
            raise ProfileError(f"неизвестный коннектор: {c.get('connector')}")
        if m.kind != c.get("kind"):
            raise ProfileError(f"коннектор {m.name}: тип должен быть {m.kind}")
        leaked = [k for k in (c.get("settings") or {}) if SECRET_KEY.search(k)]
        if leaked:
            raise ProfileError(f"в профиле нельзя хранить секреты ({', '.join(leaked)}): задайте их в окружении или в интерфейсе")
    for s in d.get("services", []):
        if not NAME_RE.match(str(s.get("name", ""))):
            raise ProfileError(f"сервис: недопустимое имя {s.get('name')!r}")
    from . import offender
    try:
        d["chaos_scenarios"] = offender.validate_scenarios(d.get("chaos_scenarios")) if d.get("chaos_scenarios") else []
    except offender.OffenderError as e:
        raise ProfileError(str(e)) from None
    if d["chaos_scenarios"] and not offender.project_of(d):
        raise ProfileError("chaos_scenarios: нужен compose_project стенда (строчные буквы, цифры, - и _)")
    sc = d.get("status_components") or {}
    if not isinstance(sc, dict) or any(not NAME_RE.match(str(k)) or not isinstance(v, list) or any(not NAME_RE.match(str(x)) for x in v) for k, v in sc.items()):
        raise ProfileError("status_components: ожидается соответствие «компонент статус-сайта → список сервисов» (строчные буквы, цифры, - и _)")
    cats = d.get("status_categories") or []
    if not isinstance(cats, list) or len(cats) > 20:
        raise ProfileError("status_categories: список до 20 категорий {id, title, services}")
    seen: set[str] = set()
    for c in cats:
        if (not isinstance(c, dict) or not NAME_RE.match(str(c.get("id", ""))) or c.get("id") == "other" or c.get("id") in seen
                or not isinstance(c.get("title"), str) or not 1 <= len(c["title"].strip()) <= 60 or "\x00" in c["title"]
                or not isinstance(c.get("services"), list) or any(not NAME_RE.match(str(x)) for x in c["services"])):
            raise ProfileError("status_categories: у каждой категории уникальный id (строчные буквы, цифры, - и _; «other» занят), название до 60 символов и список сервисов")
        seen.add(c["id"])
    bad = set(d.get("allowed_actions", [])) - ACTIONS
    if bad:
        raise ProfileError(f"недопустимые действия: {', '.join(sorted(bad))} (разрешён только restart)")
    return d


MAX_YAML = 100_000


def parse_yaml(text: str) -> dict:
    """Текст из веба → проверенный профиль. Ошибки — понятным текстом на русском."""
    if len(text.encode()) > MAX_YAML:
        raise ProfileError("профиль больше 100 КБ")
    try:
        d = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ProfileError(f"YAML не разобран: {str(e).splitlines()[0][:150]}") from None
    return validate(d)


def summary(d: dict) -> dict:
    return {"name": d["name"], "compose_project": d.get("compose_project", ""), "services": [s["name"] for s in d.get("services", [])],
            "connectors": [f"{c['connector']} ({c['kind']})" for c in d.get("connectors", [])], "allowed_actions": d.get("allowed_actions", []),
            "scenarios": len(d.get("scenarios", []))}


def apply_profile(engine: sa.Engine, d: dict, author: int | None = None) -> str:
    """Исполнитель profile_change: сохраняет профиль, делает его активным и заводит коннекторы из профиля (без секретов)."""
    d = validate(d)
    import json
    with engine.begin() as c:
        c.execute(sa.text("INSERT INTO projects(id, profile) VALUES(:i, CAST(:p AS jsonb)) ON CONFLICT (id) DO UPDATE SET profile = excluded.profile"),
                  {"i": d["name"], "p": json.dumps(d, ensure_ascii=False)})
        c.execute(sa.text("INSERT INTO kv(key,value) VALUES('active_profile', CAST(:v AS jsonb)) ON CONFLICT (key) DO UPDATE SET value=excluded.value"), {"v": json.dumps(d["name"])})
        for con in d.get("connectors", []):
            cid = f"{d['name']}-{con['connector']}"[:63]
            c.execute(sa.text("INSERT INTO connectors(id, kind, connector, settings, secrets_enc, enabled, status, created_by) "
                              "VALUES(:i,:k,:n,CAST(:s AS jsonb),'{}'::jsonb,true,'active',:a) "
                              "ON CONFLICT (id) DO UPDATE SET settings=excluded.settings, enabled=true, status='active'"),
                      {"i": cid, "k": con["kind"], "n": con["connector"], "s": json.dumps(con.get("settings") or {}), "a": author})
    return f"профиль «{d['name']}» применён: сервисов {len(d.get('services', []))}, коннекторов {len(d.get('connectors', []))}"


def get_profile(engine: sa.Engine, pid: str) -> dict | None:
    with engine.connect() as c:
        r = c.execute(sa.select(P.c.profile).where(P.c.id == pid)).first()
    return r[0] if r else None


def active_profile(engine: sa.Engine) -> str | None:
    with engine.connect() as c:
        r = c.execute(sa.text("SELECT value FROM kv WHERE key='active_profile'")).first()
    return r[0] if r else None


def delete_profile(engine: sa.Engine, pid: str) -> str:
    with engine.begin() as c:
        if not c.execute(sa.delete(P).where(P.c.id == pid)).rowcount:
            raise LookupError("профиль не найден")
        c.execute(sa.text("DELETE FROM kv WHERE key='active_profile' AND value = CAST(:v AS jsonb)"), {"v": __import__("json").dumps(pid)})
    return f"профиль «{pid}» удалён (коннекторы остаются, удаляются отдельно)"


def import_profile(engine: sa.Engine, path: Path | str) -> str:
    d = validate(yaml.safe_load(Path(path).read_text()))
    with engine.begin() as c:
        c.execute(sa.text("INSERT INTO projects(id, profile) VALUES(:i, CAST(:p AS jsonb)) ON CONFLICT (id) DO UPDATE SET profile = excluded.profile"),
                  {"i": d["name"], "p": __import__("json").dumps(d, ensure_ascii=False)})
    return d["name"]


def list_projects(engine: sa.Engine) -> list[dict]:
    with engine.connect() as c:
        return [{"id": r.id, "services": [s["name"] for s in r.profile.get("services", [])], "connectors": [x["connector"] for x in r.profile.get("connectors", [])],
                 "allowed_actions": r.profile.get("allowed_actions", [])} for r in c.execute(sa.select(P.c.id, P.c.profile).order_by(P.c.id))]


if __name__ == "__main__":
    import os
    from .db import make_engine
    if len(sys.argv) != 3 or sys.argv[1] != "import":
        raise SystemExit("использование: python -m app.profiles import <файл.yaml>")
    print("импортирован профиль:", import_profile(make_engine(os.environ["DATABASE_URL"]), sys.argv[2]))

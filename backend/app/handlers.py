"""Исполнители подтверждённых действий. Вызываются только из Confirm.execute() с валидным токеном."""
from __future__ import annotations

import sqlalchemy as sa

from . import docs as docsmod, incidents, memory, offender, profiles, public_reports, settings_store, shellcmd
from .db import rag_staged as ST, users as U
from .policy import FLOORS


def build_handlers(engine: sa.Engine, executor_client, rag=None, cfg=None, hub=None, confirm=None, users=None, grant=None) -> dict:
    def restart(params: dict, token: str) -> str:
        return executor_client.restart(params["target"], token)       # host_executor сам проверит токен ещё раз

    def shell_exec(params: dict, token: str) -> str:
        if cfg is not None and not cfg.shell_enabled:
            raise ValueError("командная строка выключена в «Настройках»")
        command, cwd, timeout = shellcmd.validate(params.get("command"), params.get("cwd"), params.get("timeout"))
        free = bool(params.get("auto_free"))
        if free and cfg is not None and not (cfg.free_chat or cfg.free_incident):
            raise ValueError("свободный режим выключен в «Настройках»")
        if shellcmd.target(command, cwd, timeout, free) != params.get("target"):
            raise ValueError("текст команды не совпадает с подтверждённым")
        return executor_client.shell(command, cwd, timeout, token, free=True) if free else executor_client.shell(command, cwd, timeout, token)        # host_executor ещё раз проверит токен и хэш

    def chaos_run(params: dict, token: str) -> str:
        if cfg is not None and not cfg.offender_enabled:
            raise ValueError("нарушитель выключен в «Настройках»")
        project, steps = params.get("project", ""), offender.validate_steps(params.get("steps"))
        if offender.target(project, steps) != params.get("target"):
            raise ValueError("шаги не совпадают с подтверждёнными")
        from .audit import Audit
        audit = Audit(engine)
        try:
            out = executor_client.stand_run(project, steps, token)
        except Exception as e:
            audit.log("offender", f"{params.get('mode')}:{params.get('scenario')}", "failed", detail={"project": project, "steps": len(steps), "error": str(e)[:300]})
            raise
        audit.log("offender", f"{params.get('mode')}:{params.get('scenario')}", "ok", detail={"project": project, "steps": len(steps)})
        return out

    def incident_rules(params: dict, token: str) -> str:
        return incidents.add_rules(engine, params.get("rules"), params.get("author"))

    def publish_report(params: dict, token: str) -> str:
        comp, text = str(params.get("component", "")), str(params.get("text", ""))
        if public_reports.target(comp, text) != params.get("target"):
            raise ValueError("текст не совпадает с подтверждённым")
        return f"опубликовано на статус-сайте ({comp}): статус-сайт заберёт текст при ближайшей проверке"

    def mem(params: dict, token: str) -> str:
        return memory.apply_write(engine, params)

    def role_change(params: dict, token: str) -> str:
        role = params.get("role")
        if role not in ("admin", "user", "guest"):
            raise ValueError("роль: admin, user или guest")
        with engine.begin() as c:
            n = c.execute(sa.update(U).where(U.c.tg_id == params["tg_id"]).values(role=role)).rowcount
        if not n:
            raise LookupError("пользователь не найден")
        return f"роль {params['tg_id']}: {role}"

    def user_access(params: dict, token: str) -> str:
        op = params.get("op")
        if op == "invite":
            r = users.invite(params["by"], params["tg_id"], params["role"], params["hours"], params.get("name", ""))
            return f"приглашён {r['tg_id']} ({r['role']}) до {r['expires_at']}"
        if op == "revoke":
            users.revoke(params["by"], params["tg_id"])
            return f"доступ {params['tg_id']} отозван"
        raise ValueError("неизвестная операция доступа")

    def rag_change(params: dict, token: str) -> str:
        op = params.get("op")
        if op == "add":
            with engine.begin() as c:
                row = c.execute(sa.select(ST).where(ST.c.id == params.get("staged_id"))).mappings().first()
                if not row:
                    raise LookupError("загруженный файл не найден или устарел: загрузите снова")
                c.execute(sa.delete(ST).where(ST.c.id == row["id"]))
            n = rag.ingest(row["title"], row["filename"], row["text"], filename=row["filename"], uploaded_by=row["uploaded_by"],
                           content=bytes(row["content"]), mime=row["mime"])
            return f"документ «{row['title']}» добавлен: {n} фрагментов"
        if op == "delete":
            if not rag.delete(int(params["doc_id"])):
                raise LookupError("документ не найден")
            return f"документ «{params.get('title', '')}» удалён"
        if op == "dedupe":
            ids = [int(x) for x in params.get("doc_ids") or []]
            keep = {d["id"] for d in rag.duplicates()}
            gone = sum(1 for i in ids if i in keep and rag.delete(i))        # удаляются только те, что и сейчас остаются лишними копиями
            return f"удалено дублей документов: {gone}"
        if op == "builtin":
            files = sorted(p for p in (cfg.builtin_docs_dir.glob("*.md") if cfg and cfg.builtin_docs_dir.exists() else []) if p.name.lower() != "readme.md")
            if not files:
                raise LookupError("встроенных ранбуков в образе нет")
            total, loaded, skipped = 0, 0, 0
            for f in files:
                d = docsmod.parse(f.name, f.read_bytes())
                if rag.find_duplicate(d["text"], d["title"]):
                    skipped += 1
                    continue
                total += rag.ingest(d["title"], f"builtin/{f.name}", d["text"], filename=f.name, builtin=True)
                loaded += 1
            return f"загружено встроенных документов: {loaded}, фрагментов: {total}" + (f", пропущено дублей: {skipped}" if skipped else "")
        raise ValueError("неизвестная операция")

    def connector_change(params: dict, token: str) -> str:
        return hub.apply(params)

    def profile_change(params: dict, token: str) -> str:
        if params.get("op") == "delete":
            return profiles.delete_profile(engine, params["name"])
        return profiles.apply_profile(engine, params["profile"], params.get("author"))

    def policy_set(params: dict, token: str) -> str:
        policy_now = confirm.policy() if confirm else {}
        errs = settings_store.validate(params, settings_store.signer_count(engine), policy_now)
        if errs:
            raise ValueError("; ".join(errs))
        expected_policy = params.get("policy_base") if params.get("policy") else None
        if expected_policy is not None and settings_store.policy_diff(expected_policy, params["policy"]) != params.get("policy_diff"):
            raise ValueError("diff заявки не совпадает с целевой политикой; создайте новую заявку")
        return settings_store.apply(engine, cfg, params, params.get("author"), params.get("note", ""), policy_now,
                                    expected_policy=expected_policy)

    def grant_ledger(params: dict, token: str) -> str:
        if grant is None:
            raise ValueError("контроль гранта недоступен")
        return grant.apply_ledger(params, params.get("author"))

    def grant_unblock(params: dict, token: str) -> str:
        if grant is None:
            raise ValueError("контроль гранта недоступен")
        return grant.unblock(author=params.get("author"))

    def not_in_mvp(params: dict, token: str) -> str:
        raise NotImplementedError("действие не реализовано в MVP")

    h = {a: not_in_mvp for a in FLOORS}
    h.update(user_access=user_access, connector_change=connector_change, profile_change=profile_change, policy_set=policy_set, rag_change=rag_change, restart=restart, shell_exec=shell_exec, chaos_run=chaos_run, incident_rules=incident_rules, publish_report=publish_report, grant_ledger=grant_ledger, grant_unblock=grant_unblock, memory_personal=mem, memory_shared=mem, role_change=role_change)
    return h

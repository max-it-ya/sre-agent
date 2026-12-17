"""«Карта проекта»: сервисы из профиля, их порты и проверки, состояние контейнеров. Встроенный источник, только чтение."""
from __future__ import annotations


def build(profile: dict | None, containers: list[dict]) -> dict:
    """Склеивает описание сервисов из профиля с живым состоянием; сервисы вне профиля тоже попадают в карту."""
    state = {c.get("service"): c for c in containers if isinstance(c, dict)}
    services, seen = [], set()
    for s in (profile or {}).get("services", []):
        c = state.get(s.get("name"), {})
        seen.add(s.get("name"))
        services.append({"name": s.get("name"), "port": s.get("port"), "health": s.get("health"), "state": c.get("state", "не найден"),
                         "restarts": c.get("restarts"), "healthy": c.get("health") or None})
    for name, c in state.items():
        if name not in seen:
            services.append({"name": name, "port": None, "health": None, "state": c.get("state"), "restarts": c.get("restarts"),
                             "healthy": c.get("health") or None, "in_profile": False})
    down = [s["name"] for s in services if s["state"] != "running"]
    return {"project": (profile or {}).get("name"), "services": services, "not_running": down, "profile": bool(profile)}

"""Версии образов для интерфейса: короткие обозначения и признак «установлена актуальная»."""
from __future__ import annotations

import re

SHA_RE = re.compile(r"^(?:sha-)?([0-9a-f]{7,40})$")


def short(tag: str | None) -> str | None:
    """sha-4f2a9c1d0e… → 4f2a9c1; обычные теги (v0.2.0, latest) остаются как есть."""
    if not tag:
        return None
    m = SHA_RE.match(tag)
    return m.group(1)[:7] if m else tag


def describe(v: dict) -> dict:
    tags = list(v.get("tags") or [])
    sha = [t for t in tags if SHA_RE.match(t)]
    named = [t for t in tags if t != "latest" and not SHA_RE.match(t)]
    deploy_tag = (sha or named or tags or [""])[0]
    return {"id": v.get("id"), "short": short(deploy_tag), "tags": tags, "deploy_tag": deploy_tag, "created_at": v.get("created_at", "")}


def status(versions: list[dict], current_tag: str | None, current_version: str | int | None) -> dict:
    """Новейшая версия первой. up_to_date: True/False, а если установленную определить нельзя (например, выкачена «latest» скриптом) — None."""
    items = [describe(v) for v in versions]
    newest = items[0] if items else None
    current = None
    if current_version is not None:
        current = next((i for i in items if str(i["id"]) == str(current_version)), None)
    if current is None and current_tag and current_tag != "latest":
        current = next((i for i in items if current_tag in i["tags"]), None)
    up = None if (current is None or newest is None) else current["id"] == newest["id"]
    for i in items:
        i["newest"] = newest is not None and i["id"] == newest["id"]
        i["current"] = current is not None and i["id"] == current["id"]
    return {"versions": items, "newest": newest, "current": current, "up_to_date": up}

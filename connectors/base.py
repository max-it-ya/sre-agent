"""Контракт коннектора и каталог. Секреты в манифестах — только описания полей, значений там нет."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
KINDS = ("logs", "containers", "vcs", "auth", "map")
CAPS = ("read", "propose")


class ConnectorError(Exception):
    pass


@dataclass
class Manifest:
    name: str
    title: str
    kind: str
    capabilities: list[str]
    settings: list[dict]
    secrets: list[dict]
    description: str = ""
    tags: list[str] = field(default_factory=list)
    instructions: str = ""
    builtin: bool = False             # встроенный источник: подключения не требует


def load_manifest(path: Path) -> Manifest:
    d = yaml.safe_load(path.read_text())
    m = Manifest(d["name"], d.get("title", d["name"]), d["kind"], list(d.get("capabilities", [])), list(d.get("settings", [])), list(d.get("secrets", [])),
                 str(d.get("description", "")), [str(x) for x in d.get("tags", [])], str(d.get("instructions", "")), bool(d.get("builtin", False)))
    if m.kind not in KINDS or any(c not in CAPS for c in m.capabilities):
        raise ConnectorError(f"манифест {path}: неверные kind или capabilities")
    return m


def catalog() -> list[Manifest]:
    return [load_manifest(p) for p in sorted(ROOT.glob("*/manifest.yaml"))]

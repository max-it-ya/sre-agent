"""Тесты «чтобы прод не падал»: проверяют согласованность деплой-файлов, образов, CI и конфигов без Docker-демона и сети."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy-service"))


class Reset(list):
    """Значение с тегом !reset / !override: в compose оно сбрасывает то, что задано в основном файле."""


class _Loader(yaml.SafeLoader):
    """Понимает теги compose (!reset, !override), которых нет в стандартном YAML."""


for _tag in ("!reset", "!override"):
    _Loader.add_constructor(_tag, lambda loader, node: Reset())


def load_yaml(path: Path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)


@pytest.fixture(scope="session")
def root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def edge(root):
    return load_yaml(root / "deploy/docker-compose.yml")


@pytest.fixture(scope="session")
def app_compose(root):
    return load_yaml(root / "deploy/app/docker-compose.yml")

"""Команды для администратора на сервере.

  docker compose -p app exec backend python -m app.cli login-link TG_ID
Печатает одноразовую ссылку входа (5 минут, срабатывает один раз) для случаев, когда Telegram недоступен."""
from __future__ import annotations

import argparse
import sys

from .audit import Audit
from .auth.service import TelegramAuth, Users
from .auth.telegram import FakeGateway
from .config import ConfigError, Settings
from .db import make_engine


def main(argv: list[str] | None = None, out=sys.stdout) -> int:
    ap = argparse.ArgumentParser(prog="app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ll = sub.add_parser("login-link", help="выдать одноразовую ссылку входа")
    ll.add_argument("tg_id", type=int, help="Telegram id пользователя")
    a = ap.parse_args(argv)
    try:
        cfg = Settings.from_env()
        cfg.require_runtime()
    except ConfigError as e:
        print(f"ошибка настроек: {e}", file=sys.stderr)
        return 2
    e = make_engine(cfg.database_url)
    audit = Audit(e)
    try:
        token = TelegramAuth(e, cfg, Users(e, cfg, audit), FakeGateway(), audit).create_cli_link(a.tg_id)
    except ValueError as err:
        print(f"ошибка: {err}", file=sys.stderr)
        return 2
    print(f"https://{cfg.base_domain}/#/cli-login?token={token}", file=out)
    print("Ссылка одноразовая и действует %d минут." % (cfg.login_ttl_seconds // 60), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

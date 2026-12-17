"""Команды для администратора на сервере.

  docker compose -p edge exec deploy-service python -m deploy_service.cli login-link [--admin TG_ID]
Печатает одноразовую ссылку входа (действует 5 минут, срабатывает один раз) для случаев, когда Telegram недоступен."""
from __future__ import annotations

import argparse
import sys

from .config import ConfigError, Settings
from .store import Store


def main(argv: list[str] | None = None, out=sys.stdout) -> int:
    ap = argparse.ArgumentParser(prog="deploy_service.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ll = sub.add_parser("login-link", help="выдать одноразовую ссылку входа")
    ll.add_argument("--admin", type=int, help="Telegram id админа (если админ один, можно не указывать)")
    a = ap.parse_args(argv)
    try:
        cfg = Settings.from_env()
    except ConfigError as e:
        print(f"ошибка настроек: {e}", file=sys.stderr)
        return 2
    store = Store(cfg.db_path)
    store.seed_admins(cfg.admin_tg_ids)
    admins = sorted(store.admin_ids())
    tg = a.admin if a.admin is not None else (admins[0] if len(admins) == 1 else None)
    if tg is None:
        print("админов несколько, укажите --admin TG_ID: " + ", ".join(map(str, admins)), file=sys.stderr)
        return 2
    from .telegram import FakeGateway, LoginService
    try:
        token = LoginService(cfg, store, FakeGateway()).create_cli_link(tg)
    except ValueError as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 2
    print(f"https://{cfg.deploy_host}/#/cli-login?token={token}", file=out)
    print("Ссылка одноразовая и действует %d минут." % (cfg.login_ttl_seconds // 60), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

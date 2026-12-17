"""ТОЛЬКО для локальной разработки: выдаёт cookie сессии, минуя вход через Telegram.

  ALLOW_DEV_LOGIN=1 DATABASE_URL=... python backend/scripts/dev_session.py 111 admin
Печатает значение cookie sre_session. Без ALLOW_DEV_LOGIN=1 отказывается работать; в CI и на сервере переменную не задавать.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy as sa  # noqa: E402

from app.auth.service import Sessions, Users  # noqa: E402
from app.audit import Audit  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import make_engine  # noqa: E402


def main() -> None:
    if os.environ.get("ALLOW_DEV_LOGIN") != "1" or os.environ.get("CI"):
        raise SystemExit("отказ: только для локальной разработки (ALLOW_DEV_LOGIN=1, вне CI)")
    if len(sys.argv) != 3 or sys.argv[2] not in ("admin", "user", "guest") or not sys.argv[1].isdigit():
        raise SystemExit("использование: dev_session.py <tg_id> <admin|user|guest>")
    cfg = Settings.from_env()
    e = make_engine(cfg.database_url)
    tg, role = int(sys.argv[1]), sys.argv[2]
    with e.begin() as c:
        c.execute(sa.text("INSERT INTO users(tg_id,name,role) VALUES(:i,'dev',:r) ON CONFLICT (tg_id) DO UPDATE SET role=:r, expires_at=NULL"), {"i": tg, "r": role})
    print(Sessions(e, cfg, Users(e, cfg, Audit(e))).create(tg))


if __name__ == "__main__":
    main()

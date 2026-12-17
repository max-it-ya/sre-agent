import os

from alembic import context
from sqlalchemy import create_engine

from app.db import metadata, normalize_url

config = context.config
url = normalize_url(os.environ.get("DATABASE_URL", ""))
if not url:
    raise SystemExit("DATABASE_URL не задан")


def run() -> None:
    engine = create_engine(url)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=metadata)
        with context.begin_transaction():
            context.run_migrations()


run()

"""Run Alembic migrations and RBAC seeding on PostgreSQL with migration privileges.

Prompts securely for the 'postgres' superuser password via getpass so
runtime credentials ('dcr_nexus_app' in .env) remain least-privilege.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path
from urllib.parse import quote_plus

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import inspect, text

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.db.seed import seed_rbac  # noqa: E402
from backend.db.session import create_db_engine, create_session_factory  # noqa: E402

DB_NAME = os.getenv("PGDATABASE", "dcr_nexus")
APP_USER = "dcr_nexus_app"
HOST = os.getenv("PGHOST", "localhost")
PORT = int(os.getenv("PGPORT", "5432"))


def main() -> int:
    pg_password = getpass.getpass("Enter PostgreSQL 'postgres' password for migrations (hidden): ")
    if not pg_password:
        print("Error: Empty password provided.", file=sys.stderr)
        return 1

    mig_url = f"postgresql+psycopg://postgres:{quote_plus(pg_password)}@{HOST}:{PORT}/{DB_NAME}"
    os.environ["DATABASE_URL"] = mig_url

    alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    print("Running 'alembic upgrade head'...")
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(mig_url)
    factory = create_session_factory(engine)
    with factory() as db:
        seed_rbac(db)
        db.commit()
    print("RBAC roles and permissions seeded.")

    with engine.connect() as conn:
        rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        tables = sorted(inspect(engine).get_table_names())
        print(f"Current Alembic revision: {rev}")
        print(f"Tables ({len(tables)}): {', '.join(tables)}")
    engine.dispose()

    # Ensure dcr_nexus_app has runtime DML permissions on all migrated tables/sequences
    with psycopg.connect(
        host=HOST,
        port=PORT,
        dbname=DB_NAME,
        user="postgres",
        password=pg_password,
        autocommit=True,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {user}"
                ).format(user=sql.Identifier(APP_USER))
            )
            cur.execute(
                sql.SQL(
                    "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {user}"
                ).format(user=sql.Identifier(APP_USER))
            )
    print(f"Verified runtime permissions for '{APP_USER}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

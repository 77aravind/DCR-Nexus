"""Interactive PostgreSQL setup for DCR Nexus (Phase C).

Prompts securely for the 'postgres' superuser password via getpass (hidden),
checks whether 'dcr_nexus' and 'dcr_nexus_app' already exist without overwriting,
creates them with least-privilege permissions, generates a strong random
password for 'dcr_nexus_app', writes .env, and verifies connectivity.
"""

from __future__ import annotations

import getpass
import os
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg import sql

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE_PATH = PROJECT_ROOT / ".env.example"
ENV_PATH = PROJECT_ROOT / ".env"

DB_NAME = "dcr_nexus"
APP_USER = "dcr_nexus_app"
HOST = os.getenv("PGHOST", "localhost")
PORT = int(os.getenv("PGPORT", "5432"))


def _write_env_file(app_password: str) -> None:
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    elif ENV_EXAMPLE_PATH.exists():
        lines = ENV_EXAMPLE_PATH.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    db_url = f"postgresql+psycopg://{APP_USER}:{app_password}@{HOST}:{PORT}/{DB_NAME}"
    jwt_secret = secrets.token_urlsafe(48)

    updated: list[str] = []
    seen_db = False
    seen_jwt = False
    for line in lines:
        if line.startswith("DATABASE_URL="):
            updated.append(f"DATABASE_URL={db_url}")
            seen_db = True
        elif line.startswith("JWT_SECRET_KEY="):
            if "change-me" in line or line.strip() == "JWT_SECRET_KEY=":
                updated.append(f"JWT_SECRET_KEY={jwt_secret}")
            else:
                updated.append(line)
            seen_jwt = True
        else:
            updated.append(line)

    if not seen_db:
        updated.append(f"DATABASE_URL={db_url}")
    if not seen_jwt:
        updated.append(f"JWT_SECRET_KEY={jwt_secret}")

    ENV_PATH.write_text("\n".join(updated) + "\n", encoding="utf-8")


def main() -> int:
    print(f"Connecting to PostgreSQL at {HOST}:{PORT} as superuser 'postgres'...")
    pg_password = getpass.getpass("Enter PostgreSQL 'postgres' superuser password (hidden): ")
    if not pg_password:
        print("Error: Empty password provided. Aborting.", file=sys.stderr)
        return 1

    try:
        conn = psycopg.connect(
            host=HOST,
            port=PORT,
            dbname="postgres",
            user="postgres",
            password=pg_password,
            autocommit=True,
        )
    except Exception as exc:
        print(f"Authentication/connection failed for 'postgres': {exc}", file=sys.stderr)
        return 1

    app_password = secrets.token_urlsafe(24)

    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_USER,))
            user_exists = cur.fetchone() is not None

            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,))
            db_exists = cur.fetchone() is not None

            if user_exists:
                print(f"Role '{APP_USER}' already exists; skipping creation (no password reset).")
            else:
                cur.execute(
                    sql.SQL(
                        "CREATE ROLE {user} WITH LOGIN PASSWORD {pw} "
                        "NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"
                    ).format(user=sql.Identifier(APP_USER), pw=sql.Literal(app_password))
                )
                print(f"Created dedicated application role '{APP_USER}' (least privilege).")

            if db_exists:
                print(f"Database '{DB_NAME}' already exists; skipping creation.")
            else:
                cur.execute(
                    sql.SQL("CREATE DATABASE {db} WITH ENCODING 'UTF8'").format(
                        db=sql.Identifier(DB_NAME)
                    )
                )
                print(f"Created database '{DB_NAME}' (UTF8).")

    conn.close()

    # Grant least-privilege schema/table/sequence permissions inside dcr_nexus
    with psycopg.connect(
        host=HOST,
        port=PORT,
        dbname=DB_NAME,
        user="postgres",
        password=pg_password,
        autocommit=True,
    ) as db_conn:
        with db_conn.cursor() as cur:
            cur.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {db} TO {user}").format(
                    db=sql.Identifier(DB_NAME), user=sql.Identifier(APP_USER)
                )
            )
            cur.execute(
                sql.SQL("GRANT USAGE ON SCHEMA public TO {user}").format(
                    user=sql.Identifier(APP_USER)
                )
            )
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
            cur.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {user}"
                ).format(user=sql.Identifier(APP_USER))
            )
            cur.execute(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    "GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {user}"
                ).format(user=sql.Identifier(APP_USER))
            )
    print(f"Configured least-privilege permissions for '{APP_USER}' on '{DB_NAME}'.")

    if not user_exists:
        _write_env_file(app_password)
        print("Wrote DATABASE_URL and JWT_SECRET_KEY to .env (credentials not printed).")

        # Verify application user connection
        with psycopg.connect(
            host=HOST,
            port=PORT,
            dbname=DB_NAME,
            user=APP_USER,
            password=app_password,
        ) as app_conn:
            with app_conn.cursor() as cur:
                cur.execute("SELECT current_database(), current_user")
                db_out, user_out = cur.fetchone()
                print(f"Verified connection as '{user_out}' to database '{db_out}'.")
    else:
        print("Skipped overwriting .env because existing role was preserved.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

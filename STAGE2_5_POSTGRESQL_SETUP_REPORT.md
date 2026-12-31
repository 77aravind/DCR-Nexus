# Stage 2.5 — PostgreSQL Setup & Verification Report

## 1. Environment & Installation Status
- **PostgreSQL Installed**: Yes (`C:\Program Files\PostgreSQL\16`)
- **PostgreSQL Version**: `PostgreSQL 16.16` (`psql (PostgreSQL) 16.16`)
- **Windows Service**: `postgresql-x64-16` — `Running` (`Automatic`)
- **Local Connectivity**: TCP `localhost:5432` (`scram-sha-256` authentication)

## 2. Database & Application User
- **Database Name**: `dcr_nexus` (`ENCODING 'UTF8'`)
- **Application Username**: `dcr_nexus_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`)
- **Permission Summary**:
  - Granted `CONNECT` on `dcr_nexus`, `USAGE` on schema `public`, `SELECT/INSERT/UPDATE/DELETE` on all tables, and `USAGE/SELECT/UPDATE` on all sequences.
  - Migration/DDL privileges remain separate (executed via `postgres` superuser in `backend/scripts/run_migrations_postgres.py`).

## 3. Application Configuration & Dependencies
- **`.env` Configuration**: Created (excluded via `.gitignore`) with `DATABASE_URL=postgresql+psycopg://dcr_nexus_app:***@localhost:5432/dcr_nexus` and generated `JWT_SECRET_KEY`.
- **`.env.example`**: Contains placeholder values only.
- **Python Dependencies Verified**:
  - `sqlalchemy==2.1.10`
  - `alembic==1.20.1`
  - `psycopg==3.3.10` (`psycopg-binary==3.3.10`)
  - `python-dotenv` (added to `backend/requirements.txt`)
- **Safe Error Handling**: `backend/core/errors.py` handles `SQLAlchemyError` with `503 DATABASE_ERROR`; `backend/core/logging.py` redacts `postgresql+psycopg://user:pass@` DSNs.

## 4. Alembic Migration & Schema Verification
- **Executed Revision**: `0002_strict_rls_policies` (via `alembic upgrade head`, upgrading from `0001_initial_saas_schema`)
- **RBAC Seed**: 6 roles (`platform_admin`, `org_owner`, `org_admin`, `workspace_admin`, `analyst`, `viewer`) and 19 permissions seeded.
- **Verified Tables (16)**:
  `alembic_version`, `audit_logs`, `datasets`, `documents`, `organization_invitations`, `organization_members`, `organizations`, `permissions`, `role_permissions`, `roles`, `usage_records`, `user_credentials`, `user_sessions`, `users`, `workspace_members`, `workspaces`.
- **Row-Level Security (RLS)**:
  - Confirmed `relrowsecurity = true` on `workspaces`, `documents`, `datasets`, and `usage_records`.
  - Enforced strict fail-closed `USING` + `WITH CHECK` policies (`organization_id::text = NULLIF(current_setting('app.current_org_id', true), '')`) and `resolve_workspace_org_id(uuid)` helper.
  - Confirmed `dcr_nexus_app` has `rolsuper=False`, `rolbypassrls=False`, `has_schema_privilege('dcr_nexus_app', 'public', 'CREATE') = False`, and cannot bypass RLS even with `SET LOCAL row_security = off`.

## 5. Live PostgreSQL & FastAPI Test Results
Executed `.\.venv\Scripts\python.exe -m pytest tests/db/test_postgres_security.py tests/db/test_postgres_integration.py -v --tb=short`:
- `test_postgres_role_separation_and_rls_policies`: **PASSED** (verified `dcr_nexus_app` non-superuser/non-BYPASSRLS, no DDL `CREATE`, strict `NULLIF` RLS `USING`+`WITH CHECK`, and `SET LOCAL row_security = off` blocked)
- `test_postgres_rls_crud_missing_context_and_pool_reuse`: **PASSED** (verified `SELECT`/`INSERT`/`UPDATE`/`DELETE` isolation between Org A and Org B, missing-context denial, and transaction-scoped `app.current_org_id` reset across `pool_size=1` connection reuse)
- `test_fastapi_runtime_uses_dcr_nexus_app`: **PASSED** (verified FastAPI `get_db` connects as `dcr_nexus_app`)
- `test_postgres_connection_schema_and_rls`: **PASSED** (verified `dcr_nexus_app` on `dcr_nexus`, revision `0002_strict_rls_policies`, all 16 tables, FKs, indexes, and RLS enabled)
- `test_postgres_session_commit_rollback_and_rls_context`: **PASSED** (verified SQLAlchemy commit, rollback, cleanup, and `set_rls_tenant_context()`)
- `test_fastapi_get_db_integration_and_safe_failure`: **PASSED** (verified FastAPI `get_db` dependency returning 6 seeded roles and `OperationalError` on invalid password)
- **Total**: **6 passed in 4.13s** (live PostgreSQL 16, no SQLite or mocks).

## 6. Remaining Issues / Notes
- Live LLM, HuggingFace embedding, and Cross-Encoder execution were intentionally excluded as out-of-scope for Stage 2.5.

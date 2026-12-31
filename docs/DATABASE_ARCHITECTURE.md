# DCR Nexus — PostgreSQL Database Architecture (Stage 2)

## 1. Entity Relationship Diagram

```mermaid
erDiagram
    users ||--|| user_credentials : has
    users ||--o{ user_sessions : owns
    users ||--o{ organization_members : joins
    users ||--o{ workspace_members : joins
    organizations ||--o{ organization_members : contains
    organizations ||--o{ organization_invitations : issues
    organizations ||--o{ workspaces : owns
    workspaces ||--o{ workspace_members : contains
    roles ||--o{ role_permissions : grants
    permissions ||--o{ role_permissions : mapped_to
    roles ||--o{ organization_members : assigned
    roles ||--o{ workspace_members : assigned
    organizations ||--o{ documents : owns
    workspaces ||--o{ documents : scopes
    organizations ||--o{ datasets : owns
    workspaces ||--o{ datasets : scopes
    organizations ||--o{ audit_logs : tracks
    organizations ||--o{ usage_records : bills
```

## 2. Tables & Ownership Model

- **User Management**: `users` (identity, `is_platform_admin`), `user_credentials` (Argon2id password hash), `user_sessions` (hashed refresh tokens for revocation/rotation).
- **Organization Management**: `organizations` (tenant root), `organization_members` (unique `(organization_id, user_id)` + `role_id`), `organization_invitations` (hashed invite token + expiry).
- **Workspace Management**: `workspaces` (every workspace belongs to exactly one `organization_id`), `workspace_members` (unique `(workspace_id, user_id)` + `role_id`).
- **RBAC**: `roles` (`platform_admin`, `org_owner`, `org_admin`, `workspace_admin`, `analyst`, `viewer`), `permissions` (granular action codes), `role_permissions`.
- **Tenant-Aware Resources**: `documents` and `datasets` (both carry `organization_id`, `workspace_id`, `uploaded_by`, `status`).
- **Tracking**: `audit_logs` (immutable security/admin events), `usage_records` (token/latency/cost attribution).

## 3. Indexing & Defense-in-Depth

- Composite indexes on `(organization_id, workspace_id, created_at)` and `(organization_id, workspace_id, status)` for `documents` and `datasets`.
- Composite indexes on `audit_logs(organization_id, created_at)` and `usage_records(organization_id, workspace_id, created_at)`.
- **PostgreSQL Row-Level Security (RLS)**: Enabled in `0001_initial_saas_schema.py` on `workspaces`, `documents`, `datasets`, and `usage_records` using `app.current_org_id` (set per-transaction via `set_rls_tenant_context()`).

## 4. Setup & Migration Commands

```powershell
# 1. Configure DATABASE_URL in .env
#    DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/dcr_nexus

# 2. Apply migrations
.\.venv\Scripts\python.exe -m alembic upgrade head

# 3. Rollback last migration
.\.venv\Scripts\python.exe -m alembic downgrade -1
```

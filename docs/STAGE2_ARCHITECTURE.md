# DCR Nexus — Stage 2 SaaS Architecture & Deliverables

## 1. Implemented Components

- **PostgreSQL & Alembic Foundation**:
  - `backend/db/base.py`, `backend/db/session.py`, `backend/db/models/` (`users`, `user_credentials`, `user_sessions`, `roles`, `permissions`, `role_permissions`, `organizations`, `organization_members`, `organization_invitations`, `workspaces`, `workspace_members`, `documents`, `datasets`, `audit_logs`, `usage_records`).
  - Migration: `backend/db/migrations/versions/0001_initial_saas_schema.py` (UUID PKs, FKs, composite indexes, and PostgreSQL Row-Level Security policies).
  - RBAC Seeder: `backend/db/seed.py` (`platform_admin`, `org_owner`, `org_admin`, `workspace_admin`, `analyst`, `viewer`).
- **Authentication & Sessions**:
  - Argon2id password hashing + PyJWT access tokens + SHA-256 hashed refresh token rotation (`backend/core/security.py`, `backend/services/auth_service.py`, `backend/api/routes/auth.py`).
- **Organizations, Workspaces & RBAC**:
  - Server-side `authorize_organization()` and `authorize_workspace()` in `backend/services/rbac_service.py` with PostgreSQL RLS context (`set_rls_tenant_context`), privilege-escalation guards, and persisted `denied` audit logs.
  - Endpoints in `backend/api/routes/organizations.py` and `backend/api/routes/workspaces.py`.
- **Tenant-Aware Documents & Datasets**:
  - Workspace-scoped metadata CRUD + soft-delete in `backend/services/resource_service.py` and `backend/api/routes/resources.py`.
- **Tenant-Aware DCR Retrieval & Storage**:
  - `TenantDCRRegistry` (`backend/services/tenant_dcr_registry.py`) isolates `ChromaKnowledgeStore` (collection-per-tenant-workspace), `BM25Retriever`, `DenseRetriever`, and `GatewayCache` per `(organization_id, workspace_id)`.
  - `backend/api/routes/workspace_dcr.py` derives `allowed_doc_ids` from PostgreSQL before retrieval/reranking/compression/LLM generation.
- **Audit Logging & Usage Tracking**:
  - `GET /api/v1/organizations/{organization_id}/audit-logs`
  - `GET /api/v1/organizations/{organization_id}/usage`
  - `GET /api/v1/workspaces/{workspace_id}/usage`

## 2. Known Limitations & Next Steps
- **Live PostgreSQL Verification**: `psql` / PostgreSQL server is not installed in the local sandbox environment, so migrations and isolation tests were executed against isolated SQLite test databases via SQLAlchemy; run `alembic upgrade head` against your PostgreSQL `DATABASE_URL` before production deployment.
- **Legacy Stage 1 Unscoped Routes**: `POST /api/v1/ingestion`, `/api/v1/retrieval`, and `/api/v1/query` remain intact for Stage 1 regression compatibility; multi-tenant production traffic must use `/api/v1/workspaces/{workspace_id}/...`.
- **External LLM / Dense Model Calls**: Verified with offline deterministic mocks in automated tests; live Groq/OpenAI/HuggingFace execution requires setting `LLM_API_KEY` and network access.

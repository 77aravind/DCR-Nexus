"use client";

function getApiBase(): string {
  const envBase = process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "");
  if (envBase) return envBase;
  if (typeof window !== "undefined") {
    return `${window.location.protocol}//${window.location.hostname}:8000`;
  }
  return "http://localhost:8000";
}

const ACCESS_KEY = "dcr_nexus_access_token";
const REFRESH_KEY = "dcr_nexus_refresh_token";

export function getStoredTokens() {
  if (typeof window === "undefined") return { access: null, refresh: null };
  return {
    access: localStorage.getItem(ACCESS_KEY),
    refresh: localStorage.getItem(REFRESH_KEY),
  };
}

export function setStoredTokens(access: string, refresh?: string) {
  if (typeof window === "undefined") return;
  localStorage.setItem(ACCESS_KEY, access);
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh);
}

export function clearStoredTokens() {
  if (typeof window === "undefined") return;
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
}

async function tryRefreshToken(): Promise<string | null> {
  const { refresh } = getStoredTokens();
  if (!refresh) return null;
  try {
    const res = await fetch(`${getApiBase()}/api/v1/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
    });
    if (!res.ok) return null;
    const data = await res.json();
    if (data.access_token) {
      setStoredTokens(data.access_token, data.refresh_token);
      return data.access_token;
    }
    return null;
  } catch {
    return null;
  }
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
  retry = true
): Promise<T> {
  const { access } = getStoredTokens();
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (access) {
    headers.set("Authorization", `Bearer ${access}`);
  }

  const res = await fetch(`${getApiBase()}${path}`, { ...options, headers });

  if (res.status === 401 && retry) {
    const newAccess = await tryRefreshToken();
    if (newAccess) {
      return apiFetch<T>(path, options, false);
    }
    clearStoredTokens();
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      detail = err.error?.message || err.detail || err.message || detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }

  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

export interface UserProfile {
  id: string;
  email: string;
  full_name: string | null;
  is_active: boolean;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  status: string;
}

export interface Workspace {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  status: string;
}

export interface UsageRecordItem {
  id: string;
  event_type: string;
  model: string | null;
  created_at: string;
  metadata_json?: Record<string, unknown>;
}

export interface OrchestrationStep {
  step_id: string;
  agent_name: string;
  tool_name: string;
  status: string;
  latency_ms?: number;
  error?: string;
}

export interface EvidenceItem {
  citation_id: string;
  doc_id?: string | null;
  source_name?: string | null;
  chunk_id?: string | null;
  text: string;
  retrieval_score?: number | null;
  rerank_score?: number | null;
}

export interface QueryResponse {
  query: string;
  answer: string;
  intent?: string | null;
  workflow_type?: string | null;
  engines_used?: string[];
  model_source?: string | null;
  routing_reason?: string | null;
  steps?: OrchestrationStep[];
  evidence?: EvidenceItem[];
  citations?: string[];
  structured_result?: Record<string, unknown> | null;
  verification_passed?: boolean | null;
  warnings?: string[];
  degraded_reasons?: Record<string, string>;
}

export interface RetrievalHit {
  chunk_id: string;
  doc_id?: string | null;
  source_name?: string | null;
  text: string;
  compressed_text?: string | null;
  compression_ratio?: number | null;
  rank: number;
  retrieval_score: number;
  rerank_score?: number | null;
}

export interface RetrievalResponse {
  query: string;
  mode: string;
  total_hits: number;
  reranked: boolean;
  compressed: boolean;
  compressed_context?: string | null;
  original_chars?: number | null;
  compressed_chars?: number | null;
  compression_ratio?: number | null;
  latency_ms: Record<string, number>;
  hits: RetrievalHit[];
}

export const api = {
  register: (body: { email: string; password: string; full_name: string }) =>
    apiFetch<TokenResponse>("/api/v1/auth/register", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  login: (body: { email: string; password: string }) =>
    apiFetch<TokenResponse>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  logout: () => apiFetch<void>("/api/v1/auth/logout", { method: "POST" }),
  me: () => apiFetch<UserProfile>("/api/v1/auth/me"),

  forgotPassword: (email: string) =>
    apiFetch<{ message: string; reset_token?: string | null }>("/api/v1/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),

  resetPassword: (token: string, new_password: string) =>
    apiFetch<{ message: string }>("/api/v1/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ token, new_password }),
    }),

  listOrganizations: () => apiFetch<Organization[]>("/api/v1/organizations"),
  createOrganization: (body: { name: string; slug: string }) =>
    apiFetch<Organization>("/api/v1/organizations", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listWorkspaces: (orgId: string) =>
    apiFetch<Workspace[]>(`/api/v1/organizations/${orgId}/workspaces`),
  createWorkspace: (orgId: string, body: { name: string; slug: string }) =>
    apiFetch<Workspace>(`/api/v1/organizations/${orgId}/workspaces`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listDatasets: (wsId: string) =>
    apiFetch<Array<{ id: string; name: string; status: string }>>(
      `/api/v1/workspaces/${wsId}/datasets`
    ),
  listDocuments: (wsId: string) =>
    apiFetch<Array<{ id: string; title: string; status: string }>>(
      `/api/v1/workspaces/${wsId}/documents`
    ),
  getWorkspaceUsage: (wsId: string) =>
    apiFetch<{ records: UsageRecordItem[] }>(`/api/v1/workspaces/${wsId}/usage`),

  queryOrchestrator: (body: {
    query: string;
    workspace_id?: string;
    dataset_id?: string;
    token_budget?: number;
    task_hint?: string;
    enable_multi_step?: boolean;
  }) =>
    apiFetch<QueryResponse>("/api/v1/query", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  retrieveWithCompression: (body: {
    query: string;
    workspace_id?: string;
    doc_ids?: string[];
    mode: "hybrid" | "bm25" | "dense";
    rerank: boolean;
    compress: boolean;
    compression_strategy: "extractive" | "sentence_prune" | "budget_trim";
    max_context_tokens?: number;
  }) =>
    apiFetch<RetrievalResponse>("/api/v1/retrieval", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  biSummary: (wsId: string, dsId: string) =>
    apiFetch<{
      row_count: number;
      column_count: number;
      numeric_columns: Array<{ column: string; mean?: number | null; min?: number | null; max?: number | null }>;
      categorical_columns: Array<{ column: string; unique_count: number; top_values: Array<Record<string, unknown>> }>;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/analytics/summary`),
  biKpis: (
    wsId: string,
    dsId: string,
    kpis: Array<{ name: string; column: string; aggregation: "sum" | "avg" | "min" | "max" | "count" }>
  ) =>
    apiFetch<{
      results: Array<{ name: string; column: string; aggregation: string; value: number | null; row_count_evaluated: number }>;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/analytics/kpis`, {
      method: "POST",
      body: JSON.stringify({ kpis }),
    }),
  biTrend: (
    wsId: string,
    dsId: string,
    body: { date_column: string; value_column: string; aggregation?: "sum" | "avg" | "count"; frequency?: "D" | "W" | "M" | "Q" | "Y" }
  ) =>
    apiFetch<{ points: Array<{ period: string; value: number | null }> }>(
      `/api/v1/workspaces/${wsId}/datasets/${dsId}/analytics/trend`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  biAggregate: (
    wsId: string,
    dsId: string,
    body: { group_by: string[]; metrics: Array<{ name: string; column: string; aggregation: "sum" | "avg" | "min" | "max" | "count" }>; limit?: number }
  ) =>
    apiFetch<{ rows: Array<Record<string, unknown>> }>(
      `/api/v1/workspaces/${wsId}/datasets/${dsId}/analytics/aggregate`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  biCorrelations: (wsId: string, dsId: string) =>
    apiFetch<{ top_pairs: Array<{ column_a: string; column_b: string; correlation: number }> }>(
      `/api/v1/workspaces/${wsId}/datasets/${dsId}/analytics/correlations`,
      { method: "POST", body: JSON.stringify({}) }
    ),
  biAsk: (wsId: string, dsId: string, question: string) =>
    apiFetch<{ answer?: string; summary?: string }>(
      `/api/v1/workspaces/${wsId}/datasets/${dsId}/analytics/ask`,
      { method: "POST", body: JSON.stringify({ question }) }
    ),

  mlModelStatus: (wsId: string, task: "forecast" | "anomaly" | "classification" | "clustering") =>
    apiFetch<{
      active_model_source: string;
      active_model_name: string;
      active_model_version: string;
      has_workspace_model: boolean;
      active_metrics: Record<string, unknown>;
    }>(`/api/v1/workspaces/${wsId}/ml/${task}/model-status`),

  mlForecast: (wsId: string, dsId: string, horizon = 14) =>
    apiFetch<{
      model_source: string;
      model_name: string;
      model_version?: string;
      horizon: number;
      predictions: Array<{ date: string; predicted_value: number }>;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/forecast`, {
      method: "POST",
      body: JSON.stringify({ horizon }),
    }),

  mlAnomalyDetect: (wsId: string, dsId: string, top_k = 20) =>
    apiFetch<{
      model_source: string;
      model_name: string;
      total_rows: number;
      anomaly_count: number;
      anomaly_rate: number;
      top_anomalies: Array<Record<string, unknown>>;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/anomaly-detect`, {
      method: "POST",
      body: JSON.stringify({ top_k }),
    }),

  mlClassify: (wsId: string, dsId: string, top_k = 20) =>
    apiFetch<{
      model_source: string;
      model_name: string;
      total_rows: number;
      positive_count: number;
      positive_rate: number;
      top_predictions: Array<Record<string, unknown>>;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/classify`, {
      method: "POST",
      body: JSON.stringify({ top_k }),
    }),

  mlSegment: (wsId: string, dsId: string, top_k = 20) =>
    apiFetch<{
      model_source: string;
      model_name: string;
      n_clusters: number;
      total_rows: number;
      clusters: Array<{ cluster_id: number; count: number; share: number }>;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/segment`, {
      method: "POST",
      body: JSON.stringify({ top_k }),
    }),

  mlRetrain: (wsId: string, dsId: string, task: "forecast" | "anomaly" | "classification" | "clustering") =>
    apiFetch<{ id: string; status: string }>(
      `/api/v1/workspaces/${wsId}/datasets/${dsId}/ml/retrain`,
      { method: "POST", body: JSON.stringify({ task }) }
    ),

  mlTrainingRun: (wsId: string, runId: string) =>
    apiFetch<{
      id: string;
      status: string;
      promoted: boolean;
      metrics_json?: Record<string, unknown>;
      rejection_reason?: string | null;
      error_message?: string | null;
    }>(`/api/v1/workspaces/${wsId}/ml/training-runs/${runId}`),

  mlLatest: (wsId: string, dsId: string, task: "forecast" | "anomaly" | "classification" | "clustering") =>
    apiFetch<{
      latest_prediction: Record<string, unknown> | null;
      latest_training_run: {
        id: string;
        status: string;
        promoted: boolean;
        metrics_json?: Record<string, unknown>;
        rejection_reason?: string | null;
        error_message?: string | null;
      } | null;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/ml/latest?task=${task}`),

  uploadDataset: (wsId: string, file: File, name: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("name", name);
    return apiFetch<{ dataset_id: string; job_id: string; status: string }>(
      `/api/v1/workspaces/${wsId}/uploads/datasets`,
      { method: "POST", body: fd }
    );
  },

  uploadDocument: (wsId: string, file: File, title: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("title", title);
    return apiFetch<{ document_id: string; job_id: string; status: string }>(
      `/api/v1/workspaces/${wsId}/uploads/documents`,
      { method: "POST", body: fd }
    );
  },

  previewDataset: (wsId: string, dsId: string) =>
    apiFetch<{
      dataset_id?: string;
      processing_status?: string;
      preview?: { columns?: string[]; rows?: Array<Record<string, unknown>> };
      columns?: string[];
      rows?: Array<Record<string, unknown>>;
    }>(`/api/v1/workspaces/${wsId}/datasets/${dsId}/preview`),

  getDocument: (wsId: string, docId: string) =>
    apiFetch<Record<string, unknown>>(
      `/api/v1/workspaces/${wsId}/documents/${docId}`
    ),

  getDocumentDownloadUrl: (wsId: string, docId: string) =>
    apiFetch<{ download_url?: string; url?: string }>(
      `/api/v1/workspaces/${wsId}/documents/${docId}/download-url`
    ),

  fetchDocumentBlob: async (wsId: string, docId: string): Promise<{ blob: Blob; contentType: string }> => {
    const { access } = getStoredTokens();
    const res = await fetch(`${getApiBase()}/api/v1/workspaces/${wsId}/documents/${docId}/content`, {
      headers: access ? { Authorization: `Bearer ${access}` } : {},
    });
    if (!res.ok) {
      throw new Error(`Could not load document (${res.status}).`);
    }
    const blob = await res.blob();
    const contentType = res.headers.get("content-type") || blob.type || "application/octet-stream";
    return { blob, contentType };
  },

  archiveDataset: (wsId: string, dsId: string) =>
    apiFetch(`/api/v1/workspaces/${wsId}/datasets/${dsId}/archive`, { method: "POST" }),

  deleteDataset: (wsId: string, dsId: string) =>
    apiFetch<void>(`/api/v1/workspaces/${wsId}/datasets/${dsId}`, { method: "DELETE" }),

  archiveDocument: (wsId: string, docId: string) =>
    apiFetch(`/api/v1/workspaces/${wsId}/documents/${docId}/archive`, { method: "POST" }),

  deleteDocument: (wsId: string, docId: string) =>
    apiFetch<void>(`/api/v1/workspaces/${wsId}/documents/${docId}`, { method: "DELETE" }),

  getOrgMembers: (orgId: string) =>
    apiFetch<Array<{ id: string; user_id: string; role: string; status: string }>>(
      `/api/v1/organizations/${orgId}/members`
    ),

  getOrgAuditLogs: (orgId: string) =>
    apiFetch<Array<{ id: string; action: string; resource_type: string; outcome: string; created_at: string }>>(
      `/api/v1/organizations/${orgId}/audit-logs`
    ),
};

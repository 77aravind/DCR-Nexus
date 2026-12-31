"use client";

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Cpu,
  Download,
  FileJson,
  FileText,
  Printer,
  Send,
  ShieldAlert,
  Sliders,
  Sparkles,
  Zap,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import AppShell from "@/components/AppShell";
import { useTenant } from "@/context/TenantContext";
import { api, QueryResponse, RetrievalResponse } from "@/lib/api";

type ChatTurn = {
  id: string;
  userQuery: string;
  result: QueryResponse;
};

type TurnSection = "overview" | "signals" | "risks" | "trace" | "export";

function buildFollowUpChips(userQuery: string, res: QueryResponse): string[] {
  const sr = (res.structured_result || {}) as Record<string, any>;
  const an = sr.anomaly;
  const cu = sr.clustering;
  const fc = sr.forecast;
  const qLower = userQuery.toLowerCase();
  const chips: string[] = [];

  if (!/\b(risk|mitigat|challenge|issue)\b/.test(qLower)) {
    chips.push("What are the key risks and mitigation plans?");
  }
  if (an && Number(an.anomaly_count ?? 0) > 0) {
    chips.push(`Inspect the ${an.anomaly_count} flagged anomaly dates and drivers`);
  }
  if (cu && Array.isArray(cu.clusters) && cu.clusters.length > 0) {
    chips.push(`Explain the ${cu.clusters.length} market regimes and dominant cluster`);
  }
  if (res.evidence && res.evidence.length > 0 && !qLower.includes("q1fy27")) {
    chips.push("Compare Q1FY27 vs Q2FY27 B2C NOV, Adjusted Revenue, and EBITDA");
  }
  if (!fc && !qLower.includes("forecast")) {
    chips.push("Run a 14-day forecast and summarize the trajectory");
  }
  if (chips.length < 3) {
    chips.push("Give an executive summary of current company status");
  }
  return Array.from(new Set(chips)).slice(0, 4);
}

export default function CopilotPage() {
  const { activeWorkspace } = useTenant();
  const [tab, setTab] = useState<"copilot" | "compression">("copilot");

  // Shared dataset & document lists for optional BI/ML/RAG routing
  const [datasets, setDatasets] = useState<Array<{ id: string; name: string }>>([]);
  const [documents, setDocuments] = useState<Array<{ id: string; title: string; status: string }>>([]);
  const [datasetId, setDatasetId] = useState("");

  // Copilot conversational state
  const [query, setQuery] = useState("");
  const [taskHint, setTaskHint] = useState("");
  const [tokenBudget, setTokenBudget] = useState<string>("400");
  const [multiStep, setMultiStep] = useState(true);
  const [loadingQuery, setLoadingQuery] = useState(false);
  const [queryError, setQueryError] = useState("");
  const [chatTurns, setChatTurns] = useState<ChatTurn[]>([]);
  const [activeSectionByTurn, setActiveSectionByTurn] = useState<Record<string, TurnSection>>({});
  const [followUpInputByTurn, setFollowUpInputByTurn] = useState<Record<string, string>>({});

  // Compression Inspector state
  const [retQuery, setRetQuery] = useState("");
  const [mode, setMode] = useState<"hybrid" | "bm25" | "dense">("hybrid");
  const [rerank, setRerank] = useState(true);
  const [compress, setCompress] = useState(true);
  const [strategy, setStrategy] = useState<"extractive" | "sentence_prune" | "budget_trim">("extractive");
  const [maxTokens, setMaxTokens] = useState<string>("250");
  const [loadingRet, setLoadingRet] = useState(false);
  const [retError, setRetError] = useState("");
  const [retResult, setRetResult] = useState<RetrievalResponse | null>(null);

  useEffect(() => {
    if (!activeWorkspace) return;
    api
      .listDatasets(activeWorkspace.id)
      .then((list) => {
        setDatasets(list);
        if (list[0]) setDatasetId(list[0].id);
      })
      .catch(() => setDatasets([]));
    api
      .listDocuments(activeWorkspace.id)
      .then((docs) => setDocuments(docs))
      .catch(() => setDocuments([]));
  }, [activeWorkspace]);

  const runCopilotQuery = async (promptText: string) => {
    const trimmed = promptText.trim();
    if (!trimmed) return;
    setQuery(trimmed);
    setLoadingQuery(true);
    setQueryError("");
    try {
      const res = await api.queryOrchestrator({
        query: trimmed,
        workspace_id: activeWorkspace?.id,
        dataset_id: datasetId || undefined,
        token_budget: tokenBudget ? Number(tokenBudget) : undefined,
        task_hint: taskHint || undefined,
        enable_multi_step: multiStep,
      });
      const turnId = `turn-${Date.now()}`;
      setChatTurns((prev) => [...prev, { id: turnId, userQuery: trimmed, result: res }]);
      setActiveSectionByTurn((prev) => ({ ...prev, [turnId]: "overview" }));
    } catch (err) {
      setQueryError(err instanceof Error ? err.message : "Query failed.");
    } finally {
      setLoadingQuery(false);
    }
  };

  const handleRunCopilot = async (e: React.FormEvent) => {
    e.preventDefault();
    await runCopilotQuery(query);
  };

  const handleRunRetrieval = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!retQuery.trim()) return;
    setLoadingRet(true);
    setRetError("");
    try {
      const res = await api.retrieveWithCompression({
        query: retQuery.trim(),
        workspace_id: activeWorkspace?.id,
        mode,
        rerank,
        compress,
        compression_strategy: strategy,
        max_context_tokens: maxTokens ? Number(maxTokens) : undefined,
      });
      setRetResult(res);
    } catch (err) {
      setRetError(err instanceof Error ? err.message : "Retrieval failed.");
    } finally {
      setLoadingRet(false);
    }
  };

  const downloadBlob = (content: string, filename: string, mime: string) => {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleDownloadMarkdown = (res: QueryResponse) => {
    const sr = (res.structured_result || {}) as Record<string, any>;
    const exec = sr.executive_report || {};
    const lines: string[] = [
      `# DCR Nexus Executive Report`,
      `**Query:** ${res.query}`,
      `**Workflow:** ${res.intent || "auto"} (${res.workflow_type || "single"})`,
      `**Verification:** ${res.verification_passed ? "Verified" : "Degraded"}`,
      "",
      "## Direct Answer & Insights",
      res.answer,
      "",
    ];
    if (Array.isArray(res.steps) && res.steps.length > 0) {
      lines.push("## Multi-Agent Execution Trace");
      res.steps.forEach((s, i) => {
        lines.push(`${i + 1}. **${s.tool_name}** (${s.agent_name}) — \`${s.status}\`${s.latency_ms != null ? ` (${s.latency_ms} ms)` : ""}`);
      });
      lines.push("");
    }
    if (Array.isArray(exec.anomalies_and_caveats) && exec.anomalies_and_caveats.length > 0) {
      lines.push("## Anomalies & Caveats");
      exec.anomalies_and_caveats.forEach((c: string) => lines.push(`- ${c}`));
      lines.push("");
    }
    if (Array.isArray(exec.risks) && exec.risks.length > 0) {
      lines.push("## Risk Analysis");
      exec.risks.forEach((r: any) => lines.push(`- **[${r.severity}] ${r.title}** (${r.source}): ${r.impact}`));
      lines.push("");
    }
    if (Array.isArray(exec.mitigations) && exec.mitigations.length > 0) {
      lines.push("## Mitigation Plans");
      exec.mitigations.forEach((m: any) =>
        lines.push(`- **[${m.priority}] ${m.action}** — *Expected:* ${m.expected_effect}. *Next Step:* ${m.next_step}`)
      );
      lines.push("");
    }
    if (Array.isArray(res.evidence) && res.evidence.length > 0) {
      lines.push("## Citations & Evidence");
      res.evidence.forEach((e) => lines.push(`- ${e.citation_id} ${e.source_name || "Document"}: ${e.text}`));
    }
    downloadBlob(lines.join("\n"), "dcr-nexus-executive-report.md", "text/markdown;charset=utf-8");
  };

  const handleDownloadJson = (res: QueryResponse) => {
    downloadBlob(JSON.stringify(res, null, 2), "dcr-nexus-executive-report.json", "application/json");
  };

  return (
    <AppShell>
      <div className="mx-auto max-w-6xl space-y-6">
        {/* Header & Tabs */}
        <div className="no-print flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-white">
              AI Copilot &amp; Context Compression
            </h1>
            <p className="mt-1 text-xs text-slate-400">
              Agentic multi-step orchestration across documents, BI analytics, and 4 ML engines.
            </p>
          </div>

          <div className="inline-flex rounded-xl border border-slate-200 bg-white p-1 shadow-sm">
            <button
              onClick={() => setTab("copilot")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                tab === "copilot" ? "bg-indigo-600 text-white" : "text-slate-600 hover:text-slate-950"
              }`}
            >
              <Bot className="h-3.5 w-3.5" />
              Agentic Copilot
            </button>
            <button
              onClick={() => setTab("compression")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                tab === "compression" ? "bg-indigo-600 text-white" : "text-slate-600 hover:text-slate-950"
              }`}
            >
              <Zap className="h-3.5 w-3.5" />
              Compression Inspector
            </button>
          </div>
        </div>

        {tab === "copilot" ? (
          <div className="space-y-6">
            {/* Query Form */}
            <form
              onSubmit={handleRunCopilot}
              className="no-print rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-col gap-3 md:flex-row">
                <input
                  type="text"
                  required
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Ask anything... e.g. 'Summarize total revenue KPI and forecast the next 14 days'"
                  className="flex-1 rounded-xl border border-slate-200 bg-slate-50 px-4 py-2.5 text-sm text-slate-900 outline-none focus:border-indigo-500 focus:bg-white"
                />
                <button
                  type="submit"
                  disabled={loadingQuery}
                  className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-indigo-500 disabled:opacity-60"
                >
                  <Send className="h-4 w-4" />
                  {loadingQuery ? "Orchestrating..." : "Run Query"}
                </button>
              </div>

              <div className="mt-4 flex flex-wrap items-center gap-4 border-t border-slate-100 pt-3 text-xs">
                <div className="flex items-center gap-2">
                  <Sliders className="h-3.5 w-3.5 text-slate-400" />
                  <span className="font-semibold text-slate-600">Dataset:</span>
                  <select
                    value={datasetId}
                    onChange={(e) => setDatasetId(e.target.value)}
                    className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-800"
                  >
                    <option value="">None (Docs / Auto)</option>
                    {datasets.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex items-center gap-2">
                  <span className="font-semibold text-slate-600">Task Hint:</span>
                  <select
                    value={taskHint}
                    onChange={(e) => setTaskHint(e.target.value)}
                    className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-800"
                  >
                    <option value="">Auto Classify</option>
                    <option value="rag">RAG (Documents)</option>
                    <option value="bi">BI Analytics</option>
                    <option value="forecast">Forecasting</option>
                    <option value="anomaly">Anomaly Detection</option>
                    <option value="classification">Classification</option>
                    <option value="clustering">Clustering</option>
                  </select>
                </div>

                <div className="flex items-center gap-2">
                  <span className="font-semibold text-slate-600">Token Budget:</span>
                  <input
                    type="number"
                    min={50}
                    max={16000}
                    value={tokenBudget}
                    onChange={(e) => setTokenBudget(e.target.value)}
                    className="w-20 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-xs font-medium text-slate-800"
                  />
                </div>

                <label className="flex items-center gap-1.5 font-semibold text-slate-600">
                  <input
                    type="checkbox"
                    checked={multiStep}
                    onChange={(e) => setMultiStep(e.target.checked)}
                    className="rounded border-slate-300 text-indigo-600"
                  />
                  Multi-Step Workflow
                </label>

                <span className="ml-auto inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-semibold text-slate-700">
                  <FileText className="h-3 w-3 text-indigo-600" />
                  {documents.length} workspace {documents.length === 1 ? "doc" : "docs"}
                </span>
              </div>
            </form>

            {queryError && (
              <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700">
                {queryError}
              </div>
            )}

            {chatTurns.length > 0 && (
              <div className="space-y-6">
                {chatTurns.map((turn) => {
                  const res = turn.result;
                  const sr = (res.structured_result || {}) as Record<string, any>;
                  const an = sr.anomaly;
                  const fc = sr.forecast;
                  const cl = sr.classification;
                  const cu = sr.clustering;
                  const bi = sr.bi;
                  const exec = sr.executive_report;
                  const fcPts = Array.isArray(fc?.predictions) ? fc.predictions : [];
                  const fcVals = fcPts.map((p: any) => Number(p.predicted_value ?? p.predicted_sales ?? 0));
                  const fcPct =
                    fcVals.length >= 2 && fcVals[0] > 0
                      ? (((fcVals[fcVals.length - 1] - fcVals[0]) / fcVals[0]) * 100).toFixed(2)
                      : null;

                  const hasSignals = Boolean(an || (fc && fcPts.length > 0) || cl || (cu && Array.isArray(cu.clusters)) || bi);
                  const hasRisks = Boolean(
                    exec && ((Array.isArray(exec.risks) && exec.risks.length > 0) || (Array.isArray(exec.mitigations) && exec.mitigations.length > 0))
                  );
                  const riskPrompted = /\b(risk|mitigat|challenge|issue|countermeasure|status|health)\b/i.test(turn.userQuery);
                  const section = activeSectionByTurn[turn.id] || "overview";
                  const setSection = (next: TurnSection) =>
                    setActiveSectionByTurn((prev) => ({ ...prev, [turn.id]: next }));
                  const followUps = buildFollowUpChips(turn.userQuery, res);

                  return (
                    <div key={turn.id} className="space-y-3">
                      {/* User Prompt Bubble */}
                      <div className="no-print flex justify-end">
                        <div className="max-w-2xl rounded-2xl rounded-tr-sm bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white shadow-sm">
                          {turn.userQuery}
                        </div>
                      </div>

                      {/* Assistant Conversational Card */}
                      <div className="print-card rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
                        {/* Top Bar: Badges + Compact Section Tabs */}
                        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Sparkles className="h-4 w-4 text-indigo-600" />
                            <span className="text-sm font-bold text-slate-950">DCR Copilot</span>
                            {res.intent && (
                              <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700">
                                {res.intent} · {res.workflow_type}
                              </span>
                            )}
                            {res.verification_passed ? (
                              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">
                                <CheckCircle2 className="h-3.5 w-3.5" />
                                Verified
                              </span>
                            ) : (
                              <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700">
                                <AlertTriangle className="h-3.5 w-3.5" />
                                Degraded
                              </span>
                            )}
                          </div>

                          <div className="no-print flex flex-wrap items-center gap-2">
                            <div className="flex flex-wrap items-center gap-1 rounded-xl bg-slate-100 p-1 text-xs font-semibold">
                              <button
                                type="button"
                                onClick={() => setSection("overview")}
                                className={`rounded-lg px-2.5 py-1 transition ${
                                  section === "overview" ? "bg-white text-indigo-700 shadow-sm" : "text-slate-600 hover:text-slate-950"
                                }`}
                              >
                                Overview
                              </button>
                              {hasSignals && (
                                <button
                                  type="button"
                                  onClick={() => setSection("signals")}
                                  className={`rounded-lg px-2.5 py-1 transition ${
                                    section === "signals" ? "bg-white text-indigo-700 shadow-sm" : "text-slate-600 hover:text-slate-950"
                                  }`}
                                >
                                  Charts &amp; Signals
                                </button>
                              )}
                              {hasRisks && (
                                <button
                                  type="button"
                                  onClick={() => setSection("risks")}
                                  className={`rounded-lg px-2.5 py-1 transition ${
                                    section === "risks" ? "bg-white text-indigo-700 shadow-sm" : "text-slate-600 hover:text-slate-950"
                                  }`}
                                >
                                  Risks &amp; Mitigations
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => setSection("trace")}
                                className={`rounded-lg px-2.5 py-1 transition ${
                                  section === "trace" ? "bg-white text-indigo-700 shadow-sm" : "text-slate-600 hover:text-slate-950"
                                }`}
                              >
                                Agents &amp; Trace ({(res.steps || []).length})
                              </button>
                              <button
                                type="button"
                                onClick={() => setSection("export")}
                                className={`rounded-lg px-2.5 py-1 transition ${
                                  section === "export" ? "bg-white text-indigo-700 shadow-sm" : "text-slate-600 hover:text-slate-950"
                                }`}
                              >
                                Export
                              </button>
                            </div>
                            <button
                              type="button"
                              onClick={() => window.print()}
                              title="Print / Save PDF Report"
                              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500"
                            >
                              <Printer className="h-3.5 w-3.5" />
                              Print Report
                            </button>
                          </div>
                        </div>

                        {/* TAB 1: OVERVIEW */}
                        {section === "overview" && (
                          <div className="mt-4 space-y-5">
                            <div className="space-y-3 text-sm leading-relaxed text-slate-800">
                              {res.answer.split("\n\n").map((block, idx) => {
                                const lines = block.split("\n").map((l) => l.trim()).filter(Boolean);
                                const heading = lines[0]?.startsWith("**") && lines[0]?.endsWith("**")
                                  ? lines[0].slice(2, -2)
                                  : null;
                                const bodyLines = heading ? lines.slice(1) : lines;
                                const bulletLines = bodyLines.filter((l) => l.startsWith("• ") || l.startsWith("- "));
                                const textLines = bodyLines.filter((l) => !l.startsWith("• ") && !l.startsWith("- "));
                                return (
                                  <div key={idx} className="space-y-1.5">
                                    {heading && (
                                      <p className="text-xs font-bold tracking-wide text-indigo-600 uppercase">
                                        {heading}
                                      </p>
                                    )}
                                    {textLines.length > 0 && (
                                      <p className="text-sm text-slate-800">{textLines.join(" ")}</p>
                                    )}
                                    {bulletLines.length > 0 && (
                                      <ul className="space-y-1.5 pl-1">
                                        {bulletLines.map((b, bIdx) => (
                                          <li key={bIdx} className="flex items-start gap-2 text-sm text-slate-700">
                                            <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-indigo-500" />
                                            <span>{b.replace(/^[•-]\s*/, "")}</span>
                                          </li>
                                        ))}
                                      </ul>
                                    )}
                                  </div>
                                );
                              })}
                            </div>

                            {/* Compact Snapshot Strip */}
                            {hasSignals && (
                              <div className="grid gap-2.5 sm:grid-cols-4 text-xs">
                                {fc && fcPts.length > 0 && (
                                  <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
                                    <p className="text-slate-500">Forecast ({fcPts.length}d)</p>
                                    <p className="mt-1 font-bold text-indigo-600">
                                      {fcVals[0]?.toFixed(2)} → {fcVals[fcVals.length - 1]?.toFixed(2)}
                                      {fcPct != null ? ` (${Number(fcPct) >= 0 ? "+" : ""}${fcPct}%)` : ""}
                                    </p>
                                    <p className="mt-0.5 text-[11px] text-slate-500">
                                      Band: {Math.min(...fcVals).toFixed(2)} – {Math.max(...fcVals).toFixed(2)}
                                    </p>
                                  </div>
                                )}
                                {an && (
                                  <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
                                    <p className="text-slate-500">Anomalies</p>
                                    <p className="mt-1 font-bold text-amber-600">
                                      {String(an.anomaly_count ?? 0)} / {String(an.total_rows ?? 0)} ({(Number(an.anomaly_rate ?? 0) * 100).toFixed(2)}%)
                                    </p>
                                  </div>
                                )}
                                {cu && Array.isArray(cu.clusters) && (
                                  <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
                                    <p className="text-slate-500">Market Regimes</p>
                                    <p className="mt-1 font-bold text-emerald-600">{cu.clusters.length} clusters</p>
                                  </div>
                                )}
                                {cl && (
                                  <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
                                    <p className="text-slate-500">Classification</p>
                                    <p className="mt-1 font-bold text-slate-900">
                                      {String(cl.positive_count ?? 0)} positive ({(Number(cl.positive_rate ?? 0) * 100).toFixed(1)}%)
                                    </p>
                                  </div>
                                )}
                              </div>
                            )}

                            {/* Surface Risks & Mitigations directly in Overview when requested */}
                            {riskPrompted && hasRisks && (
                              <div className="grid gap-4 md:grid-cols-2">
                                {Array.isArray(exec.risks) && exec.risks.length > 0 && (
                                  <div className="rounded-xl border border-red-200 bg-red-50/50 p-4 text-xs">
                                    <p className="flex items-center gap-1.5 font-bold text-red-900">
                                      <ShieldAlert className="h-4 w-4 text-red-600" />
                                      Key Risks
                                    </p>
                                    <div className="mt-2 space-y-2">
                                      {exec.risks.map((r: any, i: number) => (
                                        <div key={i} className="rounded-lg bg-white/85 p-2.5">
                                          <div className="flex items-center justify-between font-semibold text-slate-900">
                                            <span>{r.title}</span>
                                            <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] text-red-700">{r.severity}</span>
                                          </div>
                                          <p className="mt-1 text-slate-600">{r.impact}</p>
                                        </div>
                                      ))}
                                    </div>
                                  </div>
                                )}
                                {Array.isArray(exec.mitigations) && exec.mitigations.length > 0 && (
                                  <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 text-xs">
                                    <p className="flex items-center gap-1.5 font-bold text-emerald-900">
                                      <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                                      Mitigation Steps
                                    </p>
                                    <div className="mt-2 space-y-2">
                                      {exec.mitigations.map((m: any, i: number) => (
                                        <div key={i} className="rounded-lg bg-white/85 p-2.5">
                                          <div className="flex items-center justify-between font-semibold text-slate-900">
                                            <span>{m.action}</span>
                                            <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] text-emerald-700">{m.priority}</span>
                                          </div>
                                          <p className="mt-1 text-slate-600">{m.expected_effect}</p>
                                          <p className="mt-0.5 font-medium text-indigo-700">Next: {m.next_step}</p>
                                        </div>
                                      ))}
                                    </div>
                                  </div>
                                )}
                              </div>
                            )}

                            {/* Collapsible Supporting Evidence Drawer at bottom of Overview */}
                            {res.evidence && res.evidence.length > 0 && (
                              <details className="no-print rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                                <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 text-xs font-bold text-slate-800">
                                  <span className="flex items-center gap-1.5">
                                    <FileText className="h-3.5 w-3.5 text-sky-600" />
                                    Supporting Evidence ({res.evidence.length})
                                  </span>
                                  <div className="flex flex-wrap gap-1.5">
                                    {Array.from(
                                      new Set(res.evidence.map((ev) => `${ev.citation_id} ${ev.source_name || "Document"}`))
                                    )
                                      .slice(0, 3)
                                      .map((chip) => (
                                        <span
                                          key={chip}
                                          className="rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600"
                                        >
                                          {chip}
                                        </span>
                                      ))}
                                  </div>
                                </summary>
                                <div className="mt-3 space-y-2">
                                  {res.evidence.map((ev) => (
                                    <details
                                      key={ev.citation_id + (ev.chunk_id || "")}
                                      className="rounded-lg border border-slate-200 bg-white p-2.5 text-xs"
                                    >
                                      <summary className="flex cursor-pointer items-center justify-between font-semibold text-slate-700">
                                        <span>
                                          {ev.citation_id} {ev.source_name || "Document"}
                                        </span>
                                        <span className="text-slate-500">
                                          Score: {ev.retrieval_score?.toFixed(3) ?? "—"}
                                          {ev.rerank_score != null ? ` · Rerank: ${ev.rerank_score.toFixed(3)}` : ""}
                                        </span>
                                      </summary>
                                      <p className="mt-1.5 leading-relaxed text-slate-600">{ev.text}</p>
                                    </details>
                                  ))}
                                </div>
                              </details>
                            )}
                          </div>
                        )}

                        {/* TAB 2: CHARTS & SIGNALS */}
                        {section === "signals" && hasSignals && (
                          <div className="mt-4 space-y-5">
                            {an && (
                              <div className="grid gap-3 sm:grid-cols-4 text-xs">
                                <div className="rounded-xl bg-slate-50 p-3">
                                  <p className="text-slate-500">Total Rows</p>
                                  <p className="mt-1 text-base font-bold text-slate-950">{String(an.total_rows ?? 0)}</p>
                                </div>
                                <div className="rounded-xl bg-slate-50 p-3">
                                  <p className="text-slate-500">Anomalies</p>
                                  <p className="mt-1 text-base font-bold text-amber-600">{String(an.anomaly_count ?? 0)}</p>
                                </div>
                                <div className="rounded-xl bg-slate-50 p-3">
                                  <p className="text-slate-500">Rate</p>
                                  <p className="mt-1 text-base font-bold text-indigo-600">
                                    {(Number(an.anomaly_rate ?? 0) * 100).toFixed(2)}%
                                  </p>
                                </div>
                                <div className="rounded-xl bg-slate-50 p-3">
                                  <p className="text-slate-500">Score Range</p>
                                  <p className="mt-1 text-sm font-bold text-slate-800">
                                    {Number(an.min_score ?? 0).toFixed(3)} .. {Number(an.max_score ?? 0).toFixed(3)}
                                  </p>
                                </div>
                              </div>
                            )}

                            {fc && fcPts.length > 0 && (
                              <div className="space-y-3">
                                <div className="grid gap-3 sm:grid-cols-5 text-xs">
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Forecast Model</p>
                                    <p className="mt-1 font-bold text-slate-950">{String(fc.model_name ?? "")}</p>
                                  </div>
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Start → End</p>
                                    <p className="mt-1 font-bold text-indigo-600">
                                      {fcVals[0]?.toFixed(2)} → {fcVals[fcVals.length - 1]?.toFixed(2)}
                                    </p>
                                  </div>
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Net Change</p>
                                    <p className="mt-1 font-bold text-slate-950">
                                      {fcPct != null ? `${Number(fcPct) >= 0 ? "+" : ""}${fcPct}%` : "—"}
                                    </p>
                                  </div>
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Min–Max Band</p>
                                    <p className="mt-1 font-bold text-slate-800">
                                      {Math.min(...fcVals).toFixed(2)} – {Math.max(...fcVals).toFixed(2)}
                                    </p>
                                  </div>
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Source</p>
                                    <p className="mt-1 font-bold text-emerald-600">{String(fc.model_source ?? "")}</p>
                                  </div>
                                </div>
                                <div className="h-56 w-full rounded-xl border border-slate-100 bg-slate-50/60 p-2">
                                  <ResponsiveContainer width="100%" height="100%">
                                    <LineChart data={fcPts}>
                                      <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" />
                                      <XAxis dataKey="date" tick={{ fontSize: 10, fill: "#64748B" }} />
                                      <YAxis domain={["auto", "auto"]} tick={{ fontSize: 10, fill: "#64748B" }} />
                                      <Tooltip />
                                      <Legend wrapperStyle={{ fontSize: "11px" }} />
                                      <Line
                                        name="Predicted Price"
                                        type="monotone"
                                        dataKey="predicted_value"
                                        stroke="#4F46E5"
                                        strokeWidth={2.5}
                                        dot={{ r: 2.5 }}
                                      />
                                    </LineChart>
                                  </ResponsiveContainer>
                                </div>
                                <div className="max-h-44 overflow-auto rounded-xl border border-slate-100">
                                  <table className="w-full text-left text-xs">
                                    <thead className="bg-slate-50 text-slate-500">
                                      <tr>
                                        <th className="px-3 py-1.5 font-semibold">Date</th>
                                        <th className="px-3 py-1.5 font-semibold">Predicted Value</th>
                                      </tr>
                                    </thead>
                                    <tbody className="divide-y divide-slate-100">
                                      {fcPts.map((pt: any, i: number) => (
                                        <tr key={i} className="hover:bg-slate-50/70">
                                          <td className="px-3 py-1.5 font-medium text-slate-700">{String(pt.date ?? `P${i + 1}`)}</td>
                                          <td className="px-3 py-1.5 font-semibold text-indigo-600">
                                            {Number(pt.predicted_value ?? pt.predicted_sales ?? 0).toFixed(2)}
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              </div>
                            )}

                            {cu && Array.isArray(cu.clusters) && (
                              <div className="space-y-3">
                                <div className="grid gap-3 sm:grid-cols-3 text-xs">
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Segmented Rows</p>
                                    <p className="mt-1 text-base font-bold text-slate-950">{String(cu.total_rows ?? 0)}</p>
                                  </div>
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Active Clusters</p>
                                    <p className="mt-1 text-base font-bold text-emerald-600">{cu.clusters.length}</p>
                                  </div>
                                  <div className="rounded-xl bg-slate-50 p-3">
                                    <p className="text-slate-500">Source</p>
                                    <p className="mt-1 text-base font-bold text-indigo-600">{String(cu.model_source ?? "")}</p>
                                  </div>
                                </div>
                                <div className="h-44 w-full rounded-xl border border-slate-100 bg-slate-50/60 p-2">
                                  <ResponsiveContainer width="100%" height="100%">
                                    <BarChart data={cu.clusters.map((c: any) => ({ label: `Cluster ${c.cluster_id}`, count: c.count }))}>
                                      <XAxis dataKey="label" tick={{ fontSize: 10, fill: "#64748B" }} />
                                      <YAxis tick={{ fontSize: 10, fill: "#64748B" }} />
                                      <Tooltip />
                                      <Bar dataKey="count" fill="#10B981" maxBarSize={48} radius={[6, 6, 0, 0]} />
                                    </BarChart>
                                  </ResponsiveContainer>
                                </div>
                              </div>
                            )}

                            {bi && (
                              <div className="rounded-xl bg-slate-50 p-3 text-xs text-slate-700">
                                {String(bi.answer ?? bi.summary ?? "BI analysis completed.")}
                              </div>
                            )}

                            {exec && Array.isArray(exec.anomalies_and_caveats) && exec.anomalies_and_caveats.length > 0 && (
                              <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-4 text-xs">
                                <p className="font-bold text-amber-900">Anomalies, Outliers &amp; Data/Model Caveats</p>
                                <ul className="mt-2 list-disc space-y-1 pl-4 text-amber-800">
                                  {exec.anomalies_and_caveats.map((c: string, i: number) => (
                                    <li key={i}>{c}</li>
                                  ))}
                                </ul>
                              </div>
                            )}
                          </div>
                        )}

                        {/* TAB 3: RISKS & MITIGATIONS */}
                        {section === "risks" && hasRisks && (
                          <div className="mt-4 grid gap-4 md:grid-cols-2">
                            {Array.isArray(exec.risks) && exec.risks.length > 0 && (
                              <div className="rounded-xl border border-red-200 bg-red-50/50 p-4 text-xs">
                                <p className="flex items-center gap-1.5 font-bold text-red-900">
                                  <ShieldAlert className="h-4 w-4 text-red-600" />
                                  Risk Analysis
                                </p>
                                <div className="mt-2 space-y-2">
                                  {exec.risks.map((r: any, i: number) => (
                                    <div key={i} className="rounded-lg bg-white/80 p-2.5">
                                      <div className="flex items-center justify-between font-semibold text-slate-900">
                                        <span>{r.title}</span>
                                        <span className="rounded bg-red-100 px-1.5 py-0.5 text-[10px] text-red-700">
                                          {r.severity}
                                        </span>
                                      </div>
                                      <p className="mt-1 text-slate-600">{r.impact}</p>
                                    </div>
                                  ))}
                                </div>
                              </div>
                            )}

                            {Array.isArray(exec.mitigations) && exec.mitigations.length > 0 && (
                              <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 text-xs">
                                <p className="flex items-center gap-1.5 font-bold text-emerald-900">
                                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                                  Mitigation Plans
                                </p>
                                <div className="mt-2 space-y-2">
                                  {exec.mitigations.map((m: any, i: number) => (
                                    <div key={i} className="rounded-lg bg-white/80 p-2.5">
                                      <div className="flex items-center justify-between font-semibold text-slate-900">
                                        <span>{m.action}</span>
                                        <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] text-emerald-700">
                                          {m.priority}
                                        </span>
                                      </div>
                                      <p className="mt-1 text-slate-600">{m.expected_effect}</p>
                                      <p className="mt-0.5 font-medium text-indigo-700">Next: {m.next_step}</p>
                                    </div>
                                  ))}
                                </div>
                              </div>
                            )}
                          </div>
                        )}

                        {/* TAB 4: AGENTS & TRACE */}
                        {section === "trace" && (
                          <div className="mt-4 space-y-4">
                            <div className="grid gap-3 md:grid-cols-2">
                              {(res.steps || []).map((s, idx) => (
                                <div
                                  key={s.step_id}
                                  className="rounded-xl border border-slate-100 bg-slate-50 p-3 text-xs"
                                >
                                  <div className="flex items-center justify-between">
                                    <span className="font-bold text-slate-900">
                                      {idx + 1}. {s.tool_name}
                                    </span>
                                    <span
                                      className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                                        s.status === "ok"
                                          ? "bg-emerald-100 text-emerald-700"
                                          : "bg-amber-100 text-amber-700"
                                      }`}
                                    >
                                      {s.status}
                                    </span>
                                  </div>
                                  <p className="mt-1 text-slate-500">{s.agent_name}</p>
                                  {(s as any).summary && <p className="mt-1 text-slate-700">{(s as any).summary}</p>}
                                  {s.latency_ms != null && (
                                    <p className="mt-1 text-[11px] font-medium text-slate-400">{s.latency_ms} ms</p>
                                  )}
                                  {s.error && <p className="mt-1 text-amber-700">{s.error}</p>}
                                </div>
                              ))}
                            </div>

                            {res.routing_reason && (
                              <p className="text-xs text-slate-500">
                                <span className="font-semibold">Routing:</span> {res.routing_reason}
                              </p>
                            )}

                            {res.structured_result && (
                              <details className="no-print rounded-xl border border-slate-200 bg-slate-50 p-3">
                                <summary className="cursor-pointer text-xs font-semibold text-slate-600 hover:text-slate-950">
                                  Raw Payload
                                </summary>
                                <pre className="mt-3 max-h-72 overflow-auto rounded-lg bg-slate-950 p-3 text-xs text-slate-100">
                                  {JSON.stringify(res.structured_result, null, 2)}
                                </pre>
                              </details>
                            )}
                          </div>
                        )}

                        {/* TAB 5: EXPORT */}
                        {section === "export" && (
                          <div className="no-print mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-slate-100 bg-slate-50 p-4">
                            <span className="text-xs font-semibold text-slate-600 mr-auto">
                              Export this executive response:
                            </span>
                            <button
                              type="button"
                              onClick={() => handleDownloadMarkdown(res)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                            >
                              <Download className="h-3.5 w-3.5 text-indigo-600" />
                              Download .md
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDownloadJson(res)}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                            >
                              <FileJson className="h-3.5 w-3.5 text-sky-600" />
                              Download .json
                            </button>
                            <button
                              type="button"
                              onClick={() => window.print()}
                              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500"
                            >
                              <Printer className="h-3.5 w-3.5" />
                              Print Report
                            </button>
                          </div>
                        )}

                        {/* Print-only executive summary of signals & risks so Print Report always includes everything */}
                        <div className="print-only mt-4 space-y-3 border-t border-slate-200 pt-3 text-xs">
                          {fc && fcPts.length > 0 && (
                            <p>
                              <strong>14-Day Forecast:</strong> {fcVals[0]?.toFixed(2)} → {fcVals[fcVals.length - 1]?.toFixed(2)} ({fcPct != null ? `${Number(fcPct) >= 0 ? "+" : ""}${fcPct}%` : "—"}), band {Math.min(...fcVals).toFixed(2)}–{Math.max(...fcVals).toFixed(2)}.
                            </p>
                          )}
                          {hasRisks && Array.isArray(exec?.mitigations) && exec.mitigations.length > 0 && (
                            <div>
                              <strong>Key Risks &amp; Mitigations:</strong>
                              <ul className="mt-1 list-disc pl-4">
                                {exec.mitigations.map((m: any, i: number) => (
                                  <li key={i}>[{m.priority}] {m.action} — {m.expected_effect}</li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </div>

                        {/* Interactive Suggested Follow-Up Chips + Typed Follow-Up Input */}
                        <div className="no-print mt-5 space-y-3 border-t border-slate-100 pt-3">
                          <div>
                            <p className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                              Suggested Follow-Ups
                            </p>
                            <div className="flex flex-wrap gap-2">
                              {followUps.map((chip) => (
                                <button
                                  key={chip}
                                  type="button"
                                  disabled={loadingQuery}
                                  onClick={() => runCopilotQuery(chip)}
                                  className="inline-flex items-center gap-1.5 rounded-full border border-indigo-200 bg-indigo-50/70 px-3 py-1.5 text-xs font-medium text-indigo-700 transition hover:bg-indigo-100 disabled:opacity-50"
                                >
                                  <Sparkles className="h-3 w-3" />
                                  {chip}
                                </button>
                              ))}
                            </div>
                          </div>

                          <form
                            onSubmit={(e) => {
                              e.preventDefault();
                              const nextQ = (followUpInputByTurn[turn.id] || "").trim();
                              if (!nextQ || loadingQuery) return;
                              setFollowUpInputByTurn((prev) => ({ ...prev, [turn.id]: "" }));
                              runCopilotQuery(nextQ);
                            }}
                            className="flex items-center gap-2"
                          >
                            <input
                              type="text"
                              value={followUpInputByTurn[turn.id] || ""}
                              onChange={(e) =>
                                setFollowUpInputByTurn((prev) => ({ ...prev, [turn.id]: e.target.value }))
                              }
                              placeholder="Ask a follow-up question in this conversation..."
                              className="flex-1 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs text-slate-900 outline-none focus:border-indigo-500 focus:bg-white"
                            />
                            <button
                              type="submit"
                              disabled={loadingQuery || !(followUpInputByTurn[turn.id] || "").trim()}
                              className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                            >
                              <Send className="h-3.5 w-3.5" />
                              Ask
                            </button>
                          </form>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        ) : (
          /* Compression Inspector Tab */
          <div className="space-y-6">
            <form
              onSubmit={handleRunRetrieval}
              className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex flex-col gap-3 md:flex-row">
                <input
                  type="text"
                  required
                  value={retQuery}
                  onChange={(e) => setRetQuery(e.target.value)}
                  placeholder="Enter retrieval query to inspect reranking & dynamic context compression..."
                  className="flex-1 rounded-xl border border-slate-200 bg-slate-50 px-4 py-2.5 text-sm text-slate-900 outline-none focus:border-indigo-500 focus:bg-white"
                />
                <button
                  type="submit"
                  disabled={loadingRet}
                  className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-indigo-500 disabled:opacity-60"
                >
                  <Zap className="h-4 w-4" />
                  {loadingRet ? "Compressing..." : "Inspect"}
                </button>
              </div>

              <div className="mt-4 flex flex-wrap items-center gap-4 border-t border-slate-100 pt-3 text-xs">
                <select
                  value={mode}
                  onChange={(e) => setMode(e.target.value as "hybrid" | "bm25" | "dense")}
                  className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 font-medium text-slate-800"
                >
                  <option value="hybrid">Hybrid</option>
                  <option value="bm25">BM25</option>
                  <option value="dense">Dense</option>
                </select>

                <select
                  value={strategy}
                  onChange={(e) =>
                    setStrategy(e.target.value as "extractive" | "sentence_prune" | "budget_trim")
                  }
                  className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 font-medium text-slate-800"
                >
                  <option value="extractive">Extractive</option>
                  <option value="sentence_prune">Sentence Prune</option>
                  <option value="budget_trim">Budget Trim</option>
                </select>

                <div className="flex items-center gap-1.5">
                  <span className="font-semibold text-slate-600">Max Tokens:</span>
                  <input
                    type="number"
                    min={32}
                    max={16000}
                    value={maxTokens}
                    onChange={(e) => setMaxTokens(e.target.value)}
                    className="w-24 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 font-medium text-slate-800"
                    placeholder="250"
                  />
                </div>

                <label className="flex items-center gap-1.5 font-semibold text-slate-600">
                  <input type="checkbox" checked={rerank} onChange={(e) => setRerank(e.target.checked)} />
                  Rerank
                </label>
                <label className="flex items-center gap-1.5 font-semibold text-slate-600">
                  <input type="checkbox" checked={compress} onChange={(e) => setCompress(e.target.checked)} />
                  Compress
                </label>
              </div>
            </form>

            {retError && (
              <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-medium text-red-700">
                {retError}
              </div>
            )}

            {retResult && (() => {
              const origChars =
                retResult.original_chars ??
                retResult.hits.reduce((acc, h) => acc + (h.text?.length || 0), 0);
              const compChars =
                retResult.compressed_chars ??
                (retResult.compressed
                  ? retResult.hits.reduce((acc, h) => acc + (h.compressed_text?.length || 0), 0)
                  : origChars);
              const ratio =
                retResult.compression_ratio ??
                (origChars > 0 ? compChars / origChars : 0);

              return (
              <div className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-3">
                  <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                    <p className="text-xs text-slate-500">Original Chars</p>
                    <p className="mt-1 text-xl font-bold text-slate-950">{origChars}</p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                    <p className="text-xs text-slate-500">Compressed Chars</p>
                    <p className="mt-1 text-xl font-bold text-indigo-600">{compChars}</p>
                  </div>
                  <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
                    <p className="text-xs text-slate-500">Compression Ratio</p>
                    <p className="mt-1 text-xl font-bold text-emerald-600">
                      {(ratio * 100).toFixed(1)}%
                    </p>
                  </div>
                </div>

                {retResult.compressed_context && (
                  <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                    <h3 className="text-sm font-bold text-slate-950">Compressed Context Payload</h3>
                    <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-slate-700">
                      {retResult.compressed_context}
                    </p>
                  </div>
                )}

                {retResult.hits.length > 0 && (
                  <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                    <h3 className="text-sm font-bold text-slate-950">
                      Retrieved Hits Breakdown ({retResult.hits.length})
                    </h3>
                    <div className="mt-3 space-y-3">
                      {retResult.hits.map((h) => (
                        <div
                          key={h.chunk_id}
                          className="rounded-xl border border-slate-100 bg-slate-50 p-3.5 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 font-semibold text-slate-800">
                            <span>
                              #{h.rank} · {h.source_name || h.doc_id || h.chunk_id}
                            </span>
                            <span className="text-slate-500">
                              Score: {h.retrieval_score.toFixed(3)}
                              {h.rerank_score != null ? ` · Rerank: ${h.rerank_score.toFixed(3)}` : ""}
                              {h.compression_ratio != null
                                ? ` · Ratio: ${(h.compression_ratio * 100).toFixed(1)}%`
                                : ""}
                            </span>
                          </div>
                          <p className="mt-2 whitespace-pre-wrap text-slate-700">
                            {h.compressed_text || h.text}
                          </p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
              );
            })()}
          </div>
        )}
      </div>
    </AppShell>
  );
}

"use client";

import { useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Cpu,
  Layers,
  Play,
  RefreshCw,
  ShieldCheck,
  TrendingUp,
} from "lucide-react";
import {
  Bar,
  BarChart,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import AppShell from "@/components/AppShell";
import { useTenant } from "@/context/TenantContext";
import { api } from "@/lib/api";

type MLTask = "forecast" | "anomaly" | "classification" | "clustering";

const TABS: Array<{ id: MLTask; label: string; icon: typeof TrendingUp }> = [
  { id: "forecast", label: "Forecasting", icon: TrendingUp },
  { id: "anomaly", label: "Anomaly Detection", icon: AlertTriangle },
  { id: "classification", label: "Classification", icon: ShieldCheck },
  { id: "clustering", label: "Clustering", icon: Layers },
];

export default function MLStudioPage() {
  const { activeWorkspace } = useTenant();
  const [task, setTask] = useState<MLTask>("forecast");
  const [datasets, setDatasets] = useState<Array<{ id: string; name: string }>>([]);
  const [datasetId, setDatasetId] = useState("");
  const [horizon, setHorizon] = useState(14);

  const [modelStatus, setModelStatus] = useState<{
    active_model_source: string;
    active_model_name: string;
    active_model_version: string;
    has_workspace_model: boolean;
  } | null>(null);

  const [booting, setBooting] = useState(false);
  const [retraining, setRetraining] = useState(false);
  const [runStatus, setRunStatus] = useState("");
  const [error, setError] = useState("");
  const [result, setResult] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    if (!activeWorkspace) return;
    api
      .listDatasets(activeWorkspace.id)
      .then((list) => {
        setDatasets(list);
        if (list[0]) setDatasetId(list[0].id);
      })
      .catch(() => setDatasets([]));
  }, [activeWorkspace]);

  useEffect(() => {
    if (!activeWorkspace) return;
    api
      .mlModelStatus(activeWorkspace.id, task)
      .then((s) => setModelStatus(s))
      .catch(() => setModelStatus(null));
    setError("");
    if (!datasetId) {
      setResult(null);
      setRunStatus("");
      return;
    }
    api
      .mlLatest(activeWorkspace.id, datasetId, task)
      .then((latest) => {
        setResult(latest.latest_prediction || null);
        const r = latest.latest_training_run;
        if (r) {
          const metrics = r.metrics_json || {};
          const metricStr =
            metrics.val_mae != null
              ? ` · MAE: ${Number(metrics.val_mae).toFixed(2)}`
              : metrics.silhouette_score != null
              ? ` · Silhouette: ${Number(metrics.silhouette_score).toFixed(3)}`
              : "";
          setRunStatus(`${r.status}${r.promoted ? " (Promoted)" : ""}${metricStr}`);
        } else {
          setRunStatus("idle");
        }
      })
      .catch(() => {
        setResult(null);
        setRunStatus("");
      });
  }, [activeWorkspace, datasetId, task]);

  const handleRunInference = async () => {
    if (!activeWorkspace || !datasetId) return;
    setBooting(true);
    setError("");
    try {
      let res: Record<string, unknown>;
      if (task === "forecast") {
        res = await api.mlForecast(activeWorkspace.id, datasetId, horizon);
      } else if (task === "anomaly") {
        res = await api.mlAnomalyDetect(activeWorkspace.id, datasetId, 20);
      } else if (task === "classification") {
        res = await api.mlClassify(activeWorkspace.id, datasetId, 20);
      } else {
        res = await api.mlSegment(activeWorkspace.id, datasetId, 20);
      }
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Inference failed.");
    } finally {
      setBooting(false);
    }
  };

  const handleRetrain = async () => {
    if (!activeWorkspace || !datasetId) return;
    setRetraining(true);
    setRunStatus("queued");
    setError("");
    try {
      const run = await api.mlRetrain(activeWorkspace.id, datasetId, task);
      setRunStatus(run.status);
      for (let attempt = 0; attempt < 20; attempt++) {
        await new Promise((r) => setTimeout(r, 1500));
        const updated = await api.mlTrainingRun(activeWorkspace.id, run.id);
        const metrics = updated.metrics_json || {};
        const metricStr =
          metrics.val_mae != null
            ? ` · MAE: ${Number(metrics.val_mae).toFixed(2)}`
            : metrics.silhouette_score != null
            ? ` · Silhouette: ${Number(metrics.silhouette_score).toFixed(3)}`
            : "";
        setRunStatus(`${updated.status}${updated.promoted ? " (Promoted)" : ""}${metricStr}`);
        if (updated.status === "failed" && updated.error_message) {
          setError(updated.error_message);
        } else if (updated.status === "rejected" && updated.rejection_reason) {
          setError(updated.rejection_reason);
        }
        if (["completed", "rejected", "failed"].includes(updated.status)) {
          const st = await api.mlModelStatus(activeWorkspace.id, task);
          setModelStatus(st);
          break;
        }
      }
      setRetraining(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retraining failed.");
      setRetraining(false);
    }
  };

  return (
    <AppShell>
      <div className="mx-auto max-w-7xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-white">Predictive ML Studio</h1>
            <p className="text-xs text-slate-400">
              Cold-start base models + workspace-specific retraining with MLflow tracking.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <select
              value={datasetId}
              onChange={(e) => setDatasetId(e.target.value)}
              className="rounded-xl border border-white/15 bg-[#11182B] px-3 py-2 text-xs font-semibold text-white outline-none"
            >
              {datasets.length === 0 && <option value="">No datasets uploaded</option>}
              {datasets.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>

            {task === "forecast" && (
              <input
                type="number"
                min={1}
                max={90}
                value={horizon}
                onChange={(e) => setHorizon(Number(e.target.value))}
                className="w-20 rounded-xl border border-white/15 bg-[#11182B] px-3 py-2 text-xs font-semibold text-white outline-none"
                title="Forecast horizon (days)"
              />
            )}

            <button
              onClick={handleRunInference}
              disabled={booting || !datasetId}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow-lg shadow-indigo-600/25 hover:bg-indigo-500 disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {booting ? "Booting Model..." : "Run Prediction"}
            </button>

            <button
              onClick={handleRetrain}
              disabled={retraining || !datasetId}
              className="inline-flex items-center gap-2 rounded-xl border border-white/15 bg-white/5 px-4 py-2 text-xs font-semibold text-white hover:bg-white/10 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${retraining ? "animate-spin" : ""}`} />
              {retraining ? "Training..." : "Retrain Workspace"}
            </button>
          </div>
        </div>

        {/* 4 Engine Tabs */}
        <div className="flex flex-wrap gap-2">
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = task === t.id;
            return (
              <button
                key={t.id}
                onClick={() => setTask(t.id)}
                className={`inline-flex items-center gap-2 rounded-xl px-4 py-2.5 text-xs font-semibold transition ${
                  active
                    ? "border border-indigo-400/40 bg-indigo-600/20 text-white shadow-[0_0_20px_rgba(99,102,241,0.2)]"
                    : "border border-white/10 bg-[#11182B] text-slate-400 hover:text-white"
                }`}
              >
                <Icon className="h-4 w-4" />
                {t.label}
              </button>
            );
          })}
        </div>

        {/* Model Status Banner */}
        {modelStatus && (
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-white/10 bg-[#11182B] px-5 py-4 text-xs">
            <div className="flex items-center gap-3">
              <Cpu className="h-5 w-5 text-indigo-400" />
              <div>
                <p className="font-bold text-white">{modelStatus.active_model_name}</p>
                <p className="text-slate-400">Version: {modelStatus.active_model_version}</p>
              </div>
            </div>
            <div className="flex items-center gap-3">
              {runStatus && (
                <span className="rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-1 font-semibold text-indigo-300">
                  Retrain: {runStatus}
                </span>
              )}
              <span
                className={`rounded-full px-3 py-1 font-semibold ${
                  modelStatus.active_model_source === "workspace"
                    ? "border border-emerald-400/30 bg-emerald-500/15 text-emerald-300"
                    : "border border-cyan-400/30 bg-cyan-500/15 text-cyan-300"
                }`}
              >
                Source: {modelStatus.active_model_source}
              </span>
            </div>
          </div>
        )}

        {error && (
          <div className="rounded-xl border border-red-400/30 bg-red-500/15 px-4 py-3 text-xs text-red-200">
            {error}
          </div>
        )}

        {/* Booting Animation */}
        {booting && (
          <div className="flex items-center justify-center gap-3 rounded-2xl border border-indigo-400/30 bg-indigo-500/10 p-8 text-sm font-semibold text-indigo-200">
            <Activity className="h-5 w-5 animate-pulse text-indigo-400" />
            Booting {task} model &amp; normalizing workspace schema...
          </div>
        )}

        {/* Results */}
        {result && !booting && (
          <div className="space-y-4 rounded-2xl border border-white/10 bg-[#11182B] p-6 shadow-lg">
            {task === "forecast" && Array.isArray(result.predictions) && (
              <>
                <div className="grid gap-4 sm:grid-cols-3">
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Model</p>
                    <p className="mt-1 font-bold text-white">{String(result.model_name || "")}</p>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Horizon</p>
                    <p className="mt-1 font-bold text-indigo-300">{result.predictions.length} periods</p>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Source</p>
                    <p className="mt-1 font-bold text-emerald-300">{String(result.model_source || "")}</p>
                  </div>
                </div>
                <div className="h-64 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={result.predictions as Array<Record<string, unknown>>}>
                      <XAxis dataKey="date" tick={{ fontSize: 10, fill: "#94A3B8" }} />
                      <YAxis domain={["auto", "auto"]} tick={{ fontSize: 10, fill: "#94A3B8" }} />
                      <Tooltip
                        contentStyle={{ backgroundColor: "#0E1528", borderColor: "rgba(255,255,255,0.15)", fontSize: "12px" }}
                      />
                      <Line type="monotone" dataKey="predicted_value" stroke="#818CF8" strokeWidth={2.5} dot={false} />
                    </LineChart>
                  </ResponsiveContainer>
                </div>
                <div className="max-h-60 overflow-auto rounded-xl border border-white/10">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-white/10 bg-white/5 text-slate-400">
                      <tr>
                        <th className="px-3 py-2">Date</th>
                        <th className="px-3 py-2">Predicted Value</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/5 text-slate-200">
                      {(result.predictions as Array<Record<string, unknown>>).map((p, idx) => (
                        <tr key={idx}>
                          <td className="px-3 py-2">{String(p.date ?? "")}</td>
                          <td className="px-3 py-2 font-semibold text-indigo-300">
                            {Number(p.predicted_value ?? p.predicted_sales ?? 0).toFixed(2)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}

            {task === "anomaly" && (
              <>
                <div className="grid gap-4 sm:grid-cols-4">
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Total Rows</p>
                    <p className="mt-1 text-lg font-bold text-white">{String(result.total_rows ?? 0)}</p>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Anomalies Flagged</p>
                    <p className="mt-1 text-lg font-bold text-amber-300">{String(result.anomaly_count ?? 0)}</p>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Anomaly Rate</p>
                    <p className="mt-1 text-lg font-bold text-cyan-300">
                      {(Number(result.anomaly_rate ?? 0) * 100).toFixed(2)}%
                    </p>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Score Range</p>
                    <p className="mt-1 text-sm font-bold text-slate-200">
                      {Number(result.min_score ?? 0).toFixed(3)} .. {Number(result.max_score ?? 0).toFixed(3)}
                    </p>
                  </div>
                </div>
                {Array.isArray(result.top_anomalies) && result.top_anomalies.length > 0 && (
                  <div className="overflow-x-auto rounded-xl border border-white/10">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-white/10 bg-white/5 text-slate-400">
                        <tr>
                          <th className="px-3 py-2">Date</th>
                          <th className="px-3 py-2">Row</th>
                          <th className="px-3 py-2">Amount</th>
                          <th className="px-3 py-2">Score</th>
                          <th className="px-3 py-2">Flagged</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/5 text-slate-200">
                        {(result.top_anomalies as Array<Record<string, unknown>>).slice(0, 10).map((row, idx) => (
                          <tr key={idx}>
                            <td className="px-3 py-2">{String(row.date ?? "—")}</td>
                            <td className="px-3 py-2 text-slate-400">{String(row.row_index ?? idx)}</td>
                            <td className="px-3 py-2">{String(row.amount ?? "—")}</td>
                            <td className="px-3 py-2">{Number(row.anomaly_score ?? 0).toFixed(4)}</td>
                            <td className="px-3 py-2">
                              {row.is_anomaly ? (
                                <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-amber-300">Anomaly</span>
                              ) : (
                                <span className="text-slate-400">Normal</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}

            {task === "classification" && (
              <>
                <div className="grid gap-4 sm:grid-cols-3">
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Total Rows</p>
                    <p className="mt-1 text-lg font-bold text-white">{String(result.total_rows ?? 0)}</p>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Positive Count</p>
                    <p className="mt-1 text-lg font-bold text-indigo-300">{String(result.positive_count ?? 0)}</p>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                    <p className="text-slate-400">Positive Rate</p>
                    <p className="mt-1 text-lg font-bold text-emerald-300">
                      {(Number(result.positive_rate ?? 0) * 100).toFixed(1)}%
                    </p>
                  </div>
                </div>
                {Array.isArray(result.top_predictions) && result.top_predictions.length > 0 && (
                  <div className="overflow-x-auto rounded-xl border border-white/10">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-white/10 bg-white/5 text-slate-400">
                        <tr>
                          <th className="px-3 py-2">Row</th>
                          <th className="px-3 py-2">Probability</th>
                          <th className="px-3 py-2">Predicted Class</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/5 text-slate-200">
                        {(result.top_predictions as Array<Record<string, unknown>>).slice(0, 10).map((row, idx) => (
                          <tr key={idx}>
                            <td className="px-3 py-2">{String(row.row_index ?? idx)}</td>
                            <td className="px-3 py-2 font-semibold text-indigo-300">
                              {(Number(row.probability ?? 0) * 100).toFixed(1)}%
                            </td>
                            <td className="px-3 py-2">{String(row.predicted_label ?? "—")}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}

            {task === "clustering" && Array.isArray(result.clusters) && (() => {
              const chartData = (result.clusters as Array<Record<string, unknown>>).map((c) => ({
                label: `Cluster ${c.cluster_id}`,
                count: Number(c.count ?? 0),
                sharePct: Number((Number(c.share ?? 0) * 100).toFixed(1)),
              }));
              return (
                <>
                  <div className="grid gap-4 sm:grid-cols-3">
                    <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                      <p className="text-slate-400">Total Rows</p>
                      <p className="mt-1 text-lg font-bold text-white">{String(result.total_rows ?? 0)}</p>
                    </div>
                    <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                      <p className="text-slate-400">Active Clusters</p>
                      <p className="mt-1 text-lg font-bold text-emerald-300">{chartData.length}</p>
                    </div>
                    <div className="rounded-xl border border-white/10 bg-white/5 p-3.5 text-xs">
                      <p className="text-slate-400">Model Source</p>
                      <p className="mt-1 text-lg font-bold text-cyan-300">{String(result.model_source || "")}</p>
                    </div>
                  </div>
                  <div className="h-64 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={chartData} margin={{ top: 8, right: 20, bottom: 8, left: 4 }}>
                        <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#94A3B8" }} />
                        <YAxis tick={{ fontSize: 11, fill: "#94A3B8" }} />
                        <Tooltip
                          contentStyle={{ backgroundColor: "#0E1528", borderColor: "rgba(255,255,255,0.15)", fontSize: "12px" }}
                        />
                        <Bar dataKey="count" fill="#34D399" maxBarSize={64} radius={[6, 6, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="overflow-x-auto rounded-xl border border-white/10">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-white/10 bg-white/5 text-slate-400">
                        <tr>
                          <th className="px-3 py-2">Cluster</th>
                          <th className="px-3 py-2">Row Count</th>
                          <th className="px-3 py-2">Share</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/5 text-slate-200">
                        {chartData.map((c) => (
                          <tr key={c.label}>
                            <td className="px-3 py-2 font-semibold text-white">{c.label}</td>
                            <td className="px-3 py-2">{c.count}</td>
                            <td className="px-3 py-2 text-emerald-300">{c.sharePct}%</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              );
            })()}

            <details className="rounded-xl border border-white/10 bg-slate-950/60 p-3">
              <summary className="cursor-pointer text-xs font-semibold text-slate-400 hover:text-white">
                Raw JSON Response
              </summary>
              <pre className="mt-3 max-h-72 overflow-auto text-xs text-slate-200">
                {JSON.stringify(result, null, 2)}
              </pre>
            </details>
          </div>
        )}
      </div>
    </AppShell>
  );
}

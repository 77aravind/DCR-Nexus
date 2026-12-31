"use client";

import { useEffect, useState } from "react";
import { BarChart3, Send, Sparkles, TrendingUp } from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import AppShell from "@/components/AppShell";
import { useTenant } from "@/context/TenantContext";
import { api } from "@/lib/api";

export default function AnalyticsPage() {
  const { activeWorkspace } = useTenant();
  const [datasets, setDatasets] = useState<Array<{ id: string; name: string }>>([]);
  const [datasetId, setDatasetId] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [kpis, setKpis] = useState<Array<{ name: string; value: number | null; aggregation: string }>>([]);
  const [trendPoints, setTrendPoints] = useState<Array<{ period: string; value: number | null }>>([]);
  const [trendTitle, setTrendTitle] = useState("Time-Series Trend");
  const [aggRows, setAggRows] = useState<Array<{ group: string; value: number }>>([]);
  const [aggTitle, setAggTitle] = useState("Group Breakdown");
  const [correlations, setCorrelations] = useState<
    Array<{ column_a: string; column_b: string; correlation: number }>
  >([]);
  const [summaryMeta, setSummaryMeta] = useState<{ rows: number; cols: number } | null>(null);

  const [question, setQuestion] = useState("");
  const [qaAnswer, setQaAnswer] = useState("");
  const [asking, setAsking] = useState(false);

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

  const runAnalysis = async () => {
    if (!activeWorkspace || !datasetId) return;
    setLoading(true);
    setError("");
    try {
      const summary = await api.biSummary(activeWorkspace.id, datasetId);
      setSummaryMeta({ rows: summary.row_count, cols: summary.column_count });

      const numCols = summary.numeric_columns.map((c) => c.column);
      const catStats = summary.categorical_columns;
      const catCols = catStats.map((c) => c.column);
      const dateCol =
        catCols.find((c) => /date|time|month|year|day|period/i.test(c)) || "";
      const valCol = numCols[0] || "";
      // Ignore date columns and numeric-with-suffix string columns (e.g. Vol., Change %)
      const groupCol =
        catStats.find((c) => {
          if (c.column === dateCol) return false;
          if (/vol|change|pct|percent|rate/i.test(c.column)) return false;
          const topVal = String(c.top_values?.[0]?.value ?? "");
          if (/^-?\d+(\.\d+)?[KMB%]?$/i.test(topVal.trim())) return false;
          return c.unique_count <= 25;
        })?.column || "";

      const kpiDefs = numCols.slice(0, 4).map((col) => ({
        name: `Avg ${col}`,
        column: col,
        aggregation: "avg" as const,
      }));
      if (kpiDefs.length === 0 && catCols[0]) {
        kpiDefs.push({ name: `Count ${catCols[0]}`, column: catCols[0], aggregation: "avg" as const });
      }

      const [kpiRes, trendRes, aggRes, corrRes] = await Promise.allSettled([
        kpiDefs.length > 0
          ? api.biKpis(activeWorkspace.id, datasetId, kpiDefs)
          : Promise.resolve({ results: [] }),
        dateCol && valCol
          ? api.biTrend(activeWorkspace.id, datasetId, {
              date_column: dateCol,
              value_column: valCol,
              aggregation: "avg",
              frequency: "D",
            })
          : Promise.resolve({ points: [] }),
        groupCol && valCol
          ? api.biAggregate(activeWorkspace.id, datasetId, {
              group_by: [groupCol],
              metrics: [{ name: valCol, column: valCol, aggregation: "avg" }],
              limit: 12,
            })
          : dateCol && valCol
          ? api.biTrend(activeWorkspace.id, datasetId, {
              date_column: dateCol,
              value_column: valCol,
              aggregation: "avg",
              frequency: "M",
            })
          : Promise.resolve({ rows: [] }),
        numCols.length >= 2
          ? api.biCorrelations(activeWorkspace.id, datasetId)
          : Promise.resolve({ top_pairs: [] }),
      ]);

      if (kpiRes.status === "fulfilled") {
        setKpis(kpiRes.value.results || []);
      }
      if (trendRes.status === "fulfilled") {
        setTrendPoints(trendRes.value.points || []);
        if (valCol) setTrendTitle(`Time-Series Trend (${valCol})`);
      }
      if (aggRes.status === "fulfilled" && valCol) {
        if (groupCol && "rows" in aggRes.value) {
          const mapped = (aggRes.value.rows || []).map((r) => ({
            group: String(r[groupCol] ?? ""),
            value: Number(Number(r[valCol] ?? r[`avg_${valCol}`] ?? 0).toFixed(2)),
          }));
          setAggRows(mapped);
          setAggTitle(`Avg ${valCol} by ${groupCol}`);
        } else if ("points" in aggRes.value) {
          const mapped = (aggRes.value.points || []).map((p) => ({
            group: p.period.slice(0, 7),
            value: Number(Number(p.value ?? 0).toFixed(2)),
          }));
          setAggRows(mapped);
          setAggTitle(`Avg ${valCol} by Month`);
        }
      }
      if (corrRes.status === "fulfilled") {
        setCorrelations(corrRes.value.top_pairs || []);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "BI analysis failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleAsk = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorkspace || !datasetId || !question.trim()) return;
    setAsking(true);
    try {
      const res = await api.biAsk(activeWorkspace.id, datasetId, question.trim());
      setQaAnswer(res.answer || res.summary || JSON.stringify(res));
    } catch (err) {
      setQaAnswer(err instanceof Error ? err.message : "Question failed.");
    } finally {
      setAsking(false);
    }
  };

  return (
    <AppShell>
      <div className="mx-auto max-w-7xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-white">BI Analytics Studio</h1>
            <p className="text-xs text-slate-400">
              Deterministic KPIs, time-series trends, group breakdowns, and correlations.
              {summaryMeta && ` · ${summaryMeta.rows} rows × ${summaryMeta.cols} cols`}
            </p>
          </div>

          <div className="flex items-center gap-3">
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
            <button
              onClick={runAnalysis}
              disabled={loading || !datasetId}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white shadow-lg shadow-indigo-600/25 hover:bg-indigo-500 disabled:opacity-50"
            >
              <BarChart3 className="h-4 w-4" />
              {loading ? "Analyzing..." : "Run BI Analysis"}
            </button>
          </div>
        </div>

        {error && (
          <div className="rounded-xl border border-red-400/30 bg-red-500/15 px-4 py-3 text-xs text-red-200">
            {error}
          </div>
        )}

        {/* KPI Cards */}
        {kpis.length > 0 && (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {kpis.map((k) => (
              <div
                key={k.name}
                className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-[0_0_25px_rgba(99,102,241,0.08)]"
              >
                <p className="text-xs text-slate-400">{k.name}</p>
                <p className="mt-2 text-2xl font-bold text-white">
                  {k.value != null ? Number(k.value).toLocaleString(undefined, { maximumFractionDigits: 2 }) : "—"}
                </p>
              </div>
            ))}
          </div>
        )}

        {/* Charts Row */}
        <div className="grid gap-6 lg:grid-cols-2">
          <div className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <div className="flex items-center gap-2">
              <TrendingUp className="h-4 w-4 text-indigo-400" />
              <h2 className="text-sm font-bold text-white">{trendTitle}</h2>
            </div>
            <div className="mt-4 h-56 w-full">
              {trendPoints.length === 0 ? (
                <p className="pt-20 text-center text-xs text-slate-500">
                  Select a dataset and click Run BI Analysis to view trends.
                </p>
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={trendPoints} margin={{ top: 8, right: 20, bottom: 8, left: 4 }}>
                    <XAxis dataKey="period" minTickGap={24} tick={{ fontSize: 10, fill: "#94A3B8" }} />
                    <YAxis domain={["auto", "auto"]} tick={{ fontSize: 10, fill: "#94A3B8" }} />
                    <Tooltip
                      contentStyle={{ backgroundColor: "#0E1528", borderColor: "rgba(255,255,255,0.15)", fontSize: "12px" }}
                    />
                    <Area type="monotone" dataKey="value" stroke="#818CF8" fill="#6366F1" fillOpacity={0.25} />
                  </AreaChart>
                </ResponsiveContainer>
              )}
            </div>
          </div>

          <div className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <div className="flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-cyan-400" />
              <h2 className="text-sm font-bold text-white">{aggTitle}</h2>
            </div>
            <div className="mt-4 h-56 w-full">
              {aggRows.length === 0 ? (
                <p className="pt-20 text-center text-xs text-slate-500">
                  Group-by aggregations will appear here.
                </p>
              ) : (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={aggRows} margin={{ top: 8, right: 20, bottom: 16, left: 4 }}>
                    <XAxis
                      dataKey="group"
                      interval={0}
                      tick={{ fontSize: 10, fill: "#94A3B8" }}
                    />
                    <YAxis tick={{ fontSize: 10, fill: "#94A3B8" }} />
                    <Tooltip
                      contentStyle={{ backgroundColor: "#0E1528", borderColor: "rgba(255,255,255,0.15)", fontSize: "12px" }}
                    />
                    <Bar dataKey="value" fill="#22D3EE" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              )}
            </div>
          </div>
        </div>

        {/* Correlations & Dataset QA */}
        <div className="grid gap-6 lg:grid-cols-2">
          <div className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <h2 className="text-sm font-bold text-white">Top Correlations</h2>
            {correlations.length === 0 ? (
              <p className="mt-3 text-xs text-slate-400">No correlation pairs computed yet.</p>
            ) : (
              <div className="mt-3 divide-y divide-white/10 text-xs">
                {correlations.slice(0, 6).map((c, idx) => (
                  <div key={idx} className="flex items-center justify-between py-2">
                    <span className="text-slate-200">
                      {c.column_a} ↔ {c.column_b}
                    </span>
                    <span className="font-bold text-indigo-300">{c.correlation.toFixed(3)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <h2 className="flex items-center gap-2 text-sm font-bold text-white">
              <Sparkles className="h-4 w-4 text-indigo-400" />
              Deterministic Dataset Q&amp;A
            </h2>
            <form onSubmit={handleAsk} className="mt-3 flex gap-2">
              <input
                type="text"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="e.g. What is the average Price?"
                className="flex-1 rounded-xl border border-white/15 bg-white/5 px-3 py-2 text-xs text-white outline-none focus:border-indigo-400"
              />
              <button
                type="submit"
                disabled={asking || !datasetId}
                className="inline-flex items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                Ask
              </button>
            </form>
            {qaAnswer && (
              <p className="mt-3 rounded-xl border border-white/10 bg-white/5 p-3 text-xs leading-relaxed text-slate-200">
                {qaAnswer}
              </p>
            )}
          </div>
        </div>
      </div>
    </AppShell>
  );
}

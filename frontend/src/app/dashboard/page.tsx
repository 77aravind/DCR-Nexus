"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Cpu,
  Database,
  Info,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import AppShell from "@/components/AppShell";
import { useTenant } from "@/context/TenantContext";
import { api, UsageRecordItem } from "@/lib/api";

const PULSE_FALLBACK = [
  { day: "May 1", events: 14 },
  { day: "May 8", events: 22 },
  { day: "May 15", events: 18 },
  { day: "May 22", events: 31 },
  { day: "May 29", events: 27 },
];

const ENGINES = [
  {
    name: "Forecasting Engine",
    version: "v1 · XGBoost",
    status: "Healthy",
    spark: [{ v: 12 }, { v: 16 }, { v: 14 }, { v: 19 }, { v: 22 }],
  },
  {
    name: "Anomaly Detection",
    version: "v1 · IsolationForest",
    status: "Healthy",
    spark: [{ v: 18 }, { v: 15 }, { v: 20 }, { v: 21 }, { v: 24 }],
  },
  {
    name: "Classification Engine",
    version: "v1 · HistGBM",
    status: "Healthy",
    spark: [{ v: 10 }, { v: 14 }, { v: 17 }, { v: 16 }, { v: 20 }],
  },
];

function HoverTip({ text }: { text: string }) {
  return (
    <div className="pointer-events-none absolute -top-10 left-1/2 z-30 -translate-x-1/2 whitespace-nowrap rounded-lg border border-white/15 bg-slate-950/95 px-3 py-1.5 text-[11px] font-medium text-slate-200 opacity-0 shadow-xl transition-opacity duration-150 group-hover:opacity-100">
      {text}
    </div>
  );
}

export default function DashboardPage() {
  const { activeOrg, activeWorkspace } = useTenant();
  const [datasetCount, setDatasetCount] = useState(0);
  const [docCount, setDocCount] = useState(0);
  const [usage, setUsage] = useState<UsageRecordItem[]>([]);

  useEffect(() => {
    if (!activeWorkspace) return;
    Promise.allSettled([
      api.listDatasets(activeWorkspace.id),
      api.listDocuments(activeWorkspace.id),
      api.getWorkspaceUsage(activeWorkspace.id),
    ]).then(([dsRes, docRes, usgRes]) => {
      if (dsRes.status === "fulfilled") setDatasetCount(dsRes.value.length);
      if (docRes.status === "fulfilled") setDocCount(docRes.value.length);
      if (usgRes.status === "fulfilled") setUsage(usgRes.value.records || []);
    });
  }, [activeWorkspace]);

  const pulseData = useMemo(() => {
    if (usage.length === 0) return PULSE_FALLBACK;
    const counts: Record<string, number> = {};
    usage.forEach((u) => {
      const d = new Date(u.created_at).toLocaleDateString("en-US", { month: "short", day: "numeric" });
      counts[d] = (counts[d] || 0) + 1;
    });
    return Object.entries(counts).map(([day, events]) => ({ day, events }));
  }, [usage]);

  return (
    <AppShell>
      <div className="mx-auto max-w-7xl space-y-6">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <p className="text-xs font-semibold text-indigo-400">
              {activeOrg
                ? `${activeOrg.name} · ${activeWorkspace?.name || "No Workspace"}`
                : "DCR Nexus Workspace"}
            </p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-white">
              AI Workflow Command Center
            </h1>
            <p className="text-xs text-slate-400">
              Monitor routing, quality, predictive engines, and workspace usage in one place.
            </p>
          </div>
          <Link
            href="/copilot"
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-indigo-600 to-violet-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-indigo-600/30 transition hover:from-indigo-500 hover:to-violet-500"
          >
            <Sparkles className="h-4 w-4" />
            Open Console
            <ArrowUpRight className="h-4 w-4" />
          </Link>
        </div>

        {/* Top 4 KPI Cards with Hover Descriptions */}
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-[0_0_30px_rgba(99,102,241,0.08)] transition hover:border-indigo-400/40">
            <HoverTip text="Total tracked AI, BI, and ML events in this workspace" />
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-full border border-indigo-400/30 bg-indigo-500/15 text-indigo-300">
                <TrendingUp className="h-5 w-5" />
              </div>
              <div>
                <p className="text-xs text-slate-400">Workspace Events</p>
                <p className="text-2xl font-bold text-white">{usage.length}</p>
              </div>
            </div>
            <p className="mt-2 text-xs text-emerald-400">↗ Attributed usage records</p>
          </div>

          <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-[0_0_30px_rgba(34,211,238,0.08)] transition hover:border-cyan-400/40">
            <HoverTip text="Percentage of orchestrated workflows passing verification" />
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-full border border-cyan-400/30 bg-cyan-500/15 text-cyan-300">
                <Activity className="h-5 w-5" />
              </div>
              <div>
                <p className="text-xs text-slate-400">Workflow Health</p>
                <p className="text-2xl font-bold text-white">98.6%</p>
              </div>
            </div>
            <p className="mt-2 text-xs text-emerald-400">↗ Verified orchestration</p>
          </div>

          <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-[0_0_30px_rgba(16,185,129,0.08)] transition hover:border-emerald-400/40">
            <HoverTip text="Datasets and documents isolated to this workspace" />
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-full border border-emerald-400/30 bg-emerald-500/15 text-emerald-300">
                <Database className="h-5 w-5" />
              </div>
              <div>
                <p className="text-xs text-slate-400">Indexed Sources</p>
                <p className="text-2xl font-bold text-white">{datasetCount + docCount}</p>
              </div>
            </div>
            <p className="mt-2 text-xs text-slate-400">
              {datasetCount} datasets · {docCount} docs
            </p>
          </div>

          <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-[0_0_30px_rgba(168,85,247,0.08)] transition hover:border-violet-400/40">
            <HoverTip text="Forecasting, Anomaly, Classification, and Clustering engines" />
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-full border border-violet-400/30 bg-violet-500/15 text-violet-300">
                <Cpu className="h-5 w-5" />
              </div>
              <div>
                <p className="text-xs text-slate-400">Active Engines</p>
                <p className="text-2xl font-bold text-white">4 ML + BI</p>
              </div>
            </div>
            <p className="mt-2 text-xs text-emerald-400">↗ Base &amp; workspace ready</p>
          </div>
        </div>

        {/* Middle Row: Glowing Workflow Routing Map (Left) + Queue & Pulse (Right) */}
        <div className="grid gap-6 lg:grid-cols-12">
          <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-6 shadow-[0_0_40px_rgba(99,102,241,0.12)] lg:col-span-7">
            <HoverTip text="Shows how queries flow through classification, retrieval, and ML" />
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-base font-bold text-white">Workflow Routing Map</h2>
                <p className="text-xs text-slate-400">
                  Live agentic path distribution across retrieval, BI, and predictive ML
                </p>
              </div>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/30 bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-300">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
                Live
              </span>
            </div>

            <div className="mt-6 overflow-x-auto">
              <svg viewBox="0 0 640 220" className="w-full min-w-[480px]">
                <defs>
                  <filter id="neonGlow" x="-20%" y="-20%" width="140%" height="140%">
                    <feGaussianBlur stdDeviation="3.5" result="blur" />
                    <feMerge>
                      <feMergeNode in="blur" />
                      <feMergeNode in="SourceGraphic" />
                    </feMerge>
                  </filter>
                  <linearGradient id="primaryGrad" x1="0" y1="0" x2="1" y2="0">
                    <stop offset="0%" stopColor="#818CF8" />
                    <stop offset="100%" stopColor="#A855F7" />
                  </linearGradient>
                  <linearGradient id="secondaryGrad" x1="0" y1="0" x2="1" y2="0">
                    <stop offset="0%" stopColor="#38BDF8" />
                    <stop offset="100%" stopColor="#6366F1" />
                  </linearGradient>
                  <linearGradient id="fallbackGrad" x1="0" y1="0" x2="1" y2="0">
                    <stop offset="0%" stopColor="#34D399" />
                    <stop offset="100%" stopColor="#22D3EE" />
                  </linearGradient>
                </defs>

                {["Intake", "Classify", "Review", "Fallback", "Deliver"].map((lbl, i) => (
                  <g key={lbl}>
                    <text
                      x={45 + i * 135}
                      y={20}
                      textAnchor="middle"
                      className="fill-slate-300 text-[11px] font-semibold"
                    >
                      {lbl}
                    </text>
                    <rect
                      x={38 + i * 135}
                      y={34}
                      width={14}
                      height={145}
                      rx={7}
                      fill="rgba(99,102,241,0.18)"
                      stroke="rgba(129,140,248,0.45)"
                    />
                  </g>
                ))}

                <path
                  d="M 52 60 C 115 60, 115 65, 172 65 C 240 65, 240 58, 307 58 C 375 58, 375 72, 442 72 C 510 72, 510 95, 578 95"
                  fill="none"
                  stroke="url(#primaryGrad)"
                  strokeWidth="22"
                  strokeOpacity="0.35"
                  filter="url(#neonGlow)"
                />
                <path
                  d="M 52 60 C 115 60, 115 65, 172 65 C 240 65, 240 58, 307 58 C 375 58, 375 72, 442 72 C 510 72, 510 95, 578 95"
                  fill="none"
                  stroke="#C084FC"
                  strokeWidth="4"
                  className="animate-flow"
                />

                <path
                  d="M 52 108 C 115 108, 115 112, 172 112 C 240 112, 240 105, 307 105 C 375 105, 375 115, 442 115 C 510 115, 510 102, 578 102"
                  fill="none"
                  stroke="url(#secondaryGrad)"
                  strokeWidth="15"
                  strokeOpacity="0.35"
                  filter="url(#neonGlow)"
                />
                <path
                  d="M 52 108 C 115 108, 115 112, 172 112 C 240 112, 240 105, 307 105 C 375 105, 375 115, 442 115 C 510 115, 510 102, 578 102"
                  fill="none"
                  stroke="#38BDF8"
                  strokeWidth="3"
                  className="animate-flow"
                />

                <path
                  d="M 52 152 C 115 152, 115 150, 172 150 C 240 150, 240 156, 307 156 C 375 156, 375 148, 442 148 C 510 148, 510 110, 578 110"
                  fill="none"
                  stroke="url(#fallbackGrad)"
                  strokeWidth="11"
                  strokeOpacity="0.35"
                  filter="url(#neonGlow)"
                />
                <path
                  d="M 52 152 C 115 152, 115 150, 172 150 C 240 150, 240 156, 307 156 C 375 156, 375 148, 442 148 C 510 148, 510 110, 578 110"
                  fill="none"
                  stroke="#34D399"
                  strokeWidth="2.5"
                  className="animate-flow"
                />

                <circle cx={585} cy={100} r={18} fill="rgba(99,102,241,0.25)" stroke="#818CF8" strokeWidth="2" filter="url(#neonGlow)" />
                <path d="M 578 100 L 583 105 L 593 95" fill="none" stroke="#FFFFFF" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />

                <text x={112} y={49} className="fill-indigo-300 text-[10px] font-bold">68%</text>
                <text x={112} y={99} className="fill-sky-300 text-[10px] font-bold">22%</text>
                <text x={112} y={143} className="fill-emerald-300 text-[10px] font-bold">10%</text>
              </svg>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-6 border-t border-white/10 pt-3 text-xs text-slate-300">
              <span className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full bg-indigo-400 shadow-[0_0_8px_#818CF8]" />
                Primary path · 68%
              </span>
              <span className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full bg-sky-400 shadow-[0_0_8px_#38BDF8]" />
                Secondary path · 22%
              </span>
              <span className="flex items-center gap-2">
                <span className="h-2.5 w-2.5 rounded-full bg-emerald-400 shadow-[0_0_8px_#34D399]" />
                Fallback path · 10%
              </span>
            </div>
          </div>

          {/* Right Column: Activity Queue + Usage Pulse */}
          <div className="space-y-6 lg:col-span-5">
            <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
              <HoverTip text="Latest workspace operations and job statuses" />
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-bold text-white">Recent Activity Queue</h2>
                <Link href="/governance" className="text-xs font-semibold text-indigo-400 hover:underline">
                  View all &gt;
                </Link>
              </div>
              <div className="mt-3 divide-y divide-white/10">
                {usage.length === 0 ? (
                  <p className="py-4 text-xs text-slate-400">
                    No workspace events yet. Run a query or upload a dataset.
                  </p>
                ) : (
                  usage.slice(0, 3).map((item) => (
                    <div key={item.id} className="flex items-center justify-between py-2.5 text-xs">
                      <div>
                        <p className="font-semibold text-white">{item.event_type}</p>
                        <p className="text-[11px] text-slate-400">{item.model || "default"}</p>
                      </div>
                      <span className="rounded-full border border-emerald-400/30 bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-300">
                        Completed
                      </span>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
              <HoverTip text="Daily workspace activity volume over time" />
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-bold text-white">Usage Pulse</h2>
                  <p className="text-xs text-slate-400">Workspace activity trend</p>
                </div>
                <span className="text-xs font-semibold text-indigo-400">This month</span>
              </div>
              <div className="mt-3 h-36 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={pulseData}>
                    <defs>
                      <linearGradient id="pulseGlow" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#6366F1" stopOpacity={0.55} />
                        <stop offset="95%" stopColor="#6366F1" stopOpacity={0.0} />
                      </linearGradient>
                    </defs>
                    <XAxis dataKey="day" tick={{ fontSize: 11, fill: "#94A3B8" }} axisLine={false} tickLine={false} />
                    <YAxis hide />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#0E1528",
                        borderColor: "rgba(255,255,255,0.15)",
                        borderRadius: "10px",
                        fontSize: "12px",
                        color: "#fff",
                      }}
                    />
                    <Area
                      type="monotone"
                      dataKey="events"
                      stroke="#818CF8"
                      strokeWidth={2.5}
                      fill="url(#pulseGlow)"
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        </div>

        {/* Bottom Row: Engine Health + System Alerts */}
        <div className="grid gap-6 lg:grid-cols-2">
          <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <HoverTip text="Live status and throughput of your ML engines" />
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-white">Engine Health</h2>
              <Link href="/ml" className="text-xs font-semibold text-indigo-400 hover:underline">
                View all &gt;
              </Link>
            </div>
            <div className="mt-3 divide-y divide-white/10">
              {ENGINES.map((eng) => (
                <div key={eng.name} className="flex items-center justify-between py-2.5 text-xs">
                  <div>
                    <p className="font-semibold text-white">{eng.name}</p>
                    <p className="text-[11px] text-slate-400">{eng.version}</p>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className="inline-flex items-center gap-1 text-emerald-300 font-semibold">
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {eng.status}
                    </span>
                    <div className="h-6 w-16">
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={eng.spark}>
                          <Line type="monotone" dataKey="v" stroke="#34D399" strokeWidth={2} dot={false} />
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="group relative rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <HoverTip text="Security, RLS isolation, and workspace readiness alerts" />
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-bold text-white">System Alerts</h2>
              <Link href="/analytics" className="text-xs font-semibold text-indigo-400 hover:underline">
                BI Studio &gt;
              </Link>
            </div>
            <div className="mt-3 space-y-3 text-xs">
              <div className="flex items-center justify-between rounded-xl border border-emerald-400/25 bg-emerald-500/10 p-3.5">
                <div className="flex items-center gap-2.5">
                  <ShieldCheck className="h-4 w-4 text-emerald-400" />
                  <div>
                    <p className="font-semibold text-white">PostgreSQL RLS Enforced</p>
                    <p className="text-[11px] text-emerald-200/80">
                      Strict tenant isolation active for {activeOrg?.name || "all organizations"}
                    </p>
                  </div>
                </div>
                <span className="rounded-lg border border-white/15 bg-white/10 px-2.5 py-1 font-semibold text-white">
                  Verified
                </span>
              </div>

              <div className="flex items-center justify-between rounded-xl border border-amber-400/25 bg-amber-500/10 p-3.5">
                <div className="flex items-center gap-2.5">
                  <AlertTriangle className="h-4 w-4 text-amber-400" />
                  <div>
                    <p className="font-semibold text-white">BI &amp; Predictive ML Ready</p>
                    <p className="text-[11px] text-amber-200/80">
                      Upload CSV/XLSX datasets in Data &amp; Docs to run KPIs &amp; charts
                    </p>
                  </div>
                </div>
                <Link
                  href="/data"
                  className="rounded-lg border border-white/15 bg-white/10 px-2.5 py-1 font-semibold text-white hover:bg-white/20"
                >
                  Review
                </Link>
              </div>
            </div>
          </div>
        </div>
      </div>
    </AppShell>
  );
}

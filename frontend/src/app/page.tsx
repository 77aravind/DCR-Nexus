"use client";

import Link from "next/link";
import {
  Activity,
  ArrowRight,
  BarChart3,
  BrainCircuit,
  CheckCircle2,
  Cpu,
  Database,
  Layers,
  Lock,
  Sparkles,
  Zap,
} from "lucide-react";
import VideoBackdrop from "@/components/VideoBackdrop";

const PIPELINE_STEPS = [
  { label: "Understand Intent", detail: "Agentic AI Router", ms: "4ms" },
  { label: "Retrieve & Compress", detail: "63.4% context saved", ms: "18ms" },
  { label: "BI + Predictive ML", detail: "Forecast · Anomaly · Cluster", ms: "42ms" },
  { label: "Verify & Synthesize", detail: "Cited & tenant-scoped", ms: "6ms" },
];

const CAPABILITIES = [
  {
    icon: BrainCircuit,
    title: "Agentic AI Orchestration",
    desc: "Routes single-intent and multi-step business queries across document intelligence, BI, and predictive models with automatic verification.",
    badge: "Multi-Step AI",
  },
  {
    icon: Zap,
    title: "Dynamic Context Compression",
    desc: "Precision reranking paired with extractive and budget-aware compression to cut prompt bloat without losing evidence.",
    badge: "Up to 65% Saved",
  },
  {
    icon: BarChart3,
    title: "AI-Powered BI & Predictive ML",
    desc: "Deterministic KPIs and trend analysis alongside Forecasting, Anomaly Detection, Classification, and Customer Segmentation.",
    badge: "4 ML Engines",
  },
  {
    icon: Lock,
    title: "Strict Multi-Tenant Isolation",
    desc: "Organization and workspace access controls with row-level data isolation, audit trails, and usage attribution.",
    badge: "Enterprise Security",
  },
];

export default function HomePage() {
  return (
    <div className="relative min-h-screen text-white selection:bg-indigo-500 selection:text-white">
      <VideoBackdrop src="/videos/frontendvideo.mp4" />

      {/* Top Navigation */}
      <header className="sticky top-0 z-40 border-b border-white/15 bg-slate-950/60 backdrop-blur-xl">
        <div className="mx-auto flex max-w-7xl items-center justify-between gap-4 px-6 py-4">
          <Link href="/" className="flex shrink-0 items-center gap-2.5 whitespace-nowrap">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-md shadow-indigo-600/30">
              <Sparkles className="h-5 w-5" />
            </div>
            <span className="text-lg font-bold tracking-tight text-white whitespace-nowrap">
              DCR <span className="text-indigo-400">Nexus</span>
            </span>
          </Link>

          <nav className="hidden items-center gap-8 text-sm font-medium text-slate-200 md:flex">
            <a href="#capabilities" className="whitespace-nowrap shrink-0 transition hover:text-white">Capabilities</a>
            <a href="#orchestration" className="whitespace-nowrap shrink-0 transition hover:text-white">Orchestration</a>
            <a href="#security" className="whitespace-nowrap shrink-0 transition hover:text-white">Tenant Isolation</a>
          </nav>

          <div className="flex shrink-0 items-center gap-3">
            <Link
              href="/login"
              className="whitespace-nowrap shrink-0 rounded-xl px-4 py-2 text-sm font-semibold text-slate-200 transition hover:bg-white/10 hover:text-white"
            >
              Sign In
            </Link>
            <Link
              href="/register"
              className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl bg-white px-4 py-2 text-sm font-semibold text-slate-950 shadow-sm transition hover:bg-slate-100"
            >
              Launch Workspace
              <ArrowRight className="h-4 w-4 shrink-0" />
            </Link>
          </div>
        </div>
      </header>

      {/* Hero Section */}
      <main className="mx-auto max-w-7xl px-6 pt-16 pb-24">
        <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <div className="mb-6 inline-flex items-center gap-2 rounded-full border border-white/20 bg-white/10 px-3.5 py-1.5 text-xs font-semibold text-white backdrop-blur-md">
              <span className="h-2 w-2 animate-pulse rounded-full bg-emerald-400" />
              Enterprise AI &amp; Predictive BI Platform
            </div>

            <h1 className="max-w-2xl text-3xl font-extrabold leading-[1.08] tracking-[-0.03em] text-white sm:text-4xl lg:text-[2.75rem]">
              Enterprise AI Intelligence,
              <br className="hidden sm:inline" /> Compressed &amp; Verified.
            </h1>

            <p className="mt-6 max-w-xl text-lg leading-relaxed text-slate-200">
              Unify Dynamic Context Compression, AI-powered Business Intelligence, and
              Predictive ML inside one strictly isolated, multi-tenant SaaS command center.
            </p>

            <div className="mt-8 flex flex-wrap items-center gap-4">
              <Link
                href="/register"
                className="inline-flex items-center gap-2 rounded-2xl bg-indigo-600 px-6 py-3.5 text-sm font-semibold text-white shadow-lg shadow-indigo-600/30 transition hover:bg-indigo-500"
              >
                Create Organization
                <ArrowRight className="h-4 w-4" />
              </Link>
              <Link
                href="/login"
                className="inline-flex items-center gap-2 rounded-2xl border border-white/25 bg-white/10 px-6 py-3.5 text-sm font-semibold text-white backdrop-blur-md transition hover:bg-white/20"
              >
                Open Command Center
              </Link>
            </div>

            <div className="mt-8 flex flex-wrap items-center gap-6 text-xs font-medium text-slate-200">
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                Strict Tenant Isolation
              </span>
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                Precision Reranking
              </span>
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                Adaptive Workspace ML
              </span>
            </div>
          </div>

          {/* Minimalist DCR Nexus Emblem in Right Hero Space */}
          <div className="flex flex-col items-center justify-center lg:col-span-5">
            <div className="relative flex h-96 w-96 items-center justify-center">
              <div className="absolute inset-0 rounded-full border border-white/20 bg-white/5 backdrop-blur-md" />
              <div className="absolute inset-6 rounded-full border border-dashed border-indigo-300/40" />
              <div className="relative flex h-52 w-52 flex-col items-center justify-center rounded-full border border-white/30 bg-white/15 text-center shadow-2xl backdrop-blur-xl">
                <Sparkles className="h-12 w-12 text-indigo-300" />
                <span className="mt-3 text-xl font-extrabold tracking-wider text-white uppercase">
                  DCR NEXUS
                </span>
                <span className="mt-1 text-sm font-semibold text-emerald-300">
                  63.4% Saved
                </span>
              </div>
              <div className="absolute -bottom-3 left-1/2 -translate-x-1/2 whitespace-nowrap rounded-full border border-white/25 bg-slate-950/75 px-5 py-2 text-center text-sm font-semibold text-white backdrop-blur-md">
                4 ML Engines · Deterministic BI · RLS
              </div>
            </div>
          </div>
        </div>

        {/* Horizontal Agentic AI Orchestration Strip (Moved Downward) */}
        <section id="orchestration" className="mt-20">
          <div className="rounded-3xl border border-white/20 bg-white/10 p-6 text-white shadow-2xl backdrop-blur-xl">
            <div className="flex flex-col items-center justify-center gap-3 border-b border-white/15 pb-5 text-center">
              <div className="flex items-center gap-2.5">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-md shadow-indigo-600/30">
                  <Cpu className="h-5 w-5" />
                </div>
                <h2 className="text-2xl font-extrabold tracking-tight text-white">
                  Agentic AI Orchestration
                </h2>
              </div>
              <p className="text-sm text-slate-200">End-to-End Multi-Step Execution Pipeline</p>
              <div className="flex items-center gap-3">
                <span className="rounded-full border border-white/20 bg-white/10 px-3 py-1 text-xs font-semibold text-slate-200">
                  Context Saved: 63.4%
                </span>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-white/20 bg-white/15 px-2.5 py-1 text-xs font-semibold text-white">
                  <Activity className="h-3.5 w-3.5 text-emerald-300" />
                  Verified
                </span>
              </div>
            </div>

            <div className="mt-5 grid gap-4 md:grid-cols-2 lg:grid-cols-4">
              {PIPELINE_STEPS.map((step, idx) => (
                <div
                  key={step.label}
                  className="flex flex-col justify-between rounded-2xl border border-white/15 bg-white/10 p-4 backdrop-blur-md"
                >
                  <div className="flex items-center justify-between">
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-indigo-600 text-xs font-bold text-white">
                      {idx + 1}
                    </span>
                    <span className="rounded-lg border border-white/20 bg-white/15 px-2 py-0.5 text-[11px] font-semibold text-white">
                      {step.ms}
                    </span>
                  </div>
                  <div className="mt-4">
                    <p className="text-base font-bold text-white">{step.label}</p>
                    <p className="mt-1 text-sm text-slate-200">{step.detail}</p>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 4 Capability Pillars (Clean White Cards) */}
        <section id="capabilities" className="mt-20">
          <div className="mb-10 text-center">
            <p className="text-xs font-bold tracking-widest text-indigo-300 uppercase">Platform Capabilities</p>
            <h2 className="mt-2 text-3xl font-bold tracking-tight text-white">
              Built for Real Enterprise Workloads
            </h2>
          </div>

          <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-4">
            {CAPABILITIES.map((cap) => {
              const Icon = cap.icon;
              return (
                <div
                  key={cap.title}
                  className="rounded-3xl border border-white/20 bg-white/95 p-6 text-slate-900 shadow-lg backdrop-blur-md transition hover:-translate-y-1"
                >
                  <div className="inline-flex rounded-2xl bg-slate-900 p-3 text-white">
                    <Icon className="h-5 w-5" />
                  </div>
                  <div className="mt-4 inline-block rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-700">
                    {cap.badge}
                  </div>
                  <h3 className="mt-3 text-base font-bold text-slate-950">{cap.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-slate-600">{cap.desc}</p>
                </div>
              );
            })}
          </div>
        </section>

        {/* Security / Tenant Isolation Banner */}
        <section
          id="security"
          className="mt-20 flex flex-col items-start justify-between gap-6 rounded-3xl border border-white/20 bg-white/95 p-8 text-slate-900 shadow-lg backdrop-blur-md md:flex-row md:items-center"
        >
          <div className="flex items-start gap-4">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-slate-900 text-white">
              <Database className="h-6 w-6" />
            </div>
            <div>
              <h3 className="text-lg font-bold text-slate-950">
                Multi-Tenant by Design, Not an Afterthought
              </h3>
              <p className="mt-1 max-w-2xl text-sm text-slate-600">
                Every document, dataset, predictive model, and AI execution is scoped to an authenticated
                organization and workspace with fail-closed row-level isolation.
              </p>
            </div>
          </div>
          <Link
            href="/register"
            className="inline-flex shrink-0 items-center gap-2 rounded-2xl bg-slate-950 px-5 py-3 text-sm font-semibold text-white transition hover:bg-indigo-600"
          >
            Get Started
            <Layers className="h-4 w-4" />
          </Link>
        </section>
      </main>
    </div>
  );
}

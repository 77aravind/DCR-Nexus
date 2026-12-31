"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BarChart3,
  Bot,
  Building2,
  Cpu,
  Database,
  LayoutDashboard,
  LogOut,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  ShieldCheck,
  Sparkles,
  Sun,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { useTenant } from "@/context/TenantContext";
import { api } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/dashboard", label: "Overview", icon: LayoutDashboard },
  { href: "/copilot", label: "AI Copilot", icon: Bot },
  { href: "/analytics", label: "BI Analytics", icon: BarChart3 },
  { href: "/ml", label: "Predictive ML", icon: Cpu },
  { href: "/data", label: "Data & Docs", icon: Database },
  { href: "/governance", label: "Governance", icon: ShieldCheck },
];

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { user, logout, isLoading } = useAuth();
  const {
    organizations,
    activeOrg,
    workspaces,
    activeWorkspace,
    setActiveOrg,
    setActiveWorkspace,
    refreshTenants,
  } = useTenant();

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [theme, setTheme] = useState<"dark" | "light">(() => {
    if (typeof window !== "undefined") {
      return (localStorage.getItem("dcr_nexus_theme") as "dark" | "light") || "dark";
    }
    return "dark";
  });
  const [showOrgModal, setShowOrgModal] = useState(false);

  const toggleTheme = () => {
    setTheme((prev) => {
      const next = prev === "dark" ? "light" : "dark";
      if (typeof window !== "undefined") localStorage.setItem("dcr_nexus_theme", next);
      return next;
    });
  };
  const [orgName, setOrgName] = useState("");
  const [wsName, setWsName] = useState("Production");
  const [creating, setCreating] = useState(false);

  const handleLogout = async () => {
    await logout();
    router.push("/login");
  };

  const handleCreateTenant = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!orgName.trim()) return;
    setCreating(true);
    try {
      const slug = orgName.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-");
      const org = await api.createOrganization({ name: orgName.trim(), slug });
      const wsSlug = wsName.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-") || "prod";
      await api.createWorkspace(org.id, { name: wsName.trim() || "Production", slug: wsSlug });
      await refreshTenants();
      setShowOrgModal(false);
      setOrgName("");
    } finally {
      setCreating(false);
    }
  };

  if (!isLoading && !user) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center bg-[#0A0F1E] p-6 text-white">
        <p className="text-sm font-medium text-slate-300">Please sign in to access the Command Center.</p>
        <Link
          href="/login"
          className="mt-4 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-semibold text-white shadow-lg shadow-indigo-600/30 hover:bg-indigo-500"
        >
          Go to Sign In
        </Link>
      </div>
    );
  }

  return (
    <div
      data-theme={theme}
      className={`flex min-h-screen transition-colors duration-200 ${
        theme === "dark" ? "bg-[#0A0F1E] text-slate-100" : "bg-[#F8FAFC] text-slate-900"
      }`}
    >
      {/* Collapsible Left Sidebar */}
      <aside
        className={`hidden shrink-0 flex-col border-r border-white/10 bg-[#0E1528] transition-all duration-200 lg:flex ${
          sidebarCollapsed ? "w-20" : "w-64"
        }`}
      >
        <div className="flex h-16 items-center gap-3 border-b border-white/10 px-5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-500 to-cyan-400 text-white shadow-md shadow-indigo-500/30">
            <Sparkles className="h-5 w-5" />
          </div>
          {!sidebarCollapsed && (
            <span className="text-base font-bold tracking-tight text-white">
              DCR <span className="text-indigo-400">Nexus</span>
            </span>
          )}
        </div>

        <nav className="flex-1 space-y-1.5 p-3">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = pathname === item.href;
            return (
              <Link
                key={item.href}
                href={item.href}
                title={sidebarCollapsed ? item.label : undefined}
                className={`flex items-center gap-3.5 rounded-xl px-3.5 py-3 text-sm font-medium transition ${
                  active
                    ? "bg-indigo-600/20 text-white border border-indigo-400/30 shadow-[0_0_20px_rgba(99,102,241,0.2)]"
                    : "text-slate-400 hover:bg-white/5 hover:text-white"
                }`}
              >
                <Icon className={`h-5 w-5 shrink-0 ${active ? "text-indigo-400" : ""}`} />
                {!sidebarCollapsed && <span>{item.label}</span>}
              </Link>
            );
          })}
        </nav>

        {!sidebarCollapsed && (
          <div className="border-t border-white/10 p-4">
            <div className="rounded-xl border border-emerald-400/25 bg-emerald-500/10 px-3.5 py-3">
              <div className="flex items-center gap-2 text-xs font-semibold text-emerald-300">
                <span className="h-2 w-2 animate-pulse rounded-full bg-emerald-400" />
                Platform Status: Operational
              </div>
              <p className="mt-1 text-[11px] text-emerald-200/70">PostgreSQL RLS Enforced</p>
            </div>
          </div>
        )}
      </aside>

      {/* Main Column */}
      <div className="flex flex-1 flex-col overflow-x-hidden">
        {/* Top Bar */}
        <header className="flex h-16 items-center justify-between border-b border-white/10 bg-[#0E1528]/90 px-6 backdrop-blur-xl">
          <div className="flex items-center gap-3">
            <button
              onClick={() => setSidebarCollapsed((c) => !c)}
              title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              className="hidden rounded-lg border border-white/10 bg-white/5 p-2 text-slate-300 transition hover:bg-white/10 hover:text-white lg:inline-flex"
            >
              {sidebarCollapsed ? (
                <PanelLeftOpen className="h-4 w-4" />
              ) : (
                <PanelLeftClose className="h-4 w-4" />
              )}
            </button>

            <Building2 className="h-4 w-4 text-indigo-400" />
            <select
              value={activeOrg?.id || ""}
              onChange={(e) => {
                const found = organizations.find((o) => o.id === e.target.value);
                if (found) setActiveOrg(found);
              }}
              className="rounded-lg border border-white/15 bg-white/5 px-2.5 py-1.5 text-xs font-semibold text-white outline-none"
            >
              {organizations.length === 0 && <option value="" className="bg-slate-900">No Organization</option>}
              {organizations.map((o) => (
                <option key={o.id} value={o.id} className="bg-slate-900">
                  {o.name}
                </option>
              ))}
            </select>

            <span className="text-slate-600">/</span>

            <select
              value={activeWorkspace?.id || ""}
              onChange={(e) => {
                const found = workspaces.find((w) => w.id === e.target.value);
                if (found) setActiveWorkspace(found);
              }}
              className="rounded-lg border border-white/15 bg-white/5 px-2.5 py-1.5 text-xs font-semibold text-white outline-none"
            >
              {workspaces.length === 0 && <option value="" className="bg-slate-900">No Workspace</option>}
              {workspaces.map((w) => (
                <option key={w.id} value={w.id} className="bg-slate-900">
                  {w.name}
                </option>
              ))}
            </select>

            <button
              onClick={() => setShowOrgModal(true)}
              className="inline-flex items-center gap-1 rounded-lg border border-white/15 bg-white/5 px-2.5 py-1.5 text-xs font-semibold text-slate-200 hover:bg-white/10"
            >
              <Plus className="h-3.5 w-3.5" />
              New
            </button>
          </div>

          <div className="flex items-center gap-4">
            <button
              onClick={toggleTheme}
              title={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              className="rounded-lg border border-white/15 bg-white/5 p-2 text-slate-300 transition hover:bg-white/10 hover:text-white"
            >
              {theme === "dark" ? <Sun className="h-4 w-4 text-amber-300" /> : <Moon className="h-4 w-4 text-indigo-400" />}
            </button>

            <div className="hidden items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3 py-1.5 text-xs text-slate-400 md:flex">
              <Search className="h-3.5 w-3.5" />
              <span>Search workflows, datasets, models...</span>
              <kbd className="rounded bg-white/10 px-1.5 py-0.5 text-[10px] font-semibold text-slate-300">
                ⌘K
              </kbd>
            </div>

            <div className="flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-indigo-500 to-cyan-400 text-xs font-bold text-white">
                {(user?.full_name || user?.email || "U")[0].toUpperCase()}
              </div>
              <span className="hidden text-xs font-semibold text-slate-200 sm:inline">
                {user?.full_name || user?.email}
              </span>
              <button
                onClick={handleLogout}
                title="Sign out"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          </div>
        </header>

        <main className="flex-1 bg-[radial-gradient(ellipse_at_top,_rgba(99,102,241,0.15),_transparent_60%)] p-6">
          {children}
        </main>
      </div>

      {/* Create Organization & Workspace Modal */}
      {showOrgModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-sm">
          <form
            onSubmit={handleCreateTenant}
            className="w-full max-w-md rounded-2xl border border-white/15 bg-[#11182B] p-6 text-white shadow-2xl"
          >
            <h2 className="text-lg font-bold">Create Organization &amp; Workspace</h2>
            <p className="mt-1 text-xs text-slate-400">
              Each organization is isolated with its own PostgreSQL RLS tenant context.
            </p>
            <div className="mt-4 space-y-3">
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-300">Organization Name</label>
                <input
                  type="text"
                  required
                  value={orgName}
                  onChange={(e) => setOrgName(e.target.value)}
                  placeholder="Acme Corp"
                  className="w-full rounded-xl border border-white/15 bg-white/5 px-3 py-2 text-sm text-white outline-none focus:border-indigo-400"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-300">Initial Workspace</label>
                <input
                  type="text"
                  required
                  value={wsName}
                  onChange={(e) => setWsName(e.target.value)}
                  placeholder="Finance"
                  className="w-full rounded-xl border border-white/15 bg-white/5 px-3 py-2 text-sm text-white outline-none focus:border-indigo-400"
                />
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowOrgModal(false)}
                className="rounded-xl px-4 py-2 text-xs font-semibold text-slate-300 hover:bg-white/10"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={creating}
                className="rounded-xl bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-60"
              >
                {creating ? "Creating..." : "Create"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

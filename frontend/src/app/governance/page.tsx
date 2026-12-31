"use client";

import { useEffect, useState } from "react";
import { Activity, ShieldCheck, Users } from "lucide-react";
import AppShell from "@/components/AppShell";
import { useTenant } from "@/context/TenantContext";
import { api, UsageRecordItem } from "@/lib/api";

export default function GovernancePage() {
  const { activeOrg, activeWorkspace } = useTenant();
  const [members, setMembers] = useState<Array<{ id: string; user_id: string; role: string; status: string }>>([]);
  const [audits, setAudits] = useState<
    Array<{ id: string; action: string; resource_type: string; outcome: string; created_at: string }>
  >([]);
  const [usage, setUsage] = useState<UsageRecordItem[]>([]);

  useEffect(() => {
    if (!activeOrg) return;
    Promise.allSettled([
      api.getOrgMembers(activeOrg.id),
      api.getOrgAuditLogs(activeOrg.id),
      activeWorkspace ? api.getWorkspaceUsage(activeWorkspace.id) : Promise.resolve({ records: [] }),
    ]).then(([mRes, aRes, uRes]) => {
      if (mRes.status === "fulfilled") setMembers(mRes.value);
      if (aRes.status === "fulfilled") setAudits(aRes.value);
      if (uRes.status === "fulfilled") setUsage(uRes.value.records || []);
    });
  }, [activeOrg, activeWorkspace]);

  return (
    <AppShell>
      <div className="mx-auto max-w-7xl space-y-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-white">Tenants, RBAC &amp; Governance</h1>
          <p className="text-xs text-slate-400">
            Organization members, role-based access, audit trails, and usage attribution.
          </p>
        </div>

        {/* Members */}
        <div className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
          <h2 className="flex items-center gap-2 text-sm font-bold text-white">
            <Users className="h-4 w-4 text-indigo-400" />
            Organization Members ({members.length})
          </h2>
          <div className="mt-3 divide-y divide-white/10 text-xs">
            {members.length === 0 ? (
              <p className="py-3 text-slate-400">No members found.</p>
            ) : (
              members.map((m, idx) => (
                <div key={m.id || m.user_id || idx} className="flex items-center justify-between py-2.5">
                  <span className="font-mono text-slate-300">{m.user_id}</span>
                  <div className="flex items-center gap-3">
                    <span className="rounded-full border border-indigo-400/30 bg-indigo-500/15 px-2.5 py-0.5 font-semibold text-indigo-300">
                      {m.role}
                    </span>
                    <span className="text-emerald-300">{m.status}</span>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="grid gap-6 lg:grid-cols-2">
          {/* Audit Logs */}
          <div className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <h2 className="flex items-center gap-2 text-sm font-bold text-white">
              <ShieldCheck className="h-4 w-4 text-emerald-400" />
              Audit Logs ({audits.length})
            </h2>
            <div className="mt-3 max-h-80 divide-y divide-white/10 overflow-y-auto text-xs">
              {audits.length === 0 ? (
                <p className="py-3 text-slate-400">No audit events recorded yet.</p>
              ) : (
                audits.slice(0, 100).map((a) => (
                  <div key={a.id} className="flex items-center justify-between py-2.5">
                    <div>
                      <p className="font-semibold text-white">{a.action}</p>
                      <p className="text-[11px] text-slate-400">{a.resource_type}</p>
                    </div>
                    <span className="text-emerald-300">{a.outcome}</span>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Usage Attribution */}
          <div className="rounded-2xl border border-white/10 bg-[#11182B] p-5 shadow-lg">
            <h2 className="flex items-center gap-2 text-sm font-bold text-white">
              <Activity className="h-4 w-4 text-cyan-400" />
              Workspace Usage Attribution ({usage.length})
            </h2>
            <div className="mt-3 max-h-80 divide-y divide-white/10 overflow-y-auto text-xs">
              {usage.length === 0 ? (
                <p className="py-3 text-slate-400">No usage records yet.</p>
              ) : (
                usage.slice(0, 20).map((u) => (
                  <div key={u.id} className="flex items-center justify-between py-2.5">
                    <div>
                      <p className="font-semibold text-white">{u.event_type}</p>
                      <p className="text-[11px] text-slate-400">{u.model || "default"}</p>
                    </div>
                    <span className="text-slate-400">
                      {new Date(u.created_at).toLocaleString()}
                    </span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </AppShell>
  );
}

"use client";

import React, { createContext, useContext, useEffect, useState } from "react";
import { api, Organization, Workspace } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";

interface TenantContextValue {
  organizations: Organization[];
  activeOrg: Organization | null;
  workspaces: Workspace[];
  activeWorkspace: Workspace | null;
  setActiveOrg: (org: Organization) => void;
  setActiveWorkspace: (ws: Workspace) => void;
  refreshTenants: () => Promise<void>;
}

const TenantContext = createContext<TenantContextValue | undefined>(undefined);

export function TenantProvider({ children }: { children: React.ReactNode }) {
  const { user } = useAuth();
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [activeOrg, setActiveOrgState] = useState<Organization | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [activeWorkspace, setActiveWorkspace] = useState<Workspace | null>(null);

  const loadWorkspaces = async (orgId: string) => {
    try {
      const wsList = await api.listWorkspaces(orgId);
      setWorkspaces(wsList);
      setActiveWorkspace(wsList[0] || null);
    } catch {
      setWorkspaces([]);
      setActiveWorkspace(null);
    }
  };

  const refreshTenants = async () => {
    if (!user) {
      setOrganizations([]);
      setActiveOrgState(null);
      setWorkspaces([]);
      setActiveWorkspace(null);
      return;
    }
    try {
      const orgs = await api.listOrganizations();
      setOrganizations(orgs);
      const first = orgs[0] || null;
      setActiveOrgState(first);
      if (first) {
        await loadWorkspaces(first.id);
      }
    } catch {
      setOrganizations([]);
    }
  };

  useEffect(() => {
    refreshTenants();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.id]);

  const setActiveOrg = (org: Organization) => {
    setActiveOrgState(org);
    loadWorkspaces(org.id);
  };

  return (
    <TenantContext.Provider
      value={{
        organizations,
        activeOrg,
        workspaces,
        activeWorkspace,
        setActiveOrg,
        setActiveWorkspace,
        refreshTenants,
      }}
    >
      {children}
    </TenantContext.Provider>
  );
}

export function useTenant() {
  const ctx = useContext(TenantContext);
  if (!ctx) throw new Error("useTenant must be used inside TenantProvider");
  return ctx;
}

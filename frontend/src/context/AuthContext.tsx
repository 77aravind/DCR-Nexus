"use client";

import React, { createContext, useContext, useEffect, useState } from "react";
import {
  api,
  clearStoredTokens,
  getStoredTokens,
  setStoredTokens,
  UserProfile,
} from "@/lib/api";

interface AuthContextValue {
  user: UserProfile | null;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string, fullName: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    const { access } = getStoredTokens();
    if (!access) {
      setIsLoading(false);
      return;
    }
    api
      .me()
      .then((u) => setUser(u))
      .catch(() => clearStoredTokens())
      .finally(() => setIsLoading(false));
  }, []);

  const login = async (email: string, password: string) => {
    const tokens = await api.login({ email, password });
    setStoredTokens(tokens.access_token, tokens.refresh_token);
    const profile = await api.me();
    setUser(profile);
  };

  const register = async (email: string, password: string, fullName: string) => {
    const tokens = await api.register({ email, password, full_name: fullName });
    setStoredTokens(tokens.access_token, tokens.refresh_token);
    const profile = await api.me();
    setUser(profile);
  };

  const logout = async () => {
    try {
      await api.logout();
    } catch {
      // ignore if already expired
    } finally {
      clearStoredTokens();
      setUser(null);
    }
  };

  return (
    <AuthContext.Provider value={{ user, isLoading, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}

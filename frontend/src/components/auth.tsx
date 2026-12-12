"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { api, refreshSession, setAccessToken, setUnauthorizedHandler } from "@/lib/api";
import type { Token, User } from "@/lib/types";

interface AuthState {
  user: User | null;
  ready: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const router = useRouter();

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null);
      router.replace("/login");
    });
    (async () => {
      if (await refreshSession()) {
        try { setUser(await api<User>("/auth/me")); } catch { setUser(null); }
      }
      setReady(true);
    })();
    return () => setUnauthorizedHandler(null);
  }, [router]);

  const login = useCallback(async (email: string, password: string) => {
    const t = await api<Token>("/auth/login", { body: { email, password } });
    setAccessToken(t.access_token);
    setUser(await api<User>("/auth/me"));
  }, []);

  const register = useCallback(async (email: string, password: string) => {
    await api<User>("/auth/register", { body: { email, password } });
    await login(email, password);
  }, [login]);

  const logout = useCallback(async () => {
    try { await api("/auth/logout", { method: "POST" }); } catch { /* already gone */ }
    setAccessToken(null);
    setUser(null);
    router.replace("/login");
  }, [router]);

  const value = useMemo(() => ({ user, ready, login, register, logout }),
    [user, ready, login, register, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}

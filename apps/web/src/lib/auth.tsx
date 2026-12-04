"use client";

import { createContext, useCallback, useContext, useEffect, useState, useSyncExternalStore } from "react";
import { api, getToken, setToken } from "./api";
import type { Customer, Principal, Role } from "./types";

interface Session {
  user: Principal | null;
  customer: Customer | null;
  ready: boolean;
  signInDemo: (role: Role) => Promise<Principal>;
  /** Demo sessions only: switch role, returning to the same demo account as before. */
  switchDemo: (role: Role) => Promise<Principal>;
  signOut: () => void;
  refresh: () => Promise<void>;
}

const SessionContext = createContext<Session | null>(null);

const demoKey = (role: Role) => `proviso.demo.${role}`;

export function isDemo(user: Principal | null): boolean {
  return Boolean(user?.user_id.startsWith("demo:"));
}

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<Principal | null>(null);
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [ready, setReady] = useState(false);

  const refresh = useCallback(async () => {
    if (!getToken()) {
      setUser(null);
      setCustomer(null);
      setReady(true);
      return;
    }
    try {
      const me = await api<{ user: Principal; customer: Customer | null }>("/api/me");
      setUser(me.user);
      setCustomer(me.customer);
    } catch {
      setUser(null);
      setCustomer(null);
    } finally {
      setReady(true);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load the session once on mount
    void refresh();
    const onChange = () => void refresh();
    window.addEventListener("proviso:session", onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener("proviso:session", onChange);
      window.removeEventListener("storage", onChange);
    };
  }, [refresh]);

  const signInDemo = useCallback(async (role: Role) => {
    const session = await api<{ token: string; user: Principal }>("/api/auth/demo", {
      method: "POST",
      body: { role },
    });
    setToken(session.token);
    return session.user;
  }, []);

  const switchDemo = useCallback(
    async (role: Role) => {
      const current = getToken();
      if (current && user) window.localStorage.setItem(demoKey(user.role), current);
      const saved = window.localStorage.getItem(demoKey(role));
      if (saved) {
        setToken(saved);
        try {
          const me = await api<{ user: Principal }>("/api/me");
          if (me.user.role === role) return me.user;
        } catch {
          // expired or reset: fall through to a fresh demo account
        }
      }
      return signInDemo(role);
    },
    [user, signInDemo],
  );

  const signOut = useCallback(() => {
    for (const role of ["customer", "operator"] as const) window.localStorage.removeItem(demoKey(role));
    setToken(null);
  }, []);

  return (
    <SessionContext.Provider value={{ user, customer, ready, signInDemo, switchDemo, signOut, refresh }}>
      {children}
    </SessionContext.Provider>
  );
}

const noSubscription = () => () => {};

/** False while a component hydrates, true afterwards: lets it match the server HTML first. */
export function useHydrated(): boolean {
  return useSyncExternalStore(
    noSubscription,
    () => true,
    () => false,
  );
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  const hydrated = useHydrated();
  if (!session) throw new Error("useSession outside SessionProvider");
  // The session lives in localStorage, which the server never sees. A boundary can hydrate after
  // the session has loaded, so each component renders the signed-out state while it hydrates.
  return hydrated ? session : { ...session, user: null, customer: null, ready: false };
}

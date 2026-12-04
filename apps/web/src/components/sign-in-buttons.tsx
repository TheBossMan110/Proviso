"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowRight, UserCog } from "lucide-react";
import { API_URL, api } from "@/lib/api";
import { useSession } from "@/lib/auth";
import type { Role } from "@/lib/types";
import { Button, GitHubMark } from "./ui";

export function useAuthConfig() {
  const [config, setConfig] = useState<{ github: boolean; demo: boolean } | null>(null);
  useEffect(() => {
    api<{ github: boolean; demo: boolean }>("/api/auth/config")
      .then(setConfig)
      .catch(() => setConfig({ github: false, demo: false }));
  }, []);
  return config;
}

export function SignInButtons({ next, compact }: { next?: string; compact?: boolean }) {
  const router = useRouter();
  const { signInDemo, user } = useSession();
  const config = useAuthConfig();
  const [busy, setBusy] = useState<Role | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function demo(role: Role) {
    setBusy(role);
    setError(null);
    try {
      const principal = await signInDemo(role);
      router.push(next ?? (principal.role === "operator" ? "/ops" : "/support"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setBusy(null);
    }
  }

  if (user) {
    return (
      <Button size={compact ? "md" : "lg"} href={user.role === "operator" ? "/ops" : "/support"}>
        Continue as {user.name.split(" ")[0]} <ArrowRight className="size-4" />
      </Button>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap gap-3">
        <Button size={compact ? "md" : "lg"} loading={busy === "customer"} onClick={() => demo("customer")}>
          Try it as a customer <ArrowRight className="size-4" />
        </Button>
        <Button
          size={compact ? "md" : "lg"}
          variant="secondary"
          loading={busy === "operator"}
          onClick={() => demo("operator")}
        >
          <UserCog className="size-4" /> Operator console
        </Button>
        {config?.github && (
          <Button
            size={compact ? "md" : "lg"}
            variant="secondary"
            href={`${API_URL}/api/auth/github/login?next=${encodeURIComponent(next ?? "/support")}`}
          >
            <GitHubMark /> Sign in with GitHub
          </Button>
        )}
      </div>
      {error && <p className="text-xs text-blocked">{error}</p>}
      {config && !config.demo && !config.github && (
        <p className="text-xs text-agent">The API is not reachable right now.</p>
      )}
    </div>
  );
}

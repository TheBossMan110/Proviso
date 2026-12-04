"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { setToken } from "@/lib/api";
import { Spinner } from "@/components/ui";

/** GitHub sign-in lands here with the session in the URL fragment (never sent to a server). */
export default function AuthCallback() {
  const router = useRouter();
  useEffect(() => {
    const params = new URLSearchParams(window.location.hash.slice(1));
    const token = params.get("token");
    const next = params.get("next") ?? "/support";
    window.history.replaceState(null, "", window.location.pathname);
    if (token) {
      setToken(token);
      router.replace(next.startsWith("/") && !next.startsWith("//") ? next : "/support");
    } else {
      router.replace("/signin?error=github");
    }
  }, [router]);
  return (
    <div className="flex justify-center py-32">
      <Spinner className="size-6" />
    </div>
  );
}

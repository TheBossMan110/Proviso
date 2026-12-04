"use client";

import { useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { setToken } from "@/lib/api";
import { useSession } from "@/lib/auth";
import { Spinner } from "@/components/ui";

/** GitHub sign-in lands here with the session in the URL fragment (never sent to a server). */
export default function AuthCallback() {
  const router = useRouter();
  const { refresh } = useSession();
  const handled = useRef(false);
  useEffect(() => {
    // Once only: the token is removed from the URL below, so a second run would see none.
    if (handled.current) return;
    handled.current = true;
    const params = new URLSearchParams(window.location.hash.slice(1));
    const token = params.get("token");
    const next = params.get("next") ?? "/support";
    window.history.replaceState(null, "", window.location.pathname);
    if (token) {
      setToken(token);
      // Load the session first, so the next page does not see a signed-out user and bounce.
      void refresh().then(() => router.replace(next.startsWith("/") && !next.startsWith("//") ? next : "/support"));
    } else {
      router.replace("/signin?error=github");
    }
  }, [router, refresh]);
  return (
    <div className="flex justify-center py-32">
      <Spinner className="size-6" />
    </div>
  );
}

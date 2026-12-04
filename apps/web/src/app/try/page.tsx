"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Button, Card, Logo, Spinner } from "@/components/ui";
import { isDemo, useSession } from "@/lib/auth";
import type { Role } from "@/lib/types";

/** One-click entry for judges: /try (a fresh customer) or /try?as=operator. */
function Try() {
  const params = useSearchParams();
  const router = useRouter();
  const role: Role = params.get("as") === "operator" ? "operator" : "customer";
  const { user, ready, signInDemo, switchDemo } = useSession();
  const started = useRef(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || started.current) return;
    started.current = true;
    const go = (r: Role) => router.replace(r === "operator" ? "/ops" : "/support");
    if (user?.role === role) {
      go(role);
      return;
    }
    (isDemo(user) ? switchDemo(role) : signInDemo(role))
      .then((principal) => go(principal.role))
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Sign-in failed"));
  }, [ready, user, role, router, signInDemo, switchDemo]);

  return (
    <Card className="flex w-full max-w-md flex-col items-center p-10 text-center">
      <Logo className="size-10" />
      {error ? (
        <>
          <p className="mt-6 text-sm text-blocked">{error}</p>
          <Button className="mt-6" href="/signin">
            Choose how to sign in
          </Button>
        </>
      ) : (
        <>
          <p className="mt-6 font-medium">
            {role === "operator" ? "Opening the operator console" : "Creating your demo customer account"}
          </p>
          <p className="mt-1 text-sm text-muted">
            {role === "operator" ? "Every request, proof and email, live." : "Six real orders, ready to try."}
          </p>
          <Spinner className="mt-6 size-5" />
        </>
      )}
    </Card>
  );
}

export default function TryPage() {
  return (
    <div className="mx-auto flex max-w-7xl justify-center px-4 py-24">
      <Suspense fallback={<Spinner className="size-5" />}>
        <Try />
      </Suspense>
    </div>
  );
}

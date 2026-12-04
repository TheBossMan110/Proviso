"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { ShieldCheck } from "lucide-react";
import { SignInButtons } from "@/components/sign-in-buttons";
import { Card, Logo } from "@/components/ui";

function SignIn() {
  const params = useSearchParams();
  const next = params.get("next") ?? undefined;
  const error = params.get("error");
  return (
    <Card className="w-full max-w-xl p-8">
      <Logo className="size-9" />
      <h1 className="mt-6 text-2xl font-semibold tracking-tight">Sign in to Proviso</h1>
      <p className="mt-2 text-sm leading-relaxed text-muted">
        A guest customer account comes with six orders that exercise every part of the store
        policy. The operator console shows every request, proof and policy change.
      </p>
      {error && (
        <p className="mt-4 rounded-lg bg-blocked-soft px-3 py-2 text-xs text-blocked">
          GitHub sign-in did not complete. Try again, or continue as a guest.
        </p>
      )}
      <div className="mt-8">
        <SignInButtons next={next} compact />
      </div>
      <div className="mt-8 flex items-start gap-2 border-t border-line pt-5 text-xs text-muted">
        <ShieldCheck className="mt-0.5 size-4 shrink-0 text-proved" />
        Your account is who the agent acts for. It comes from your signed session, never from
        what you type, so a message cannot make it act on someone else&apos;s order.
      </div>
    </Card>
  );
}

export default function SignInPage() {
  return (
    <div className="mx-auto flex max-w-7xl justify-center px-4 py-20">
      <Suspense fallback={null}>
        <SignIn />
      </Suspense>
    </div>
  );
}

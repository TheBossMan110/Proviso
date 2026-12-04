"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import { motion } from "motion/react";
import { ArrowLeftRight, LogOut } from "lucide-react";
import { isDemo, useSession } from "@/lib/auth";
import { cn } from "@/lib/format";
import { Badge, Button, Logo } from "./ui";

const LINKS = [
  { href: "/support", label: "Support", role: "customer" as const },
  { href: "/ops", label: "Operations", role: "operator" as const },
  { href: "/skills", label: "Skills" },
  { href: "/policy", label: "Policy" },
  { href: "/playground", label: "Break it" },
];

export function Nav() {
  const pathname = usePathname();
  const router = useRouter();
  const { user, ready, signOut, switchDemo } = useSession();
  const [switching, setSwitching] = useState(false);
  const links = LINKS.filter((link) => !link.role || !user || user.role === link.role);
  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);
  const other = user?.role === "operator" ? "customer" : "operator";

  async function switchRole() {
    setSwitching(true);
    try {
      const next = await switchDemo(other);
      router.push(next.role === "operator" ? "/ops" : "/support");
    } finally {
      setSwitching(false);
    }
  }

  return (
    <header className="sticky top-0 z-40 border-b border-line bg-ink-950/70 backdrop-blur-xl">
      <div className="mx-auto flex h-14 max-w-7xl items-center gap-6 px-4 md:px-6">
        <Link href="/" className="group flex items-center gap-2.5 font-semibold tracking-tight">
          <Logo className="size-6 transition-transform duration-300 group-hover:rotate-[-8deg] group-hover:scale-110" />
          <span>Proviso</span>
        </Link>
        <nav className="hidden items-center gap-1 md:flex">
          {links.map((link) => (
            <Link
              key={link.href}
              href={link.href}
              className={cn(
                "relative rounded-lg px-3 py-1.5 text-sm transition-colors",
                isActive(link.href) ? "text-fg" : "text-muted hover:text-fg",
              )}
            >
              {isActive(link.href) && (
                <motion.span
                  layoutId="nav-pill"
                  className="absolute inset-0 -z-10 rounded-lg bg-white/[0.08] ring-1 ring-inset ring-line"
                  transition={{ type: "spring", stiffness: 420, damping: 34 }}
                />
              )}
              {link.label}
            </Link>
          ))}
        </nav>
        <div className="ml-auto flex items-center gap-2">
          {ready && user ? (
            <>
              {isDemo(user) && (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={switchRole}
                  loading={switching}
                  title={`Switch to the ${other} view`}
                >
                  {!switching && <ArrowLeftRight className="size-3.5" />}
                  <span className="hidden sm:inline">{other === "operator" ? "Operator view" : "Customer view"}</span>
                </Button>
              )}
              <div className="hidden items-center gap-2 lg:flex">
                {user.avatar_url ? (
                  // eslint-disable-next-line @next/next/no-img-element -- remote avatar, no optimisation needed
                  <img src={user.avatar_url} alt="" className="size-6 rounded-full" />
                ) : (
                  <div className="grid size-6 place-items-center rounded-full bg-gradient-to-br from-proved/40 to-info/40 text-[10px] font-semibold">
                    {user.name.slice(0, 1)}
                  </div>
                )}
                <span className="max-w-[10rem] truncate text-sm text-fg/90">{user.name}</span>
                <Badge tone={user.role === "operator" ? "violet" : "info"}>
                  {user.role === "operator" ? "operator" : user.customer_id}
                </Badge>
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => {
                  signOut();
                  router.push("/");
                }}
                aria-label="Sign out"
                title="Sign out"
              >
                <LogOut className="size-4" />
              </Button>
            </>
          ) : ready ? (
            <Button href="/signin" size="sm" variant="secondary">
              Sign in
            </Button>
          ) : null}
        </div>
      </div>
      <nav className="flex gap-1 overflow-x-auto px-4 pb-2 md:hidden">
        {links.map((link) => (
          <Link
            key={link.href}
            href={link.href}
            className={cn(
              "shrink-0 rounded-lg px-3 py-1 text-xs transition-colors",
              isActive(link.href) ? "bg-white/[0.07] text-fg" : "text-muted",
            )}
          >
            {link.label}
          </Link>
        ))}
      </nav>
    </header>
  );
}

/** Shown while the route is resolved on the client. */
export function NavFallback() {
  return (
    <header className="sticky top-0 z-40 border-b border-line bg-ink-950/70 backdrop-blur-xl">
      <div className="mx-auto flex h-14 max-w-7xl items-center gap-2.5 px-4 font-semibold tracking-tight md:px-6">
        <Logo className="size-6" />
        <span>Proviso</span>
      </div>
    </header>
  );
}

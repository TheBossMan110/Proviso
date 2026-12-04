import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import Link from "next/link";
import { Suspense } from "react";
import { MotionProvider } from "@/components/motion";
import { Nav, NavFallback } from "@/components/nav";
import { GitHubMark, Logo } from "@/components/ui";
import { SessionProvider } from "@/lib/auth";
import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "Proviso: proved AI agent skills",
  description:
    "Proviso compiles what an AI agent does repeatedly into small programs, proves with Z3 that they follow your policy for every input, and runs them with no model call.",
};

const REPO_URL = process.env.NEXT_PUBLIC_REPO_URL;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="backdrop flex min-h-full flex-col">
        <MotionProvider>
          <SessionProvider>
            <Suspense fallback={<NavFallback />}>
              <Nav />
            </Suspense>
            <main className="flex-1">{children}</main>
            <footer className="border-t border-line">
              <div className="mx-auto flex max-w-7xl flex-col items-center justify-between gap-3 px-4 py-6 text-xs text-faint md:flex-row md:px-6">
                <div className="flex items-center gap-2">
                  <Logo className="size-4" />
                  <span>Proviso · Zyrelyx Global AI Hackathon 2026</span>
                </div>
                <nav className="flex items-center gap-4">
                  <Link href="/skills" className="transition-colors hover:text-muted">
                    Skills
                  </Link>
                  <Link href="/policy" className="transition-colors hover:text-muted">
                    Policy
                  </Link>
                  <Link href="/playground" className="transition-colors hover:text-muted">
                    Break it
                  </Link>
                  {REPO_URL && (
                    <a href={REPO_URL} className="flex items-center gap-1.5 transition-colors hover:text-muted">
                      <GitHubMark className="size-3.5" /> Source
                    </a>
                  )}
                </nav>
              </div>
            </footer>
          </SessionProvider>
        </MotionProvider>
      </body>
    </html>
  );
}

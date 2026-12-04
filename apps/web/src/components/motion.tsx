"use client";

import { useEffect, useRef, useState } from "react";
import { MotionConfig, animate, motion, useInView } from "motion/react";

/** Motion follows the visitor's reduced-motion setting everywhere. */
export function MotionProvider({ children }: { children: React.ReactNode }) {
  return <MotionConfig reducedMotion="user">{children}</MotionConfig>;
}

const EASE = [0.22, 1, 0.36, 1] as const;

/** Fades content up once, the first time it scrolls into view. */
export function Reveal({
  children,
  delay = 0,
  className,
}: {
  children: React.ReactNode;
  delay?: number;
  className?: string;
}) {
  return (
    <motion.div
      className={className}
      initial={{ opacity: 0, y: 18 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, margin: "-60px" }}
      transition={{ duration: 0.55, delay, ease: EASE }}
    >
      {children}
    </motion.div>
  );
}

/** Counts up to a number once it is on screen. */
export function CountUp({
  value,
  format = (n) => Math.round(n).toLocaleString("en-US"),
  duration = 1.2,
}: {
  value: number;
  format?: (n: number) => string;
  duration?: number;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref, { once: true, margin: "-40px" });
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (!inView) return;
    const controls = animate(0, value, { duration, ease: EASE, onUpdate: setShown });
    return () => controls.stop();
  }, [inView, value, duration]);
  return (
    <span ref={ref} className="tabular-nums">
      {format(shown)}
    </span>
  );
}

/** A horizontal bar that grows to `fraction` of its track when on screen. */
export function Bar({ fraction, className, delay = 0 }: { fraction: number; className?: string; delay?: number }) {
  return (
    <div className="h-2 overflow-hidden rounded-full bg-white/[0.05]">
      <motion.div
        className={`h-full origin-left rounded-full ${className ?? ""}`}
        initial={{ scaleX: 0 }}
        whileInView={{ scaleX: Math.max(0.02, Math.min(1, fraction)) }}
        viewport={{ once: true, margin: "-40px" }}
        transition={{ duration: 1.1, delay, ease: EASE }}
      />
    </div>
  );
}

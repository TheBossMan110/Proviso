"use client";

import { useEffect } from "react";
import { motion } from "motion/react";

// The first page renders straight from the server HTML: no fade, nothing hidden while JS loads.
// Later navigations remount this template, and those get a short entrance.
let firstPage = true;

export default function Template({ children }: { children: React.ReactNode }) {
  const animate = !firstPage;
  useEffect(() => {
    firstPage = false;
  }, []);
  return (
    <motion.div
      initial={animate ? { opacity: 0, y: 10 } : false}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}
    >
      {children}
    </motion.div>
  );
}

import type { ReactNode } from "react";
import { AppShell } from "@/components/layout/app-shell";

// The shell holds its own Suspense boundaries: its frame renders in the
// static shell and only the session-dependent parts stream in.
export default function AppLayout({ children }: { children: ReactNode }) {
  return <AppShell>{children}</AppShell>;
}

import { redirect } from "next/navigation";

// The authenticated application shell arrives in Phase 1. Until then the root
// route hands off to the dashboard, which the proxy guards.
export default function Home() {
  redirect("/dashboard");
}

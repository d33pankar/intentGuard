import { connection } from "next/server";
import { getApiStatus } from "@/lib/api/system";

export async function ApiStatus() {
  // Request-time only: the status must never be baked into the static shell.
  await connection();
  const status = await getApiStatus();
  return (
    <p
      data-testid="api-status"
      className="text-center text-xs text-muted-foreground"
    >
      {status.ok ? `API v${status.version} · connected` : "API unavailable"}
    </p>
  );
}

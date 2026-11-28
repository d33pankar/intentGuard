import "server-only";
import { systemHealth } from "@intentguard/api-client";
import { apiClient } from "@/lib/api/server";

export type ApiStatus = { ok: true; version: string } | { ok: false };

export async function getApiStatus(): Promise<ApiStatus> {
  try {
    const client = await apiClient();
    const { data, error } = await systemHealth({ client });
    if (error || !data?.data) {
      return { ok: false };
    }
    return { ok: true, version: data.data.version };
  } catch {
    return { ok: false };
  }
}

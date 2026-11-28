"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { configureBrowserClient } from "@/lib/api/client";

export function AppProviders({ children }: { children: ReactNode }) {
  const [queryClient] = useState(() => {
    configureBrowserClient();
    return new QueryClient({
      defaultOptions: { queries: { staleTime: 30_000, retry: 1 } },
    });
  });
  return (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}

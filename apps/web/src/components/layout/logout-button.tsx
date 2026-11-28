"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { logout } from "@/lib/auth/api";

export function LogoutButton() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  return (
    <>
      {failed ? (
        <span role="alert" className="text-xs text-destructive">
          Sign-out failed. Try again.
        </span>
      ) : null}
      <Button
        variant="outline"
        size="sm"
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          setFailed(false);
          const signedOut = await logout().catch(() => false);
          if (!signedOut) {
            // The session may still exist: stay on the page and keep its data.
            setFailed(true);
            setBusy(false);
            return;
          }
          // Query keys carry no user: drop the cache before the next page.
          queryClient.clear();
          router.push("/login");
          router.refresh();
        }}
      >
        Sign out
      </Button>
    </>
  );
}

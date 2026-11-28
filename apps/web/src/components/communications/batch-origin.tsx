"use client";

import { batchesGetOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { batchHref, batchMention } from "@/lib/batches";

/**
 * Where a communication came from when a batch brought it (ADR-0025): "From
 * batch November calls", which opens the batch's page. Until the batch is
 * read, or if it cannot be, the link says "a batch".
 */
export function BatchOrigin({ batchId }: { batchId: string }) {
  const read = useQuery(batchesGetOptions({ path: { batch_id: batchId } }));
  const found = read.data?.data;
  return (
    <p className="text-sm text-muted-foreground" data-testid="batch-origin">
      From{" "}
      <Link
        className="underline underline-offset-2 hover:text-foreground"
        href={batchHref(batchId)}
      >
        {found ? batchMention(found) : "a batch"}
      </Link>
    </p>
  );
}

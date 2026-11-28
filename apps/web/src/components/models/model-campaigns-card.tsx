"use client";

import type { CampaignOut } from "@intentguard/api-client";
import Link from "next/link";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { campaignLabel, titleCase } from "@/lib/format";

/**
 * The campaigns whose current policy version names this model (ADR-0030):
 * the calls ingested for them from now on are scored with it. The default
 * model also scores every campaign whose policy names none.
 */
export function ModelCampaignsCard({
  campaigns,
  pending,
  error,
  isDefault,
}: {
  campaigns: readonly CampaignOut[];
  pending: boolean;
  error: unknown;
  isDefault: boolean;
}) {
  return (
    <Card
      data-testid="model-campaigns"
      data-state={pending ? "loading" : "ready"}
    >
      <CardHeader>
        <CardTitle>Campaigns that use it</CardTitle>
        <CardDescription>
          The campaigns whose current policy version names this model.
          {isDefault
            ? " As the default, it also scores every campaign whose policy names no model."
            : ""}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {pending ? <Skeleton className="h-8 w-full" /> : null}
        {error ? (
          <p className="text-sm text-destructive">{problemMessage(error)}</p>
        ) : null}
        {!pending && !error && campaigns.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            No campaign&apos;s policy names it.
          </p>
        ) : null}
        {campaigns.length > 0 ? (
          <ul className="space-y-1 text-sm">
            {campaigns.map((campaign) => (
              <li key={campaign.id} className="flex items-center gap-2">
                <Link
                  className="font-medium hover:underline"
                  href={`/campaigns/${campaign.id}`}
                >
                  {campaignLabel(campaign)}
                </Link>
                <span className="text-muted-foreground">
                  {titleCase(campaign.status)}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </CardContent>
    </Card>
  );
}

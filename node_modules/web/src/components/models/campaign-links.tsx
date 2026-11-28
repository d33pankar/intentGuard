import type { CampaignOut } from "@intentguard/api-client";
import Link from "next/link";
import { campaignLabel } from "@/lib/format";
import { listSeparator } from "@/lib/models";

/**
 * Campaigns named in a sentence ("A, B and C"), each linked to its page:
 * where a campaign is given another model, with a new policy version.
 */
export function CampaignLinks({
  campaigns,
}: {
  campaigns: readonly CampaignOut[];
}) {
  return (
    <>
      {campaigns.map((campaign, index) => (
        <span key={campaign.id}>
          {listSeparator(index, campaigns.length)}
          <Link
            className="font-medium underline"
            href={`/campaigns/${encodeURIComponent(campaign.id)}`}
          >
            {campaignLabel(campaign)}
          </Link>
        </span>
      ))}
    </>
  );
}

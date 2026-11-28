"use client";

import {
  campaignsListOptions,
  productsGetOptions,
  productsUpdateMutation,
} from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { SubjectHistory } from "@/components/audit/subject-history";
import { CampaignForm } from "@/components/catalog/campaign-form";
import { PageHeader } from "@/components/layout/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { titleCase } from "@/lib/format";
import { windowPolicyLabel } from "@/lib/windows";

export function ProductDetail({
  productId,
  canManage,
  canViewAudit,
}: {
  productId: string;
  canManage: boolean;
  canViewAudit: boolean;
}) {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const product = useQuery(
    productsGetOptions({ path: { product_id: productId } }),
  );
  const campaigns = useQuery(
    campaignsListOptions({ query: { product_id: productId } }),
  );
  const update = useMutation({
    ...productsUpdateMutation(),
    onSuccess: () => {
      setNotice(null);
      queryClient.invalidateQueries({
        queryKey: productsGetOptions({ path: { product_id: productId } })
          .queryKey,
      });
      // Product lists (the scoring form offers active products only) and
      // campaign rows, which carry the product's name.
      invalidateAfter(queryClient, "productChanged");
    },
    onError: (error) => setNotice(problemMessage(error)),
  });

  if (product.isPending) {
    return <Skeleton className="h-32 w-full" />;
  }
  if (product.isError || !product.data?.data) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(product.error, "Product not found")}
      </p>
    );
  }
  const p = product.data.data;
  const rows = campaigns.data?.data ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        crumbs={[{ href: "/products", label: "Products" }]}
        title={
          <span data-testid="product-title">
            {p.name}{" "}
            <span className="font-mono text-base text-muted-foreground">
              {p.code}
            </span>
          </span>
        }
        description={p.description || "No description."}
        actions={
          canManage ? (
            <Button
              variant="outline"
              disabled={update.isPending}
              onClick={() =>
                update.mutate({
                  path: { product_id: p.id },
                  body: { is_archived: !p.is_archived },
                })
              }
            >
              {p.is_archived ? "Unarchive" : "Archive"}
            </Button>
          ) : null
        }
      />
      {p.is_archived ? <Badge variant="outline">Archived</Badge> : null}
      <output className="block min-h-4 text-xs text-destructive">
        {notice}
      </output>

      <Card>
        <CardHeader>
          <CardTitle>Campaigns</CardTitle>
          <CardDescription>
            Each campaign carries its own versioned decision policy.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          {canManage && !p.is_archived ? (
            <CampaignForm productId={p.id} />
          ) : null}
          {campaigns.isPending ? <Skeleton className="h-16 w-full" /> : null}
          {rows.length > 0 ? (
            <Table data-testid="campaigns-table">
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Window</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((c) => (
                  <TableRow key={c.id}>
                    <TableCell className="font-medium">
                      <Link
                        className="hover:underline"
                        href={`/campaigns/${c.id}`}
                      >
                        {c.name}
                      </Link>{" "}
                      {c.is_default ? (
                        <Badge variant="secondary">default</Badge>
                      ) : null}
                    </TableCell>
                    <TableCell>{titleCase(c.status)}</TableCell>
                    <TableCell className="text-muted-foreground">
                      {windowPolicyLabel(c.window_policy)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : null}
        </CardContent>
      </Card>

      {canViewAudit ? (
        <SubjectHistory subjectType="product" subjectId={p.id} />
      ) : null}
    </div>
  );
}

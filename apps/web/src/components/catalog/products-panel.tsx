"use client";

import { productsListOptions } from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { ProductForm } from "@/components/catalog/product-form";
import { Badge } from "@/components/ui/badge";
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
import { formatDate } from "@/lib/format";

export function ProductsPanel({ canManage }: { canManage: boolean }) {
  const [includeArchived, setIncludeArchived] = useState(false);
  const toggleId = useId();
  const products = useQuery(
    productsListOptions({ query: { include_archived: includeArchived } }),
  );
  const rows = products.data?.data ?? [];

  return (
    <div className="space-y-6">
      {canManage ? (
        <Card>
          <CardHeader>
            <CardTitle>New product</CardTitle>
            <CardDescription>
              Every product starts with a default campaign and policy v1.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ProductForm />
          </CardContent>
        </Card>
      ) : null}
      <Card>
        <CardHeader className="flex flex-row items-start justify-between gap-4">
          <div>
            <CardTitle>Products</CardTitle>
            <CardDescription>
              What the organization sells; campaigns hang off a product.
            </CardDescription>
          </div>
          <label
            htmlFor={toggleId}
            className="flex items-center gap-2 text-xs text-muted-foreground"
          >
            <input
              id={toggleId}
              type="checkbox"
              checked={includeArchived}
              onChange={(e) => setIncludeArchived(e.target.checked)}
            />
            Show archived
          </label>
        </CardHeader>
        <CardContent>
          {products.isPending ? <Skeleton className="h-24 w-full" /> : null}
          {products.isError ? (
            <p className="text-sm text-destructive">
              {problemMessage(products.error)}
            </p>
          ) : null}
          {products.isSuccess && rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">No products yet.</p>
          ) : null}
          {rows.length > 0 ? (
            <Table data-testid="products-table">
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Code</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Created</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((p) => (
                  <TableRow key={p.id}>
                    <TableCell className="font-medium">
                      <Link
                        className="hover:underline"
                        href={`/products/${p.id}`}
                      >
                        {p.name}
                      </Link>
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {p.code}
                    </TableCell>
                    <TableCell>
                      {p.is_archived ? (
                        <Badge variant="outline">Archived</Badge>
                      ) : (
                        <Badge variant="secondary">Active</Badge>
                      )}
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {formatDate(p.created_at)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}

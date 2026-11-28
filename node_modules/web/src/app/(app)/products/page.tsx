import type { Metadata } from "next";
import { Suspense } from "react";
import { ProductsPanel } from "@/components/catalog/products-panel";
import { PageHeader } from "@/components/layout/page-header";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Products" };

async function Products() {
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return <ProductsPanel canManage={can(role, "catalog.manage")} />;
}

export default function ProductsPage() {
  return (
    <div className="mx-auto w-full max-w-5xl space-y-6">
      <PageHeader
        title="Products"
        description="Products, their campaigns and each campaign's decision policy."
      />
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Products />
      </Suspense>
    </div>
  );
}

import type { Metadata } from "next";
import { Suspense } from "react";
import { ProductDetail } from "@/components/catalog/product-detail";
import { can } from "@/lib/permissions";
import { activeMembership, requireSession } from "@/lib/session";

export const metadata: Metadata = { title: "Product" };

async function Product({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const me = await requireSession();
  const role = activeMembership(me)?.role;
  return (
    <ProductDetail
      productId={id}
      canManage={can(role, "catalog.manage")}
      canViewAudit={can(role, "audit.view")}
    />
  );
}

export default function ProductPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  return (
    <div className="mx-auto w-full max-w-5xl">
      <Suspense
        fallback={<p className="text-sm text-muted-foreground">Loading…</p>}
      >
        <Product params={params} />
      </Suspense>
    </div>
  );
}

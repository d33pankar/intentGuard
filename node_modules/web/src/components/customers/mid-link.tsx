import Link from "next/link";
import { cn } from "@/lib/utils";

/** A customer's MID, which opens the customer's page. */
export function MidLink({
  mid,
  className,
}: {
  mid: string;
  className?: string;
}) {
  return (
    <Link
      className={cn("font-mono underline underline-offset-2", className)}
      href={`/customers/${mid}`}
    >
      {mid}
    </Link>
  );
}

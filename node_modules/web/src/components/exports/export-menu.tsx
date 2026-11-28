"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { DownloadIcon } from "lucide-react";
import { useId } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  downloadExport,
  EXPORT_FORMATS,
  type ExportFilters,
  type ExportFormat,
  type ExportKind,
  formatLabel,
} from "@/lib/exports";

/** One of several exports a menu offers, under its label: "All versions". */
export interface ExportVariant<Filters> {
  label: string;
  /** What this export adds to, or changes in, the panel's filters. */
  filters: Partial<Filters>;
}

export interface ExportMenuProps<Kind extends ExportKind> {
  kind: Kind;
  /** The panel's current filters, as the export endpoint takes them. */
  filters: ExportFilters[Kind];
  /** What the file holds, said at the top of the menu. */
  caption: string;
  /**
   * Several exports, each under its label with its own CSV and JSONL items.
   * Without them the menu offers the panel's filters as they are.
   */
  variants?: readonly ExportVariant<ExportFilters[Kind]>[];
}

/** What a menu item asks for: an export's filters, in a format. */
interface Choice<Filters> {
  filters: Filters;
  format: ExportFormat;
}

interface FormatItemsProps {
  onChoose: (format: ExportFormat) => void;
}

/** A CSV item and a JSONL item, each choosing its format. */
function FormatItems({ onChoose }: FormatItemsProps) {
  return EXPORT_FORMATS.map((format) => (
    <DropdownMenuItem key={format} onClick={() => onChoose(format)}>
      {formatLabel(format)}
    </DropdownMenuItem>
  ));
}

/**
 * A panel's Export button (ADR-0023): a menu of CSV and JSONL downloads of
 * what the panel lists, with its filters, shown only to `data.export`
 * holders. A download is a mutation, never a query: each one counts against
 * the export rate and is recorded in the audit trail, so nothing may fetch
 * it again on its own, and a refused one is not retried.
 */
export function ExportMenu<Kind extends ExportKind>({
  kind,
  filters,
  caption,
  variants,
}: ExportMenuProps<Kind>) {
  const queryClient = useQueryClient();
  const captionId = useId();
  const download = useMutation({
    mutationFn: ({ filters: chosen, format }: Choice<ExportFilters[Kind]>) =>
      downloadExport(kind, chosen, format),
    onSuccess: () => {
      invalidateAfter(queryClient, "exportDownloaded");
    },
  });
  const choose = (chosen: ExportFilters[Kind]) => (format: ExportFormat) =>
    download.mutate({ filters: chosen, format });

  return (
    <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1">
      {download.isError ? (
        <p role="alert" className="max-w-xs text-sm text-destructive">
          {download.error.message}
        </p>
      ) : null}
      <DropdownMenu>
        <DropdownMenuTrigger
          render={<Button variant="outline" />}
          disabled={download.isPending}
        >
          <DownloadIcon data-icon="inline-start" aria-hidden="true" />
          {download.isPending ? "Exporting…" : "Export"}
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="end"
          className="w-64"
          aria-describedby={captionId}
        >
          <p
            id={captionId}
            className="px-1.5 py-1 text-xs text-muted-foreground"
          >
            {caption}
          </p>
          <DropdownMenuSeparator />
          {variants ? (
            variants.map((variant) => (
              <DropdownMenuGroup key={variant.label}>
                <DropdownMenuLabel>{variant.label}</DropdownMenuLabel>
                <FormatItems
                  onChoose={choose({ ...filters, ...variant.filters })}
                />
              </DropdownMenuGroup>
            ))
          ) : (
            <FormatItems onChoose={choose(filters)} />
          )}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

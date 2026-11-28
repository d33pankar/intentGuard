import type * as Api from "@intentguard/api-client";
import type { Mock } from "vitest";

/*
 * The generated client as the model page's tests see it (ADR-0030): every
 * query keeps its real key, so `invalidateAfter` marks and refetches what
 * production would, while its answers come from the test's mocks. Use it in
 * a `vi.mock` factory:
 *
 *   vi.mock("@intentguard/api-client", async (importOriginal) => {
 *     const { withModelApi } = await import("@/test/model-api");
 *     return withModelApi(await importOriginal(), mocks);
 *   });
 */

export interface ModelApiMocks {
  model: Mock;
  models: Mock;
  campaigns: Mock;
  runs: Mock;
  promotions: Mock;
  history: Mock;
  promote: Mock;
  demote: Mock;
  /** The model's backfills (slice 4.11): a page; none when the test names none. */
  backfills?: Mock;
}

type Options<T extends (...args: never[]) => unknown> = Parameters<T>[0];

export function withModelApi(actual: typeof Api, mocks: ModelApiMocks) {
  return {
    ...actual,
    modelsGetOptions: (o: Options<typeof actual.modelsGetOptions>) => ({
      ...actual.modelsGetOptions(o),
      queryFn: () => mocks.model(o),
    }),
    modelsListOptions: (o?: Options<typeof actual.modelsListOptions>) => ({
      ...actual.modelsListOptions(o),
      queryFn: () => mocks.models(o),
    }),
    campaignsListOptions: (
      o?: Options<typeof actual.campaignsListOptions>,
    ) => ({
      ...actual.campaignsListOptions(o),
      queryFn: () => mocks.campaigns(o),
    }),
    experimentRunsListOptions: (
      o?: Options<typeof actual.experimentRunsListOptions>,
    ) => ({
      ...actual.experimentRunsListOptions(o),
      queryFn: () => mocks.runs(o),
    }),
    modelPromotionsListInfiniteOptions: (
      o: Options<typeof actual.modelPromotionsListInfiniteOptions>,
    ) => ({
      ...actual.modelPromotionsListInfiniteOptions(o),
      queryFn: ({ pageParam }: { pageParam: unknown }) =>
        mocks.promotions(pageParam),
    }),
    auditEventsListOptions: (
      o?: Options<typeof actual.auditEventsListOptions>,
    ) => ({
      ...actual.auditEventsListOptions(o),
      queryFn: () => mocks.history(o),
    }),
    backfillsListInfiniteOptions: (
      o: Options<typeof actual.backfillsListInfiniteOptions>,
    ) => ({
      ...actual.backfillsListInfiniteOptions(o),
      queryFn: async () =>
        (await mocks.backfills?.(o)) ?? {
          success: true,
          data: { items: [], next_cursor: null },
        },
    }),
    modelsPromoteMutation: () => ({
      mutationFn: (o: unknown) => mocks.promote(o),
    }),
    modelsDemoteMutation: () => ({
      mutationFn: (o: unknown) => mocks.demote(o),
    }),
  };
}

/** A promotion history page as `model_promotions_list` answers it. */
export function promotionPage(
  items: readonly Api.ModelPromotionOut[],
  next: string | null = null,
) {
  return { success: true, data: { items, next_cursor: next } };
}

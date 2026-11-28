"use client";

import {
  type ModelsGetResponse,
  type ModelVersionDetailOut,
  modelsGetQueryKey,
} from "@intentguard/api-client";
import { useQueryClient } from "@tanstack/react-query";
import { fieldMessages, problemCode } from "@/lib/api/errors";
import { invalidateAfter, type Write } from "@/lib/api/invalidate";

/**
 * The refusals the dialogs explain in full (`modelRefusal`), never field by
 * field. Each may mean the page was out of date (someone else promoted or
 * demoted the version, a campaign moved to it), so the model is read again.
 */
const EXPLAINED = new Set([
  "model_not_candidate",
  "model_not_evaluated",
  "model_name_active",
  "artifact_mismatch",
  "model_in_use",
  "model_not_active",
  "not_found",
]);

/** The fields of a promotion or a demotion the API may name in a 422. */
export type ActionField = "reason" | "evidence_run_ids";

/**
 * What a promotion and a demotion share once the API answers (ADR-0030):
 *
 * - An answer is the model's new detail: its page shows it at once, and
 *   what the change leaves stale on other screens is marked (`write`).
 * - A refusal the screen explains (a 409, or a 404 for a version that is
 *   not the organization's) means the page was out of date: the same
 *   queries are marked stale, so the page reads the model again.
 * - A 422 that names a field of the form goes to that field.
 */
export function useModelAction(modelId: string, write: Write) {
  const queryClient = useQueryClient();
  const detailKey = modelsGetQueryKey({ path: { model_id: modelId } });
  return {
    answered: (data: { data?: ModelVersionDetailOut | null }) => {
      if (data.data) {
        queryClient.setQueryData<ModelsGetResponse>(detailKey, (cached) => ({
          ...cached,
          success: true,
          data: data.data,
        }));
      }
      void invalidateAfter(queryClient, write);
    },
    /** The form's fields the refusal names, when it is a 422 about them. */
    refused: (
      error: unknown,
      fields: readonly ActionField[],
    ): Partial<Record<ActionField, string>> => {
      const code = problemCode(error);
      if (code !== null && EXPLAINED.has(code)) {
        void invalidateAfter(queryClient, write);
        return {};
      }
      const messages = fieldMessages(error);
      return Object.fromEntries(
        fields
          .filter((name) => messages[name])
          .map((name) => [name, messages[name]]),
      );
    },
  };
}

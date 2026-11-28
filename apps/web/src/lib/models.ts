import type {
  CampaignOut,
  ExperimentRunOut,
  ModelVersionOut,
} from "@intentguard/api-client";
import { z } from "zod";
import { problemCode, problemMessage } from "@/lib/api/errors";
import { campaignLabel, labelOf } from "@/lib/format";

/*
 * The model registry's vocabulary (ADR-0030): a model version's status,
 * family and promotion history, the reason a promotion or a demotion takes,
 * and what each refusal of one means.
 */

/** The models page and the pages under it. */
export const MODELS_HREF = "/models";

export function modelHref(modelId: string): string {
  return `${MODELS_HREF}/${encodeURIComponent(modelId)}`;
}

const STATUS_LABELS: Readonly<Record<string, string>> = {
  candidate: "Candidate",
  active: "Active",
  disabled: "Disabled",
};

/** A version's status: a candidate never decides, an active one may, a disabled one never again until enabled. */
export function modelStatusLabel(status: string): string {
  return labelOf(STATUS_LABELS, status);
}

const FAMILY_LABELS: Readonly<Record<string, string>> = {
  baseline: "Baseline",
  zeroshot: "Zero-shot NLI",
  tfidf: "TF-IDF",
  onnx_classifier: "ONNX classifier",
  llm: "LLM",
};

/** Which code builds the version's scorer. */
export function familyLabel(family: string): string {
  return labelOf(FAMILY_LABELS, family);
}

/** The families whose scorer is this build's own code, with no bundle: the built-ins. */
const BUILTIN_FAMILIES: ReadonlySet<string> = new Set(["baseline", "zeroshot"]);

/**
 * Who a version belongs to (ADR-0030, ADR-0031): the organization's own; a
 * built-in this build ships; or the project's trained model, registered
 * from a bundle by `manage.py train --register` (a thesis model), which
 * every organization reads and none promotes here.
 */
export type ModelOwner = "organization" | "builtin" | "project";

export function modelOwner(
  model: Pick<ModelVersionOut, "owned" | "family">,
): ModelOwner {
  if (model.owned) {
    return "organization";
  }
  return BUILTIN_FAMILIES.has(model.family) ? "builtin" : "project";
}

const OWNER_LABELS: Readonly<Record<ModelOwner, string>> = {
  organization: "Your organization",
  builtin: "Built-in",
  project: "The project (trained)",
};

export function modelOwnerLabel(
  model: Pick<ModelVersionOut, "owned" | "family">,
): string {
  return OWNER_LABELS[modelOwner(model)];
}

const ACTION_LABELS: Readonly<Record<string, string>> = {
  promote: "Promoted",
  demote: "Demoted",
  disable: "Disabled",
  enable: "Enabled",
};

/** A row of a version's promotion history, as what happened to it. */
export function promotionActionLabel(action: string): string {
  return labelOf(ACTION_LABELS, action);
}

/** A version as people tell it apart: its name, then its version. */
export function modelName({
  name,
  version,
}: Pick<ModelVersionOut, "name" | "version">): string {
  return `${name} ${version}`;
}

/** A version as a select offers it: its label, then its name and version. */
export function modelOptionLabel(
  model: Pick<ModelVersionOut, "label" | "name" | "version">,
): string {
  return `${model.label || model.name} (${modelName(model)})`;
}

/** The versions a request or a policy may name: active ones only, never a candidate. */
export function activeModels<T extends Pick<ModelVersionOut, "status">>(
  models: readonly T[],
): T[] {
  return models.filter((model) => model.status === "active");
}

/** The model that scores when nothing names one. */
export function defaultModel<
  T extends Pick<ModelVersionOut, "status" | "is_default">,
>(models: readonly T[]): T | undefined {
  return activeModels(models).find((model) => model.is_default);
}

/**
 * Which model scores a campaign's calls that name none (ADR-0030): the one
 * its current policy version names, else the default model.
 */
export function campaignModelText(
  campaign: Pick<CampaignOut, "model_version" | "name" | "product_name">,
  models: readonly ModelVersionOut[],
): string {
  if (campaign.model_version) {
    return `${campaignLabel(campaign)} scores with ${modelName(campaign.model_version)}.`;
  }
  const fallback = defaultModel(models);
  return fallback
    ? `${campaignLabel(campaign)} scores with the default model, ${modelOptionLabel(fallback)}.`
    : `${campaignLabel(campaign)} scores with the default model.`;
}

/** A reason staff give for a promotion or a demotion: the API's bounds, trimmed. */
export const REASON_MIN = 10;
export const REASON_MAX = 500;

export const reasonSchema = z
  .string()
  .trim()
  .min(REASON_MIN, `A reason is at least ${REASON_MIN} characters`)
  .max(REASON_MAX, `A reason is at most ${REASON_MAX} characters`);

/** At most this many runs a promotion names as its evidence. */
export const MAX_EVIDENCE = 20;

const FIGURE = new Intl.NumberFormat("en", { maximumFractionDigits: 3 });

/** A run as an evidence choice reads it: its name, split, size and headline figures. */
export function runLabel(
  run: Pick<
    ExperimentRunOut,
    "name" | "split" | "n" | "accuracy" | "macro_f1" | "created_at"
  >,
): string {
  const parts = [run.name, run.split];
  if (run.n !== null) {
    parts.push(`n=${run.n}`);
  }
  if (run.accuracy !== null) {
    parts.push(`accuracy ${FIGURE.format(run.accuracy)}`);
  }
  if (run.macro_f1 !== null) {
    parts.push(`macro F1 ${FIGURE.format(run.macro_f1)}`);
  }
  return parts.join(" · ");
}

/** A short form of an id, for a run the reader may not open. */
export function shortId(id: string): string {
  return id.slice(0, 8);
}

/**
 * The separator before the item at `index` of `count` in a sentence's list:
 * nothing first, "and" before the last, commas between the rest.
 */
export function listSeparator(index: number, count: number): string {
  if (index === 0) {
    return "";
  }
  return index === count - 1 ? " and " : ", ";
}

/** The campaigns a refusal names, as a sentence's list: "A, B and C". */
export function campaignList(campaigns: readonly CampaignOut[]): string {
  return campaigns
    .map((c, i) => `${listSeparator(i, campaigns.length)}${campaignLabel(c)}`)
    .join("");
}

/**
 * The organization's other version of `model`'s name that is active, if the
 * models list shows one: a promotion of `model` waits until it is demoted.
 */
export function activeSibling<
  T extends Pick<ModelVersionOut, "id" | "name" | "status" | "owned">,
>(
  models: readonly T[],
  model: Pick<ModelVersionOut, "id" | "name">,
): T | undefined {
  return models.find(
    (other) =>
      other.owned &&
      other.name === model.name &&
      other.status === "active" &&
      other.id !== model.id,
  );
}

/**
 * Why a promotion or a demotion was refused, in the screen's words. Every
 * 409 the API documents is explained with what to do next; anything else
 * says the API's own message.
 *
 * - `model_in_use` names the campaigns whose current policy version names
 *   the model (`inUse`), when they are known.
 * - `model_name_active` names the version of the same name that is active
 *   (`activeVersion`), when the models list shows it.
 */
export function modelRefusal(
  error: unknown,
  {
    inUse = [],
    activeVersion,
  }: {
    inUse?: readonly CampaignOut[];
    activeVersion?: Pick<ModelVersionOut, "name" | "version">;
  } = {},
): string {
  switch (problemCode(error)) {
    case "model_not_candidate":
      return "Only a candidate is promoted, and this version is not one any more: someone promoted it, or an operator disabled it. The page shows its status now.";
    case "model_not_evaluated":
      return "A promotion needs a measurement: choose at least one recorded val or test run that evaluated this model version.";
    case "model_name_active":
      return activeVersion
        ? `Another version of this model, ${modelName(activeVersion)}, is active. Demote that version first: an organization has one active version of a name.`
        : "Another version of this model is active. Demote that version first: an organization has one active version of a name.";
    case "artifact_mismatch":
      return "The stored bundle is missing or no longer matches this version's checksum, so it cannot be promoted. Register the bundle again under a new version, or ask an operator to restore the stored one.";
    case "model_in_use":
      return inUse.length > 0
        ? `${campaignList(inUse)} still ${inUse.length === 1 ? "scores" : "score"} with this model. Give ${inUse.length === 1 ? "that campaign" : "each of them"} a new policy version with another model, then demote it.`
        : "A campaign's current policy version still names this model. Give the campaign a new policy version with another model, then demote it.";
    case "model_not_active":
      return "Only an active version is demoted, and this one is not active any more: someone demoted it, or an operator disabled it. The page shows its status now.";
    case "not_found":
      return "This version is not one of your organization's: a built-in model is never promoted or demoted.";
    default:
      return problemMessage(error);
  }
}

/** A size in bytes as people read it. */
export function formatBytes(size: number | null): string {
  if (size === null) {
    return "—";
  }
  const units = ["bytes", "KiB", "MiB", "GiB"];
  let value = size;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return unit === 0
    ? `${size.toLocaleString("en")} bytes`
    : `${value.toFixed(1)} ${units[unit]}`;
}

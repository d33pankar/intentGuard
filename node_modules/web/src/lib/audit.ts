import type {
  ActorKind,
  AuditAction,
  AuditEventOut,
} from "@intentguard/api-client";
import {
  DATASETS_HREF,
  itemHref,
  taskHref,
  versionHref,
} from "@/lib/datasets/routes";
import { titleCase } from "@/lib/format";
import { LLM_PROVIDERS_HREF } from "@/lib/llm";
import { conflictHref, queueItemHref } from "@/lib/reviews";
import { comparisonHref } from "@/lib/shadow";

/**
 * The audit trail as the screens show it (ADR-0016). The API is the
 * authority: actions come from its catalogue (`domain/audit.py`), subject
 * types and labels from the services that record events.
 */

/** Every action the trail records, in the catalogue's order. */
export const AUDIT_ACTIONS = [
  "org.created",
  "org.updated",
  "member.added",
  "member.role_changed",
  "member.removed",
  "invitation.created",
  "invitation.revoked",
  "invitation.accepted",
  "api_key.created",
  "api_key.revoked",
  "product.created",
  "product.updated",
  "campaign.created",
  "campaign.updated",
  "policy.version_created",
  "customer.created",
  "customer.updated",
  "identifier.added",
  "identity_conflict.recorded",
  "communication.ingested",
  "review.assigned",
  "review.unassigned",
  "review.recorded",
  "decision.overridden",
  // A member who manages the catalogue decided a window again with the current
  // policy and the stored scores (slice 4.8, ADR-0035).
  "decision.recomputed",
  "contact_attempts.recorded",
  "identity_conflict.resolved",
  "identity_conflict.auto_resolved",
  "customer.merged",
  "export.downloaded",
  // The system's purge of expired transcript text, one per batch, on the organization (ADR-0024).
  "retention.purged",
  // Batches of communications (ADR-0025): created, added to and finalized by their
  // creator; completed or expired by the system; cancelled, or their failures
  // retried, by an ingest holder.
  "batch.created",
  "batch.records_added",
  "batch.finalized",
  "batch.completed",
  "batch.expired",
  "batch.cancelled",
  "batch.retried",
  // An operator's new try at every communication whose scoring failed, one per
  // organization, by the system (`retry_failed_scoring`, ADR-0026).
  "scoring.retried",
  // An owner's or admin's "Scan now" on the organization's inbox (ADR-0027).
  "inbox.scan_requested",
  // Annotation and dataset versions (ADR-0029): a dataset and its versions, a
  // task created and closed, a reading recorded (never its label before the item
  // has two) and a dispute settled.
  "dataset.created",
  "dataset_version.created",
  "annotation_task.created",
  "annotation_task.closed",
  // A case added to a case task by a research manager (slice 4.9): ids, the window
  // and the count of its texts, never a text.
  "annotation_item.created",
  "annotation.recorded",
  "annotation.adjudicated",
  // Model versions (ADR-0030): a candidate registered (from the command line), promoted
  // to active and demoted by an owner or an admin, disabled and enabled by an operator,
  // and calibrated by a `calibrate` run (ADR-0031).
  "model.registered",
  "model.promoted",
  "model.demoted",
  "model.disabled",
  "model.enabled",
  "model.calibrated",
  // Shadow models (ADR-0032): a researcher, an owner or an admin starts a model scoring
  // a sample of a campaign's calls beside the one that decides, and stops it.
  "shadow.started",
  "shadow.stopped",
  // LLM providers (ADR-0036): an owner or an admin adds, tests and revokes a credential;
  // an owner grants and revokes consent to send text to a host. Ids, the provider and
  // the host only: never the secret, its prefix or the label.
  "llm_credential.created",
  "llm_credential.revoked",
  "llm_credential.tested",
  "egress_consent.granted",
  "egress_consent.revoked",
  // A past period set to be scored as shadow rows, and stopped (slice 4.11): ids, the
  // range, the mode and the counts; never a communication's text.
  "backfill.started",
  "backfill.cancelled",
] as const satisfies readonly AuditAction[];

/** What an event can be about. */
export const SUBJECT_TYPES = [
  { value: "organization", label: "Organization" },
  { value: "membership", label: "Member" },
  { value: "invitation", label: "Invitation" },
  { value: "api_key", label: "API key" },
  { value: "product", label: "Product" },
  { value: "campaign", label: "Campaign" },
  { value: "policy", label: "Policy" },
  { value: "customer", label: "Customer" },
  { value: "identity_conflict", label: "Identity conflict" },
  { value: "communication", label: "Communication" },
  { value: "review", label: "Review" },
  { value: "review_assignment", label: "Review assignment" },
  // A decision version a recompute wrote, labelled with its customer's MID (slice 4.8).
  { value: "decision", label: "Decision" },
  // One file import or JSON request that recorded contact attempts.
  { value: "contact_import", label: "Contact import" },
  // One download of decisions, status or attempts, labelled with its kind (ADR-0023).
  { value: "export", label: "Export" },
  // A batch of communications, labelled with its format (ADR-0025).
  { value: "batch", label: "Batch" },
  // Annotation (ADR-0029): tasks and their readings, labelled with the task's name;
  // datasets and their versions, labelled with the dataset's name.
  { value: "annotation_task", label: "Annotation task" },
  // A case item of a case task, labelled with the task's name (slice 4.9).
  { value: "annotation_item", label: "Annotation item" },
  { value: "annotation", label: "Annotation" },
  { value: "adjudication", label: "Adjudication" },
  { value: "dataset", label: "Dataset" },
  { value: "dataset_version", label: "Dataset version" },
  // A model version, labelled with its name and version (ADR-0030).
  { value: "model_version", label: "Model version" },
  // A campaign's shadow rule, labelled with the shadowed model's name and version (ADR-0032).
  { value: "shadow_rule", label: "Shadow rule" },
  // An LLM provider credential, and a host's consent, both labelled with the host (ADR-0036).
  { value: "llm_credential", label: "LLM credential" },
  { value: "egress_consent", label: "Egress consent" },
  // A past period scored as shadow rows, labelled with the model's name and version (slice 4.11).
  { value: "backfill", label: "Backfill" },
] as const;

export type SubjectType = (typeof SUBJECT_TYPES)[number]["value"];

export function subjectTypeLabel(subjectType: string): string {
  return (
    SUBJECT_TYPES.find((s) => s.value === subjectType)?.label ??
    titleCase(subjectType)
  );
}

const ACTOR_KINDS: Record<ActorKind, string> = {
  member: "Member",
  api_key: "API key",
  system: "System",
};

/**
 * The system's own actors, as the trail names them: the parts of IntentGuard
 * that act without a member or a key behind them.
 */
const SYSTEM_ACTORS: Readonly<Record<string, string>> = {
  bootstrap: "Setup",
  batches: "Batches",
  discovery: "Inbox",
  retention: "Retention",
  retry_failed_scoring: "Scoring retry",
  // An operator's commands on the model registry (ADR-0030).
  model_import: "Model import",
  model_status: "Model status",
};

/**
 * Who acted: a member's or a key's name as recorded, and one of the system's
 * own actors by what it does ("Inbox" for discovery, ADR-0027).
 */
export function actorName(
  event: Pick<AuditEventOut, "actor_kind" | "actor_display">,
): string {
  if (
    event.actor_kind === "system" &&
    Object.hasOwn(SYSTEM_ACTORS, event.actor_display)
  ) {
    return SYSTEM_ACTORS[event.actor_display];
  }
  return event.actor_display || "—";
}

/** The member's role when they acted, else the kind of actor: an API key or the system. */
export function actorDetail(
  event: Pick<AuditEventOut, "actor_kind" | "actor_role">,
): string {
  if (event.actor_role) {
    return event.actor_role;
  }
  const kinds: Partial<Record<string, string>> = ACTOR_KINDS;
  return kinds[event.actor_kind] ?? titleCase(event.actor_kind);
}

function pathTo(section: string, id: string | null | undefined): string | null {
  return id ? `/${section}/${encodeURIComponent(id)}` : null;
}

/** A string the event's context holds under `key`, or null. */
function contextId(
  context: Readonly<Record<string, unknown>>,
  key: string,
): string | null {
  const value = context[key];
  return typeof value === "string" ? value : null;
}

/** An identity conflict's page, or null without its id. */
function conflictPath(id: string | null | undefined): string | null {
  return id ? conflictHref(id) : null;
}

/** The page of the item an annotation or an adjudication is about, from its event's context. */
function annotationItemPath(
  context: Readonly<Record<string, unknown>>,
): string | null {
  const task = contextId(context, "task_id");
  const item = contextId(context, "item_id");
  return task && item ? itemHref(task, item) : null;
}

/**
 * The page that shows an event's subject, or null when it has none. Customer
 * pages are addressed by MID, which customer events carry as their label; a
 * policy version is shown on its campaign's page; an identity conflict on its
 * own page; a review on the page of the communication behind the decision
 * it reviewed, or of the conflict it resolved (ADR-0022); a batch on its
 * own page (ADR-0025); an annotation task, and a dataset version, on their
 * own pages, an annotation, an adjudication or a case item (slice 4.9) on
 * its item's page, and a
 * dataset, which has no page of its own, on the datasets page that lists it
 * with its versions (ADR-0029); a model version on its own page (ADR-0030);
 * a shadow rule on its campaign's page, which lists the campaign's shadow
 * models (ADR-0032); a decision version on its review page, which shows
 * any version (slice 4.8); an LLM credential and a host's consent on the
 * LLM providers settings, which list both (ADR-0036); a backfill on its
 * model's comparison, over its campaign and style, where its shadow rows
 * show (slice 4.11).
 */
export function subjectHref(
  event: Pick<
    AuditEventOut,
    "subject_type" | "subject_id" | "subject_label" | "context"
  >,
): string | null {
  switch (event.subject_type) {
    case "product":
      return pathTo("products", event.subject_id);
    case "campaign":
      return pathTo("campaigns", event.subject_id);
    case "communication":
      return pathTo("communications", event.subject_id);
    case "batch":
      return pathTo("batches", event.subject_id);
    case "customer":
      return pathTo("customers", event.subject_label);
    case "policy":
    case "shadow_rule":
      return pathTo("campaigns", contextId(event.context, "campaign_id"));
    case "identity_conflict":
      return conflictPath(event.subject_id);
    case "review":
      return (
        pathTo(
          "communications",
          contextId(event.context, "communication_id"),
        ) ?? conflictPath(contextId(event.context, "conflict_id"))
      );
    case "annotation_task":
      return event.subject_id ? taskHref(event.subject_id) : null;
    case "annotation":
    case "adjudication":
      return annotationItemPath(event.context);
    case "annotation_item": {
      const task = contextId(event.context, "task_id");
      return task && event.subject_id ? itemHref(task, event.subject_id) : null;
    }
    case "dataset":
      return DATASETS_HREF;
    case "dataset_version":
      return event.subject_id ? versionHref(event.subject_id) : null;
    case "model_version":
      return pathTo("models", event.subject_id);
    case "decision":
      return event.subject_id ? queueItemHref(event.subject_id, null) : null;
    case "llm_credential":
    case "egress_consent":
      return LLM_PROVIDERS_HREF;
    case "backfill": {
      const model = contextId(event.context, "model_version_id");
      const campaign = contextId(event.context, "campaign_id");
      return model && campaign
        ? comparisonHref(model, {
            campaignId: campaign,
            style: contextId(event.context, "prompt_style") ?? "",
          })
        : null;
    }
    default:
      return null;
  }
}

/** One field of an event's change set: its two values, or only that it changed. */
export type FieldChange =
  | { field: string; kind: "values"; before: unknown; after: unknown }
  | { field: string; kind: "changed" };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * An event's `changes`, by field name. Personal data (a customer's name or
 * address) is recorded as `{changed: true}` and shown without values; so is
 * any entry that is not a before/after pair, whatever else it holds.
 */
export function fieldChanges(
  changes: Readonly<Record<string, unknown>>,
): FieldChange[] {
  return Object.entries(changes)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([field, change]): FieldChange => {
      if (
        isRecord(change) &&
        change.changed !== true &&
        ("before" in change || "after" in change)
      ) {
        return {
          field,
          kind: "values",
          before: change.before,
          after: change.after,
        };
      }
      return { field, kind: "changed" };
    });
}

/** A recorded value as text: "—" when there is none, JSON for lists and objects. */
export function formatChangeValue(value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

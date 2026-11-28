import type { AuditAction, AuditEventOut } from "@intentguard/api-client";
import { describe, expect, expectTypeOf, it } from "vitest";
import {
  AUDIT_ACTIONS,
  actorDetail,
  actorName,
  fieldChanges,
  formatChangeValue,
  SUBJECT_TYPES,
  subjectHref,
  subjectTypeLabel,
} from "./audit";

function event(fields: Partial<AuditEventOut>): AuditEventOut {
  return {
    id: "e1",
    created_at: "2026-11-01T10:00:00Z",
    action: "product.created",
    subject_type: "product",
    subject_id: "p1",
    subject_label: "gold-card",
    actor_kind: "member",
    actor_user_id: "u1",
    actor_api_key_id: null,
    actor_display: "owner@lab.test",
    actor_role: "owner",
    changes: {},
    context: {},
    request_id: "",
    ...fields,
  };
}

describe("AUDIT_ACTIONS", () => {
  it("lists every action of the generated catalogue, once", () => {
    // Checked by tsc: an action the client knows and the list misses fails the build.
    expectTypeOf<
      Exclude<AuditAction, (typeof AUDIT_ACTIONS)[number]>
    >().toBeNever();
    expect(new Set(AUDIT_ACTIONS).size).toBe(AUDIT_ACTIONS.length);
  });

  it("ends with the model registry's actions, the shadow models', the LLM providers', then the backfills', the catalogue's newest", () => {
    expect(AUDIT_ACTIONS.slice(-15)).toEqual([
      "model.registered",
      "model.promoted",
      "model.demoted",
      "model.disabled",
      "model.enabled",
      "model.calibrated",
      "shadow.started",
      "shadow.stopped",
      "llm_credential.created",
      "llm_credential.revoked",
      "llm_credential.tested",
      "egress_consent.granted",
      "egress_consent.revoked",
      "backfill.started",
      "backfill.cancelled",
    ]);
  });
});

describe("a backfill's events (slice 4.11)", () => {
  const context = {
    model_version_id: "m9",
    campaign_id: "c1",
    mode: "jobs",
    prompt_style: "",
    range_from: "2026-10-24T00:00:00+00:00",
    range_to: "2026-11-23T00:00:00+00:00",
    limit: 100,
    total: 3,
    done: 0,
    failed: 0,
  };

  it.each([
    "backfill.started",
    "backfill.cancelled",
  ] as const)("names %s's subject and links it to the model's comparison over its campaign", (action) => {
    const recorded = event({
      action,
      subject_type: "backfill",
      subject_id: "b1",
      subject_label: "demo-llm v1",
      context,
    });
    expect(AUDIT_ACTIONS).toContain(action);
    expect(subjectTypeLabel("backfill")).toBe("Backfill");
    expect(SUBJECT_TYPES.map((s) => s.value)).toContain("backfill");
    expect(subjectHref(recorded)).toBe("/models/m9?tab=comparison&campaign=c1");
  });

  it("carries the prompt style to the comparison, and links nothing without a model and a campaign", () => {
    const styled = event({
      subject_type: "backfill",
      subject_id: "b1",
      context: { ...context, prompt_style: "literal" },
    });
    expect(subjectHref(styled)).toBe(
      "/models/m9?tab=comparison&campaign=c1&style=literal",
    );
    expect(
      subjectHref(
        event({ subject_type: "backfill", subject_id: "b1", context: {} }),
      ),
    ).toBeNull();
  });
});

describe("the LLM providers' events (ADR-0036)", () => {
  it.each([
    ["llm_credential.created", "llm_credential", "LLM credential"],
    ["llm_credential.revoked", "llm_credential", "LLM credential"],
    ["llm_credential.tested", "llm_credential", "LLM credential"],
    ["egress_consent.granted", "egress_consent", "Egress consent"],
    ["egress_consent.revoked", "egress_consent", "Egress consent"],
  ] as const)("names %s's subject and links it to the LLM providers settings", (action, subjectType, label) => {
    const recorded = event({
      action,
      subject_type: subjectType,
      subject_id: "x1",
      subject_label: "llm-stub:8090",
      context: { provider: "openai_compatible", host: "llm-stub:8090" },
    });
    expect(AUDIT_ACTIONS).toContain(action);
    expect(subjectTypeLabel(subjectType)).toBe(label);
    expect(SUBJECT_TYPES.map((s) => s.value)).toContain(subjectType);
    expect(subjectHref(recorded)).toBe("/settings/llm-providers");
  });
});

describe("a recompute's event (slice 4.8)", () => {
  it("names the subject a decision and links it to the version's review page", () => {
    const recomputed = event({
      action: "decision.recomputed",
      subject_type: "decision",
      subject_id: "d9",
      subject_label: "MID-000001",
      context: { decision_id: "d8", resulting_decision_id: "d9" },
    });
    expect(AUDIT_ACTIONS).toContain("decision.recomputed");
    expect(subjectTypeLabel("decision")).toBe("Decision");
    expect(SUBJECT_TYPES.map((s) => s.value)).toContain("decision");
    expect(subjectHref(recomputed)).toBe("/review/decisions/d9");
  });
});

describe("a shadow rule's events (ADR-0032)", () => {
  const started = event({
    action: "shadow.started",
    subject_type: "shadow_rule",
    subject_id: "s1",
    subject_label: "demo-tfidf wts-train-1",
    context: {
      campaign_id: "c1",
      model_version_id: "m9",
      prompt_style: "",
      sample_percent: 50,
    },
  });

  it("names the subject a shadow rule and links it to its campaign's page", () => {
    expect(subjectTypeLabel("shadow_rule")).toBe("Shadow rule");
    expect(SUBJECT_TYPES.map((s) => s.value)).toContain("shadow_rule");
    expect(subjectHref(started)).toBe("/campaigns/c1");
  });

  it("shows a stop as the change it is, and links it to the campaign too", () => {
    const stopped = event({
      ...started,
      action: "shadow.stopped",
      changes: { enabled: { before: true, after: false } },
      context: { campaign_id: "c1", model_version_id: "m9", prompt_style: "" },
    });
    expect(subjectHref(stopped)).toBe("/campaigns/c1");
    expect(fieldChanges(stopped.changes)).toEqual([
      { field: "enabled", kind: "values", before: true, after: false },
    ]);
  });

  it("gives no link without the campaign's id", () => {
    expect(subjectHref({ ...started, context: {} })).toBeNull();
  });
});

describe("a model version's events", () => {
  const promotedEvent = event({
    action: "model.promoted",
    subject_type: "model_version",
    subject_id: "m1",
    subject_label: "acme-tfidf v1",
    changes: { status: { before: "candidate", after: "active" } },
    context: { promotion_id: "p1", evidence_run_ids: ["r1"] },
  });

  it("links to the model's page and shows the status it changed", () => {
    expect(subjectTypeLabel("model_version")).toBe("Model version");
    expect(subjectHref(promotedEvent)).toBe("/models/m1");
    expect(fieldChanges(promotedEvent.changes)).toEqual([
      { field: "status", kind: "values", before: "candidate", after: "active" },
    ]);
  });

  it("names an operator's command by what it does", () => {
    const disabled = event({
      action: "model.disabled",
      subject_type: "model_version",
      subject_id: "m1",
      actor_kind: "system",
      actor_user_id: null,
      actor_display: "model_status",
      actor_role: "",
    });
    expect(actorName(disabled)).toBe("Model status");
    expect(actorName({ ...disabled, actor_display: "model_import" })).toBe(
      "Model import",
    );
  });
});

describe("a retention purge", () => {
  // One event per batch the purge emptied, recorded by the system on the organization.
  const purge = event({
    action: "retention.purged",
    subject_type: "organization",
    subject_id: "o1",
    subject_label: "lab",
    actor_kind: "system",
    actor_user_id: null,
    actor_display: "retention",
    actor_role: "",
    context: {
      kind: "communications",
      count: 3,
      cutoff: "2026-08-03T03:30:00+00:00",
      retention_days: 90,
    },
  });

  it("is about the organization, which has no page to link", () => {
    expect(subjectTypeLabel(purge.subject_type)).toBe("Organization");
    expect(subjectHref(purge)).toBeNull();
  });

  it("names the system as its actor", () => {
    expect(actorDetail(purge)).toBe("System");
  });
});

describe("a retry of failed scoring", () => {
  // An operator's command, recorded by the system on each organization it touched.
  const retry = event({
    action: "scoring.retried",
    subject_type: "organization",
    subject_id: "o1",
    subject_label: "",
    actor_kind: "system",
    actor_user_id: null,
    actor_display: "retry_failed_scoring",
    actor_role: "",
    context: { communications: 4 },
  });

  it("is about the organization, which has no page to link, and names the system", () => {
    expect(subjectTypeLabel(retry.subject_type)).toBe("Organization");
    expect(subjectHref(retry)).toBeNull();
    expect(actorDetail(retry)).toBe("System");
  });
});

describe("the inbox", () => {
  // "Scan now", by an owner or admin, on the organization.
  const scan = event({
    action: "inbox.scan_requested",
    subject_type: "organization",
    subject_id: "o1",
    subject_label: "lab",
    context: { queued: true },
  });

  it("records a scan request on the organization, which has no page to link", () => {
    expect(subjectTypeLabel(scan.subject_type)).toBe("Organization");
    expect(subjectHref(scan)).toBeNull();
    expect(actorDetail(scan)).toBe("owner");
  });

  it("shows turning the inbox on as the change it is", () => {
    const update = event({
      action: "org.updated",
      subject_type: "organization",
      changes: { inbox_enabled: { before: false, after: true } },
    });
    expect(fieldChanges(update.changes)).toEqual([
      { field: "inbox_enabled", kind: "values", before: false, after: true },
    ]);
    expect(formatChangeValue(true)).toBe("true");
  });

  it("names discovery, which acts as the system, by what it does", () => {
    const completed = event({
      action: "batch.created",
      subject_type: "batch",
      actor_kind: "system",
      actor_user_id: null,
      actor_display: "discovery",
      actor_role: "",
    });
    expect(actorName(completed)).toBe("Inbox");
    expect(actorDetail(completed)).toBe("System");
  });
});

describe("actorName", () => {
  it.each([
    ["bootstrap", "Setup"],
    ["batches", "Batches"],
    ["discovery", "Inbox"],
    ["retention", "Retention"],
    ["retry_failed_scoring", "Scoring retry"],
  ])("names the system's %s as %s", (display, name) => {
    expect(
      actorName(event({ actor_kind: "system", actor_display: display })),
    ).toBe(name);
  });

  it("keeps a member's or a key's name, and a system actor it does not know, as recorded", () => {
    expect(actorName(event({ actor_display: "owner@lab.test" }))).toBe(
      "owner@lab.test",
    );
    // A member could be called "discovery": only the system's is renamed.
    expect(actorName(event({ actor_display: "discovery" }))).toBe("discovery");
    expect(
      actorName(event({ actor_kind: "system", actor_display: "sweeper" })),
    ).toBe("sweeper");
    expect(actorName(event({ actor_display: "" }))).toBe("—");
  });
});

describe("subjectHref", () => {
  it.each([
    { subject_type: "product", subject_id: "p1", href: "/products/p1" },
    { subject_type: "campaign", subject_id: "c1", href: "/campaigns/c1" },
    {
      subject_type: "communication",
      subject_id: "k1",
      href: "/communications/k1",
    },
    { subject_type: "batch", subject_id: "b1", href: "/batches/b1" },
  ])("links a $subject_type to its page by id", ({ href, ...subject }) => {
    expect(subjectHref(event(subject))).toBe(href);
  });

  it("links every event of a batch's life to its page, the system's included", () => {
    // Created, added to and finalized by its creator; completed or expired by
    // the system; cancelled by an ingest holder. Labelled with its format only.
    for (const [action, actor_kind] of [
      ["batch.created", "member"],
      ["batch.records_added", "api_key"],
      ["batch.finalized", "api_key"],
      ["batch.completed", "system"],
      ["batch.expired", "system"],
      ["batch.cancelled", "member"],
      ["batch.retried", "member"],
    ]) {
      const batch = event({
        action,
        actor_kind,
        subject_type: "batch",
        subject_id: "b1",
        subject_label: "jsonl",
      });
      expect(subjectHref(batch)).toBe("/batches/b1");
    }
    expect(
      subjectHref(event({ subject_type: "batch", subject_id: null })),
    ).toBeNull();
  });

  it("links an annotation task and a dataset version to their pages (ADR-0029)", () => {
    const task = event({
      action: "annotation_task.closed",
      subject_type: "annotation_task",
      subject_id: "t1",
      subject_label: "November calls",
    });
    expect(subjectHref(task)).toBe("/datasets/tasks/t1");
    const version = event({
      action: "dataset_version.created",
      subject_type: "dataset_version",
      subject_id: "v1",
      subject_label: "intent-calls v1",
    });
    expect(subjectHref(version)).toBe("/datasets/versions/v1");
    expect(
      subjectHref(event({ subject_type: "annotation_task", subject_id: null })),
    ).toBeNull();
  });

  it("links a reading and an adjudication to their item's page, never naming the label", () => {
    // `annotation.recorded` carries no label: owners and admins may be annotating too.
    for (const [action, subject_type] of [
      ["annotation.recorded", "annotation"],
      ["annotation.adjudicated", "adjudication"],
    ]) {
      const reading = event({
        action,
        subject_type,
        subject_id: "a1",
        subject_label: "November calls",
        context: { task_id: "t1", item_id: "i1", communication_id: "k1" },
      });
      expect(subjectHref(reading)).toBe("/datasets/tasks/t1/items/i1");
    }
    expect(
      subjectHref(
        event({ subject_type: "annotation", context: { task_id: "t1" } }),
      ),
    ).toBeNull();
  });

  it("links a case added to a case task to its item's page (slice 4.9)", () => {
    const added = event({
      action: "annotation_item.created",
      subject_type: "annotation_item",
      subject_id: "ci1",
      subject_label: "October cases",
      context: { task_id: "t-case", kind: "case", window_id: "2026-10" },
    });
    expect(subjectHref(added)).toBe("/datasets/tasks/t-case/items/ci1");
    expect(subjectTypeLabel("annotation_item")).toBe("Annotation item");
    expect(
      subjectHref(
        event({ subject_type: "annotation_item", subject_id: "ci1" }),
      ),
    ).toBeNull();
  });

  it("links a dataset, which has no page of its own, to the datasets page", () => {
    const dataset = event({
      action: "dataset.created",
      subject_type: "dataset",
      subject_id: "ds1",
      subject_label: "intent-calls",
    });
    expect(subjectTypeLabel(dataset.subject_type)).toBe("Dataset");
    expect(subjectHref(dataset)).toBe("/datasets");
  });

  it("links a customer to its page by MID, the label customer events carry", () => {
    const customer = event({
      subject_type: "customer",
      subject_id: "u1",
      subject_label: "MID-000007",
    });
    expect(subjectHref(customer)).toBe("/customers/MID-000007");
  });

  it("links a policy version to its campaign's page", () => {
    const policy = event({
      subject_type: "policy",
      subject_id: "pol-2",
      subject_label: "Default v2",
      context: { campaign_id: "c1", version: 2 },
    });
    expect(subjectHref(policy)).toBe("/campaigns/c1");
  });

  it("links a review to the page of the communication behind the reviewed decision", () => {
    const review = event({
      subject_type: "review",
      subject_id: "r1",
      subject_label: "MID-000007",
      context: { kind: "decide", communication_id: "k1", decision_id: "d1" },
    });
    expect(subjectHref(review)).toBe("/communications/k1");
    // A decision without a communication behind it has no page to open.
    expect(
      subjectHref(
        event({ subject_type: "review", context: { communication_id: null } }),
      ),
    ).toBeNull();
  });

  it("links an identity conflict, recorded or resolved by a merge, to its page", () => {
    for (const action of [
      "identity_conflict.recorded",
      "identity_conflict.auto_resolved",
    ]) {
      const conflict = event({
        action,
        subject_type: "identity_conflict",
        subject_id: "f1",
        subject_label: "MID-000007",
      });
      expect(subjectHref(conflict)).toBe("/review/conflicts/f1");
    }
    expect(
      subjectHref(
        event({ subject_type: "identity_conflict", subject_id: null }),
      ),
    ).toBeNull();
  });

  it("links a conflict's review to the conflict it resolved", () => {
    const review = event({
      action: "identity_conflict.resolved",
      subject_type: "review",
      subject_id: "r2",
      subject_label: "MID-000007",
      context: { conflict_id: "f1", verdict: "same_customer" },
    });
    expect(subjectHref(review)).toBe("/review/conflicts/f1");
  });

  it("links a merge to the survivor's page, the MID its event carries as its label", () => {
    const merge = event({
      action: "customer.merged",
      subject_type: "customer",
      subject_id: "u1",
      subject_label: "MID-000007",
      context: { merged_mid: "MID-000008", conflict_id: "f1" },
    });
    expect(subjectHref(merge)).toBe("/customers/MID-000007");
  });

  it.each([
    "organization",
    "membership",
    "invitation",
    "api_key",
    "review_assignment",
    "contact_import",
    "export",
  ])("gives a %s no link: there is no page for it", (subject_type) => {
    expect(subjectHref(event({ subject_type }))).toBeNull();
  });

  it("gives no link without the id or MID that addresses the page", () => {
    expect(
      subjectHref(event({ subject_type: "product", subject_id: null })),
    ).toBeNull();
    expect(
      subjectHref(event({ subject_type: "customer", subject_label: "" })),
    ).toBeNull();
    expect(
      subjectHref(event({ subject_type: "policy", context: { version: 2 } })),
    ).toBeNull();
    expect(
      subjectHref(
        event({ subject_type: "policy", context: { campaign_id: 7 } }),
      ),
    ).toBeNull();
  });

  it("keeps a label inside its path segment", () => {
    const customer = event({
      subject_type: "customer",
      subject_label: "a/b?c",
    });
    expect(subjectHref(customer)).toBe("/customers/a%2Fb%3Fc");
  });
});

describe("fieldChanges", () => {
  it("gives each field's two values, in field-name order", () => {
    expect(
      fieldChanges({
        status: { before: "active", after: "paused" },
        name: { before: "Q4", after: "Q4 push" },
      }),
    ).toEqual([
      { field: "name", kind: "values", before: "Q4", after: "Q4 push" },
      { field: "status", kind: "values", before: "active", after: "paused" },
    ]);
  });

  it("says only that a personal-data field changed", () => {
    expect(fieldChanges({ full_name: { changed: true } })).toEqual([
      { field: "full_name", kind: "changed" },
    ]);
  });

  it("passes on no value beside a changed marker, nor from an entry of another shape", () => {
    const changes = fieldChanges({
      full_name: { changed: true, before: "Asha", after: "Asha Rao" },
      address: "12 Park Street",
      phone: ["+919876543210"],
    });
    expect(changes).toEqual([
      { field: "address", kind: "changed" },
      { field: "full_name", kind: "changed" },
      { field: "phone", kind: "changed" },
    ]);
    expect(JSON.stringify(changes)).not.toMatch(/Asha|Park|9876/);
  });

  it("is empty for an event that changed no field", () => {
    expect(fieldChanges({})).toEqual([]);
  });
});

describe("formatChangeValue", () => {
  it.each<[unknown, string]>([
    [null, "—"],
    [undefined, "—"],
    ["", "—"],
    ["Gold Card", "Gold Card"],
    [0.55, "0.55"],
    [false, "false"],
    [["phone"], '["phone"]'],
  ])("shows %j as %s", (value, text) => {
    expect(formatChangeValue(value)).toBe(text);
  });
});

describe("actorDetail", () => {
  it("names a member's role when they acted, else the kind of actor", () => {
    expect(actorDetail(event({ actor_role: "admin" }))).toBe("admin");
    expect(actorDetail(event({ actor_kind: "api_key", actor_role: "" }))).toBe(
      "API key",
    );
    expect(actorDetail(event({ actor_kind: "system", actor_role: "" }))).toBe(
      "System",
    );
  });
});

describe("subjectTypeLabel", () => {
  it("names each subject type the filter offers, and any other by its words", () => {
    for (const subject of SUBJECT_TYPES) {
      expect(subjectTypeLabel(subject.value)).toBe(subject.label);
    }
    expect(subjectTypeLabel("review_item")).toBe("Review Item");
  });
});

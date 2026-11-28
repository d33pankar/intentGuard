import * as api from "@intentguard/api-client";
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import {
  AUDIT_TRAIL,
  invalidateAfter,
  STALE_AFTER,
  type Write,
} from "./invalidate";

const WRITES = Object.keys(STALE_AFTER) as Write[];

type KeyHelper = (options?: unknown) => readonly [{ _id: string }];

/** Every generated query-key helper, by export name (`customersListQueryKey`, …). */
const KEY_HELPERS = (Object.entries(api) as [string, unknown][]).filter(
  (entry): entry is [string, KeyHelper] =>
    entry[0].endsWith("QueryKey") && typeof entry[1] === "function",
);

/** The operation ids the generated keys carry. */
const OPERATIONS = new Set(KEY_HELPERS.map(([, helper]) => helper()[0]._id));

function idOf(queryKey: readonly unknown[]): string {
  return (queryKey[0] as { _id: string })._id;
}

/**
 * One cached query per generated helper, each with a filter, so every
 * operation is present as a filtered variant and, for paginated lists, as
 * the infinite variant the screens use.
 */
function cacheEveryOperation(): QueryClient {
  const client = new QueryClient();
  for (const [, helper] of KEY_HELPERS) {
    client.setQueryData(helper({ query: { probe: "variant" } }), {
      data: null,
    });
  }
  return client;
}

describe("generated query keys", () => {
  it("carry the helper's name as their operation id", () => {
    expect(KEY_HELPERS.length).toBeGreaterThan(20);
    for (const [name, helper] of KEY_HELPERS) {
      expect(helper()[0]._id).toBe(name.replace(/(Infinite)?QueryKey$/, ""));
    }
  });
});

describe("STALE_AFTER", () => {
  it("names only operations the generated client has", () => {
    for (const ids of Object.values(STALE_AFTER)) {
      for (const id of ids) {
        expect(OPERATIONS).toContain(id);
      }
    }
    expect(OPERATIONS).toContain(AUDIT_TRAIL);
  });

  it("leaves the audit trail to invalidateAfter, which adds it to every write", () => {
    for (const ids of Object.values(STALE_AFTER)) {
      expect(ids).not.toContain(AUDIT_TRAIL);
    }
  });

  it("marks every dashboard query stale after an ingest", () => {
    const dashboard = [...OPERATIONS].filter((id) =>
      id.startsWith("dashboard"),
    );
    expect(dashboard).toHaveLength(4);
    for (const id of dashboard) {
      expect(STALE_AFTER.ingest).toContain(id);
    }
  });

  it("lists what the slice plan names for an upload, a customer and a campaign", () => {
    expect(STALE_AFTER.ingest).toEqual(
      expect.arrayContaining([
        "communicationsList",
        "customersList",
        "decisionsList",
      ]),
    );
    expect(STALE_AFTER.customerUpdated).toContain("customersList");
    expect(STALE_AFTER.identifierAdded).toContain("customersList");
    expect(STALE_AFTER.campaignChanged).toContain("campaignsList");
    // A new product brings its default campaign: the dashboard filter lists it.
    expect(STALE_AFTER.productChanged).toEqual(
      expect.arrayContaining(["productsList", "campaignsList"]),
    );
  });

  it("lists what the slice plan names after a verdict and an assignment", () => {
    expect(STALE_AFTER.reviewRecorded).toEqual(
      expect.arrayContaining([
        "reviewsQueueDecisions",
        "reviewsSummary",
        "reviewsList",
        "decisionsList",
        "decisionsGet",
        "communicationsGet",
        "communicationsList",
      ]),
    );
    // The verdict is the pair's current decision: the dashboard counts it.
    for (const id of [...OPERATIONS].filter((op) =>
      op.startsWith("dashboard"),
    )) {
      expect(STALE_AFTER.reviewRecorded).toContain(id);
    }
    // Decisions and conflicts are both queue items (ADR-0022).
    expect(STALE_AFTER.assignmentChanged).toEqual([
      "reviewsQueueDecisions",
      "reviewsSummary",
      "reviewsQueueConflicts",
    ]);
  });

  it("lists what slice 4.2 names after a promotion, a demotion and a policy version", () => {
    // The status shows in the list (the forms offer active models from it),
    // on the version's page and in its history.
    for (const write of ["modelPromoted", "modelDemoted"] as const) {
      expect(STALE_AFTER[write]).toEqual(
        expect.arrayContaining([
          "modelsList",
          "modelsGet",
          "modelPromotionsList",
        ]),
      );
    }
    // A refused demotion names the campaigns that use the model.
    expect(STALE_AFTER.modelDemoted).toContain("campaignsList");
    // A policy version names the campaign's model (ADR-0030).
    expect(STALE_AFTER.policyVersionCreated).toEqual([
      "campaignsList",
      "campaignsGet",
    ]);
    expect(STALE_AFTER.policyModelRefused).toEqual(["modelsList"]);
  });

  it("lists what slice 4.3 names after a policy version refused calibrated scores", () => {
    // The scoring model's calibrations, or which model is the default, moved
    // since the form read them (ADR-0031).
    expect(STALE_AFTER.policyScoreKindRefused).toEqual([
      "modelsList",
      "modelsGet",
    ]);
  });

  it("lists what the slice plan names after a conflict is resolved", () => {
    expect(STALE_AFTER.conflictResolved).toEqual([
      "identityConflictsList",
      "identityConflictsGet",
      "reviewsQueueConflicts",
      "reviewsSummary",
      "reviewsList",
    ]);
    // Nothing about a customer changes until the merge.
    expect(STALE_AFTER.conflictResolved).not.toContain("customersGet");
  });

  it("lists what the slice plan names after a merge, the dashboard included", () => {
    expect(STALE_AFTER.customersMerged).toEqual(
      expect.arrayContaining([
        "identityConflictsList",
        "identityConflictsGet",
        "reviewsQueueConflicts",
        "reviewsSummary",
        "customersList",
        "customersGet",
        "customerStatusList",
        "customerStatusSummary",
        "communicationsList",
        "communicationsGet",
        "decisionsList",
        "decisionsGet",
        "contactAttemptsList",
        "contactAttemptsSummary",
      ]),
    );
    // The two customers' pairs collapse into the survivor's: the dashboard
    // counts one, and the decision queue is derived from current decisions.
    for (const id of [...OPERATIONS].filter((op) =>
      op.startsWith("dashboard"),
    )) {
      expect(STALE_AFTER.customersMerged).toContain(id);
    }
    expect(STALE_AFTER.customersMerged).toContain("reviewsQueueDecisions");
  });

  it.each([
    "identityConflict",
    "contactAttemptsRecorded",
  ] as const)("moves the conflict queue and its counts after %s, which records a conflict for review", (write) => {
    expect(STALE_AFTER[write]).toEqual(
      expect.arrayContaining([
        "identityConflictsList",
        "reviewsQueueConflicts",
        "reviewsSummary",
      ]),
    );
  });

  it("lists what the slice plan names after contact attempts are recorded", () => {
    expect(STALE_AFTER.contactAttemptsRecorded).toEqual([
      "contactAttemptsList",
      "contactAttemptsSummary",
      "customersList",
      "customersGet",
      "reviewsQueueConflicts",
      "identityConflictsList",
      "reviewsSummary",
      "customerStatusList",
      "customerStatusSummary",
      "dashboardSummary",
    ]);
    // The contacts table shows each attempt's customer by name.
    expect(STALE_AFTER.customerUpdated).toContain("contactAttemptsList");
  });

  it.each([
    "contactAttemptsRecorded",
    "ingest",
    "reviewRecorded",
  ] as const)("moves the customer-campaign statuses and the dashboard's counts of them after %s", (write) => {
    // The slice plan: after contact imports, ingests, reviews and overrides.
    expect(STALE_AFTER[write]).toEqual(
      expect.arrayContaining([
        "customerStatusList",
        "customerStatusSummary",
        "dashboardSummary",
      ]),
    );
  });

  it("lists what the slice plan names after a batch upload and a cancel", () => {
    // The worker ingests an upload's records later: only the list shows it now.
    expect(STALE_AFTER.batchUploaded).toEqual(["batchesList"]);
    expect(STALE_AFTER.batchCancelled).toEqual([
      "batchesList",
      "batchesGet",
      "batchesRecordsList",
    ]);
  });

  it("marks the organization's read stale after a settings change, and only the trail after an inbox scan request", () => {
    // The inbox card reads the organization for its last read.
    expect(STALE_AFTER.organizationUpdated).toContain("orgsCurrent");
    // The scan runs in the worker: what it brings changes later.
    expect(STALE_AFTER.inboxScanRequested).toEqual([]);
  });

  it("lists what slice 3.2 names after a batch's failures are retried", () => {
    // The batch, its records and the list; and its communications, whose
    // failed scoring is pending again.
    expect(STALE_AFTER.batchRetried).toEqual([
      "batchesList",
      "batchesGet",
      "batchesRecordsList",
      "communicationsList",
      "communicationsGet",
    ]);
  });

  it("moves what an ingest moves, and the conflict queue, once a batch ends", () => {
    // Every record went through a single upload's ingest.
    expect(STALE_AFTER.batchFinished).toEqual(
      expect.arrayContaining([
        "batchesList",
        "batchesRecordsList",
        ...STALE_AFTER.ingest,
        "identityConflictsList",
        "reviewsQueueConflicts",
        "reviewsSummary",
      ]),
    );
    // The page that saw the batch end holds it already.
    expect(STALE_AFTER.batchFinished).not.toContain("batchesGet");
  });

  it("moves the status rows, which name the customer, but not their counts after a customer is renamed", () => {
    expect(STALE_AFTER.customerUpdated).toContain("customerStatusList");
    expect(STALE_AFTER.customerUpdated).not.toContain("customerStatusSummary");
  });

  it("moves the review queue after every write that changes what waits or who works on it", () => {
    // A scored call may need review; a renamed customer shows in queue rows;
    // a removed member's assignments go with them; a new SLA moves due times.
    expect(STALE_AFTER.ingest).toEqual(
      expect.arrayContaining(["reviewsQueueDecisions", "reviewsSummary"]),
    );
    expect(STALE_AFTER.customerUpdated).toContain("reviewsQueueDecisions");
    expect(STALE_AFTER.memberChanged).toEqual(
      expect.arrayContaining(["reviewsQueueDecisions", "reviewsSummary"]),
    );
    expect(STALE_AFTER.organizationUpdated).toEqual(
      expect.arrayContaining(["reviewsQueueDecisions", "reviewsSummary"]),
    );
  });

  it("moves the conflict queue after every write that changes its due times, assignees or candidates", () => {
    // A new SLA moves conflicts' due times too; a removed member's conflict
    // assignments go with them; candidates are shown by name and identifiers.
    for (const write of ["organizationUpdated", "memberChanged"] as const) {
      expect(STALE_AFTER[write]).toContain("reviewsQueueConflicts");
    }
    expect(STALE_AFTER.customerUpdated).toEqual(
      expect.arrayContaining(["reviewsQueueConflicts", "identityConflictsGet"]),
    );
    expect(STALE_AFTER.identifierAdded).toContain("identityConflictsGet");
    // A scored call or a decision's verdict leaves the conflicts alone.
    for (const write of ["ingest", "reviewRecorded"] as const) {
      expect(STALE_AFTER[write]).not.toContain("reviewsQueueConflicts");
    }
  });

  it("moves a task's progress, its agreement and the next item after a reading (slice 4.1)", () => {
    expect(STALE_AFTER.annotationRecorded).toEqual([
      "annotationTasksList",
      "annotationTasksGet",
      "annotationTasksAgreement",
      "annotationItemsList",
      "annotationItemsGet",
      "annotationItemsNext",
      "labeledExamplesList",
      // The comparisons count an agreed label against people (slice 4.4).
      "modelsCompare",
    ]);
    // An adjudication settles an item but changes no reading: the figures stay.
    expect(STALE_AFTER.annotationAdjudicated).toEqual(
      expect.arrayContaining([
        "annotationTasksGet",
        "annotationItemsList",
        "annotationItemsGet",
        "labeledExamplesList",
      ]),
    );
    expect(STALE_AFTER.annotationAdjudicated).not.toContain(
      "annotationTasksAgreement",
    );
    expect(STALE_AFTER.annotationAdjudicated).not.toContain(
      "annotationItemsNext",
    );
  });

  it("lists what slice 4.1 names after a task is created or closed and a version is cut", () => {
    expect(STALE_AFTER.annotationTaskCreated).toEqual(["annotationTasksList"]);
    // A closed task offers nothing more to annotate.
    expect(STALE_AFTER.annotationTaskClosed).toEqual(
      expect.arrayContaining([
        "annotationTasksList",
        "annotationTasksGet",
        "annotationItemsNext",
      ]),
    );
    expect(STALE_AFTER.datasetCreated).toEqual(["datasetsList"]);
    expect(STALE_AFTER.datasetVersionCreated).toEqual(["datasetVersionsList"]);
  });

  it("lists what slice 4.4 names after a shadow rule starts, stops or is refused", () => {
    // A rule scores only the calls that come after it: only the rules move at once.
    expect(STALE_AFTER.shadowStarted).toEqual(["shadowRulesList"]);
    expect(STALE_AFTER.shadowStopped).toEqual(["shadowRulesList"]);
    // A model disabled since the select read the list (422 `model_version_id`),
    // or the campaign's rules moved (409).
    expect(STALE_AFTER.shadowRefused).toEqual([
      "modelsList",
      "modelsGet",
      "shadowRulesList",
    ]);
    // A refused stop leaves the models alone.
    expect(STALE_AFTER.shadowStopRefused).toEqual(["shadowRulesList"]);
  });

  it("lists what slice 4.10 names after each write of the LLM providers", () => {
    // Every credential write moves the list: its rows, today's calls, the last error.
    for (const write of [
      "llmCredentialCreated",
      "llmCredentialRevoked",
      "llmCredentialTested",
      "llmCredentialRefused",
    ] as const) {
      expect(STALE_AFTER[write]).toEqual(["llmCredentialsList"]);
    }
    // A consent moves its host's state, which each credential row shows.
    expect(STALE_AFTER.egressConsentChanged).toEqual([
      "egressConsentsList",
      "llmCredentialsList",
    ]);
    expect(STALE_AFTER.egressConsentRefused).toEqual(
      STALE_AFTER.egressConsentChanged,
    );
    // A new candidate is offered to the shadow form; it decides nothing yet.
    expect(STALE_AFTER.llmScorerRegistered).toEqual(["modelsList"]);
    expect(STALE_AFTER.llmScorerRegistered).not.toContain("modelsCompare");
    expect(STALE_AFTER.llmScorerRefused).toEqual(
      expect.arrayContaining(["llmCredentialsList", "egressConsentsList"]),
    );
  });

  it("lists what slice 4.8 names after a recompute, and reads the history again after a refusal", () => {
    expect(STALE_AFTER.decisionRecomputed).toEqual(
      expect.arrayContaining([
        "decisionsList",
        "decisionsGet",
        "communicationsGet",
        "reviewsQueueDecisions",
        "reviewsSummary",
        "customerStatusList",
        "customerStatusSummary",
      ]),
    );
    for (const id of [...OPERATIONS].filter((op) =>
      op.startsWith("dashboard"),
    )) {
      expect(STALE_AFTER.decisionRecomputed).toContain(id);
    }
    // Nothing is scored again and no example is written.
    expect(STALE_AFTER.decisionRecomputed).not.toContain("modelsCompare");
    expect(STALE_AFTER.decisionRecomputeRefused).toEqual(
      expect.arrayContaining(["decisionsList", "communicationsGet"]),
    );
  });

  it("moves a case task's size, items and next item once a case is added (slice 4.9)", () => {
    expect(STALE_AFTER.annotationItemCreated).toEqual([
      "annotationTasksList",
      "annotationTasksGet",
      "annotationItemsList",
      "annotationItemsNext",
    ]);
    // No label is written: nothing a comparison counts moves.
    expect(STALE_AFTER.annotationItemCreated).not.toContain("modelsCompare");
  });

  it("moves the comparisons after every write that changes what they count (slice 4.4)", () => {
    const comparison = ["modelsCompare", "modelsCompareDisagreements"];
    // A scored call, alone or from a batch, and its shadows.
    expect(STALE_AFTER.ingest).toEqual(expect.arrayContaining(comparison));
    expect(STALE_AFTER.batchFinished).toEqual(
      expect.arrayContaining(comparison),
    );
    // A person's label: the figures against people move, the disagreements do not.
    for (const write of [
      "reviewRecorded",
      "annotationRecorded",
      "annotationAdjudicated",
    ] as const) {
      expect(STALE_AFTER[write]).toContain("modelsCompare");
      expect(STALE_AFTER[write]).not.toContain("modelsCompareDisagreements");
    }
    // A model's status, which each shadow rule shows.
    expect(STALE_AFTER.modelPromoted).toContain("shadowRulesList");
    expect(STALE_AFTER.modelDemoted).toContain("shadowRulesList");
  });
});

describe("invalidateAfter", () => {
  it.each(
    WRITES,
  )("%s marks exactly its operations and the audit trail stale, in every variant", async (write) => {
    const client = cacheEveryOperation();
    const expected = new Set<string>([...STALE_AFTER[write], AUDIT_TRAIL]);

    await invalidateAfter(client, write);

    const queries = client.getQueryCache().getAll();
    const stale = queries
      .filter((q) => q.state.isInvalidated)
      .map((q) => idOf(q.queryKey));
    expect(new Set(stale)).toEqual(expected);
    for (const query of queries) {
      expect(query.state.isInvalidated).toBe(
        expected.has(idOf(query.queryKey)),
      );
    }
  });

  it("reaches the infinite lists the screens read", async () => {
    const client = new QueryClient();
    const keys = [
      api.communicationsListInfiniteQueryKey({
        query: { status: null, customer: null, limit: 50 },
      }),
      api.customersListInfiniteQueryKey({ query: { q: null, limit: 50 } }),
      api.dashboardResultsInfiniteQueryKey({
        query: { campaign_id: "c1", limit: 50 },
      }),
      api.decisionsListInfiniteQueryKey({ query: {} }),
    ];
    for (const key of keys) {
      client.setQueryData(key, { pages: [], pageParams: [] });
    }

    await invalidateAfter(client, "ingest");

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it("reaches the review queue in every form a screen reads it after a verdict", async () => {
    const client = new QueryClient();
    const keys = [
      // The queue page's filtered infinite list.
      api.reviewsQueueDecisionsInfiniteQueryKey({
        query: {
          assignee: "me",
          campaign_id: null,
          overdue: true,
          q: null,
          limit: 50,
        },
      }),
      // A queue item's page looks its item up by the customer's MID.
      api.reviewsQueueDecisionsQueryKey({
        query: { q: "MID-000007", limit: 50 },
      }),
      // The sidebar badge.
      api.reviewsSummaryQueryKey(),
      api.decisionsGetQueryKey({ path: { decision_id: "d1" } }),
      api.communicationsGetQueryKey({ path: { communication_id: "k1" } }),
    ];
    for (const key of keys) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, "reviewRecorded");

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it.each([
    "conflictResolved",
    "customersMerged",
  ] as const)("reaches every form the conflict screens read after %s", async (write) => {
    const client = new QueryClient();
    const keys = [
      // The conflicts tab's filtered infinite list.
      api.reviewsQueueConflictsInfiniteQueryKey({
        query: { assignee: "me", overdue: null, q: null, limit: 50 },
      }),
      // A conflict's page: the conflict, and its queue item looked up by a candidate's MID.
      api.identityConflictsGetQueryKey({ path: { conflict_id: "f1" } }),
      api.reviewsQueueConflictsQueryKey({
        query: { q: "MID-000007", limit: 50 },
      }),
      // The customers page's open conflicts, and the sidebar badge.
      api.identityConflictsListQueryKey({ query: { status: "open" } }),
      api.reviewsSummaryQueryKey(),
    ];
    for (const key of keys) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, write);

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it("reaches both customers' pages and every list of their merge group after a merge", async () => {
    const client = new QueryClient();
    const keys = [
      api.customersGetQueryKey({ path: { mid: "MID-000007" } }),
      api.customersGetQueryKey({ path: { mid: "MID-000008" } }),
      api.customersListInfiniteQueryKey({ query: { q: null, limit: 50 } }),
      api.communicationsListInfiniteQueryKey({
        query: { status: null, customer: "MID-000007", limit: 50 },
      }),
      api.contactAttemptsSummaryQueryKey({
        query: { customer: "MID-000007" },
      }),
      api.customerStatusListQueryKey({ query: { customer: "MID-000007" } }),
      api.dashboardSummaryQueryKey({ query: {} }),
    ];
    for (const key of keys) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, "customersMerged");

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it("reaches every form the contacts screens read after an import", async () => {
    const client = new QueryClient();
    const keys = [
      // The contacts page's filtered infinite list.
      api.contactAttemptsListInfiniteQueryKey({
        query: { outcome: null, channel: null, customer: null, limit: 50 },
      }),
      // A customer page's recent attempts and per-campaign history.
      api.contactAttemptsListQueryKey({
        query: { customer: "MID-000007", limit: 10 },
      }),
      api.contactAttemptsSummaryQueryKey({
        query: { customer: "MID-000007" },
      }),
      api.customersGetQueryKey({ path: { mid: "MID-000007" } }),
      api.customersListInfiniteQueryKey({ query: { q: null, limit: 50 } }),
      api.identityConflictsListQueryKey({ query: { status: "open" } }),
    ];
    for (const key of keys) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, "contactAttemptsRecorded");

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it("reaches the batch's page, its records and the list after a cancel", async () => {
    const client = new QueryClient();
    const keys = [
      // The batches page's filtered infinite list.
      api.batchesListInfiniteQueryKey({
        query: { status: "processing", limit: 50 },
      }),
      // The batch's page: the batch, and its records filtered by outcome.
      api.batchesGetQueryKey({ path: { batch_id: "b1" } }),
      api.batchesRecordsListInfiniteQueryKey({
        path: { batch_id: "b1" },
        query: { outcome: "pending", limit: 50 },
      }),
    ];
    for (const key of keys) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, "batchCancelled");

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it("reaches the batch's page, its records, the list and its communications after a retry", async () => {
    const client = new QueryClient();
    const keys = [
      api.batchesListInfiniteQueryKey({
        query: { status: null, limit: 200 },
      }),
      api.batchesGetQueryKey({ path: { batch_id: "b1" } }),
      api.batchesRecordsListInfiniteQueryKey({
        path: { batch_id: "b1" },
        query: { outcome: "failed", limit: 200 },
      }),
      // The batch's communications, and one whose scoring failed.
      api.communicationsListInfiniteQueryKey({
        query: { status: null, customer: null, batch_id: "b1", limit: 50 },
      }),
      api.communicationsGetQueryKey({ path: { communication_id: "k1" } }),
    ];
    for (const key of keys) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, "batchRetried");

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it.each([
    "contactAttemptsRecorded",
    "ingest",
    "reviewRecorded",
  ] as const)("reaches every form the status screens read after %s", async (write) => {
    const client = new QueryClient();
    const keys = [
      // The status page's filtered infinite list.
      api.customerStatusListInfiniteQueryKey({
        query: { status: "not_contacted", campaign_id: "c1", limit: 50 },
      }),
      // A customer page's campaign card, and a queue item's status line.
      api.customerStatusListQueryKey({ query: { customer: "MID-000007" } }),
      api.customerStatusListQueryKey({
        query: { customer: "MID-000007", campaign_id: "c1" },
      }),
      api.customerStatusSummaryQueryKey({ query: { campaign_id: "c1" } }),
      // The dashboard's tiles, for every campaign and for one.
      api.dashboardSummaryQueryKey({ query: {} }),
      api.dashboardSummaryQueryKey({ query: { campaign_id: "c1" } }),
    ];
    for (const key of keys) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, write);

    for (const key of keys) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });

  it.each(
    WRITES,
  )("%s marks the audit log and every subject's history stale", async (write) => {
    const client = new QueryClient();
    const trail = [
      // The settings log, unfiltered and filtered, as its infinite list.
      api.auditEventsListInfiniteQueryKey({
        query: { action: null, subject_type: null, limit: 50 },
      }),
      api.auditEventsListInfiniteQueryKey({
        query: {
          action: "product.created",
          subject_type: "product",
          limit: 50,
        },
      }),
      // A detail page's history.
      api.auditEventsListQueryKey({
        query: { subject_type: "customer", subject_id: "u1", limit: 10 },
      }),
    ];
    for (const key of trail) {
      client.setQueryData(key, { data: null });
    }

    await invalidateAfter(client, write);

    for (const key of trail) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
  });
});

describe("STALE_AFTER after a backfill (slice 4.11)", () => {
  it("marks the model's list, and the credential's usage, stale when one starts", () => {
    // No shadow row exists yet, so no comparison moves.
    expect(STALE_AFTER.backfillStarted).toEqual([
      "backfillsList",
      "llmCredentialsList",
    ]);
  });

  it.each([
    "backfillCancelled",
    "backfillFinished",
  ] as const)("moves the comparisons, the calls' Shadow cards and the list after %s, whose shadow rows count", (write) => {
    expect(STALE_AFTER[write]).toEqual(
      expect.arrayContaining([
        "backfillsList",
        "llmCredentialsList",
        "shadowAssessmentsList",
        "modelsCompare",
        "modelsCompareDisagreements",
      ]),
    );
  });

  it("reads a cancelled backfill again, and a refused one with the credentials' consent and usage", () => {
    expect(STALE_AFTER.backfillCancelled).toContain("backfillsGet");
    expect(STALE_AFTER.backfillRefused).toEqual([
      "backfillsList",
      "backfillsGet",
      "llmCredentialsList",
    ]);
  });
});

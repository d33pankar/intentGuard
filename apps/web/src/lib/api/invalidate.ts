import type * as api from "@intentguard/api-client";
import type { QueryClient } from "@tanstack/react-query";

/**
 * The operation id a generated query key carries: `customersListQueryKey`
 * builds `[{ _id: "customersList", ... }]`, and its infinite twin shares it.
 */
export type OperationId = {
  [Name in keyof typeof api]: Name extends `${string}InfiniteQueryKey`
    ? never
    : Name extends `${infer Id}QueryKey`
      ? Id
      : never;
}[keyof typeof api];

/** Every dashboard query: the figures, both charts and the results table. */
const DASHBOARD = [
  "dashboardSummary",
  "dashboardActivity",
  "dashboardScoreDistribution",
  "dashboardResults",
] as const satisfies readonly OperationId[];

/**
 * The review queue and its counts (the queue page, a queue item's page and
 * the sidebar badge). The queue is derived from current decisions, so every
 * write that makes a decision current, or changes who works on one, moves it.
 */
const REVIEW_QUEUE = [
  "reviewsQueueDecisions",
  "reviewsSummary",
] as const satisfies readonly OperationId[];

/**
 * The identity conflicts that wait for a verdict (ADR-0022): the queue's
 * conflicts tab, which a conflict's page also reads for its SLA and
 * assignee, and the open conflicts the customers page lists. The counts
 * beside them (`reviewsSummary`) are in `REVIEW_QUEUE`.
 */
const OPEN_CONFLICTS = [
  "reviewsQueueConflicts",
  "identityConflictsList",
] as const satisfies readonly OperationId[];

/**
 * The customer-campaign statuses and their counts (ADR-0021): the status
 * page, a customer page's campaign card and a queue item's status line. A
 * pair's status is read from its attempts, communications and current
 * decision, so every write that adds one of those moves it.
 */
const CUSTOMER_STATUS = [
  "customerStatusList",
  "customerStatusSummary",
] as const satisfies readonly OperationId[];

/**
 * A shadowed model's comparison with the deciding ones (ADR-0032): its
 * figures and the calls the two labelled apart, which count the campaign's
 * scored calls and their shadows.
 */
const COMPARISON = [
  "modelsCompare",
  "modelsCompareDisagreements",
] as const satisfies readonly OperationId[];

/**
 * What storing a communication and scoring it changes: its communication,
 * perhaps a new customer, a decision once scored, which may wait for review,
 * and the pair's status, owed a decision until then; a scored call counts in
 * its campaign's comparisons, and its shadows join them. A single upload and
 * every record of a batch (ADR-0025) go through the same ingest.
 */
const INGESTED = [
  "communicationsList",
  "customersList",
  "decisionsList",
  ...REVIEW_QUEUE,
  ...DASHBOARD,
  ...CUSTOMER_STATUS,
  ...COMPARISON,
] as const satisfies readonly OperationId[];

/**
 * The audit trail: the settings log and each detail page's history. The API
 * appends to it in every write it audits (ADR-0016), so `invalidateAfter`
 * marks it stale after every write; no entry below names it.
 */
export const AUDIT_TRAIL = "auditEventsList" satisfies OperationId;

/**
 * What each kind of write leaves stale, lists that only other screens read
 * included: they may still be cached from an earlier visit. The screen that
 * made the write refetches its own detail query itself. An empty entry is a
 * write that leaves only the audit trail stale.
 */
export const STALE_AFTER = {
  /**
   * A communication was stored, a call's transcript or an email uploaded or
   * a feedback form submitted (ADR-0034; one ingest), or its detail page saw
   * scoring end: its communication, perhaps a new customer, a decision once
   * scored, which may wait for review, and the pair's status, owed a
   * decision until then.
   */
  ingest: INGESTED,
  /**
   * A batch file was uploaded (ADR-0025): the batches list shows it. The
   * worker ingests its records afterwards; the batch's page follows them and
   * marks what they changed stale once the batch ends (`batchFinished`).
   */
  batchUploaded: ["batchesList"],
  /**
   * A batch was cancelled: its status and its pending records, now
   * cancelled, on its page and in the list. Communications it had created
   * stay and are scored.
   */
  batchCancelled: ["batchesList", "batchesGet", "batchesRecordsList"],
  /**
   * A batch's failures were retried (ADR-0026): it is processing again, its
   * failed and conflicting records are pending, and its communications whose
   * scoring failed are pending too, in the batch's list of communications and
   * on their own pages. The page follows the batch again and marks what the
   * new attempts change stale once it settles (`batchFinished`).
   */
  batchRetried: [
    "batchesList",
    "batchesGet",
    "batchesRecordsList",
    "communicationsList",
    "communicationsGet",
  ],
  /**
   * A batch's page saw it settle: it ended (completed, cancelled, expired or
   * failed), and a cancelled one's communications were scored. The list
   * shows its status and its records their final outcomes. Every record went
   * through a single upload's ingest, so what an ingest changes moved with
   * them, and a record refused as an identity conflict was recorded for
   * review, where it waits and is counted.
   */
  batchFinished: [
    "batchesList",
    "batchesRecordsList",
    ...INGESTED,
    ...OPEN_CONFLICTS,
  ],
  /**
   * The API refused a submission as an identity conflict and recorded it for
   * review: the conflict waits in the queue, and the counts include it.
   */
  identityConflict: [...OPEN_CONFLICTS, "reviewsSummary"],
  /** A customer was created, or matched, from a phone number or an email address. */
  customerResolved: ["customersList"],
  /**
   * An identifier was added; the customer list shows identifiers, and so
   * does a conflict's page, for each candidate.
   */
  identifierAdded: ["customersList", "identityConflictsGet"],
  /**
   * A customer's name or address changed: every row that shows the name,
   * the conflicts tab's candidates and a conflict's page included.
   */
  customerUpdated: [
    "customersList",
    "communicationsList",
    "communicationsGet",
    "decisionsList",
    "decisionsGet",
    "dashboardResults",
    "reviewsQueueDecisions",
    "reviewsQueueConflicts",
    "identityConflictsGet",
    "contactAttemptsList",
    "customerStatusList",
  ],
  /**
   * A file of contact attempts was imported: the attempt list and the
   * customers' contact history move, a row may have created a customer or
   * added an identifier to one, and a row refused as an identity conflict is
   * recorded for review, where it waits and is counted. Attempts make a pair
   * contacted or not contacted, so the statuses move, and the dashboard
   * counts the pairs of each.
   */
  contactAttemptsRecorded: [
    "contactAttemptsList",
    "contactAttemptsSummary",
    "customersList",
    "customersGet",
    ...OPEN_CONFLICTS,
    "reviewsSummary",
    ...CUSTOMER_STATUS,
    "dashboardSummary",
  ],
  /** A campaign was created or changed: product pages and the dashboard filter list campaigns. */
  campaignChanged: ["campaignsList"],
  /** A product was created with its default campaign, or changed; campaign rows carry its name. */
  productChanged: ["productsList", "campaignsList"],
  /**
   * A campaign got a new policy version; its page refetches the versions. The
   * version names the campaign's model (ADR-0030): campaign rows and the
   * campaign's page show it, the scoring forms say which model a campaign
   * scores with, and a model's page lists the campaigns that use it.
   */
  policyVersionCreated: ["campaignsList", "campaignsGet"],
  /**
   * A policy version was refused for naming a model that is not active
   * (ADR-0030): someone demoted it, or an operator disabled it, since the
   * Model select read the models list, which is out of date.
   */
  policyModelRefused: ["modelsList"],
  /**
   * A policy version on calibrated scores was refused (ADR-0031): the
   * scoring model has no calibration for its style. What the form read is
   * out of date (the default model moved, or the model was read before its
   * calibration): the models list and the model's page are read again.
   */
  policyScoreKindRefused: ["modelsList", "modelsGet"],
  /**
   * A candidate was promoted to active (ADR-0030), or the promotion was
   * refused because what the page showed had moved: the version's status in
   * the models list (which the policy form and the scoring forms offer
   * active models from) and on its page, and its promotion history; a
   * campaign's shadow rules show the status of the model each shadows.
   */
  modelPromoted: [
    "modelsList",
    "modelsGet",
    "modelPromotionsList",
    "shadowRulesList",
  ],
  /**
   * An active version was demoted to candidate, or the demotion was refused:
   * its status and history as after a promotion, and, when campaigns still
   * use it (409 `model_in_use`), the campaigns whose current policy names
   * it, which the model's page lists and the refusal names.
   */
  modelDemoted: [
    "modelsList",
    "modelsGet",
    "modelPromotionsList",
    "campaignsList",
    "shadowRulesList",
  ],
  /**
   * The organization's settings changed (its name, phone region, review
   * settings, retention window, masking or inbox); the page refreshes from
   * the server, and the inbox card's read of the organization is stale. A new
   * review SLA moves every queue item's due time, conflicts' included, and
   * the overdue counts. Retention and masking change no stored row at once
   * (ADR-0024): the purge runs on its schedule, and masking applies only to
   * text received afterwards. Turning the inbox on or off reads or creates
   * nothing at once (ADR-0027).
   */
  organizationUpdated: [
    ...REVIEW_QUEUE,
    "reviewsQueueConflicts",
    "orgsCurrent",
  ],
  /**
   * A read of the inbox was asked for (ADR-0027): it runs in the worker, so
   * the files and batches it may bring change later, and the inbox card
   * reads them again for a while. Only the audit trail is stale now.
   */
  inboxScanRequested: [],
  /**
   * A member's role changed, or another member was removed (leaving clears
   * the cache); a removed member's queue assignments, on decisions and on
   * conflicts, go with them.
   */
  memberChanged: [...REVIEW_QUEUE, "reviewsQueueConflicts"],
  /** An invitation was sent or revoked. */
  invitationChanged: [],
  /** An API key was created or revoked. */
  apiKeyChanged: [],
  /**
   * A verdict was recorded: a review decided a queued decision, or an
   * override replaced a current one. A new decision version is current, so it
   * leaves the queue and every screen that shows the pair's decision or its
   * status changes; a labelled verdict also adds a labelled example, which
   * the comparisons count against people.
   */
  reviewRecorded: [
    ...REVIEW_QUEUE,
    "reviewsList",
    "decisionsList",
    "decisionsGet",
    "communicationsGet",
    "communicationsList",
    "labeledExamplesList",
    ...DASHBOARD,
    ...CUSTOMER_STATUS,
    "modelsCompare",
  ],
  /**
   * A decision's window was decided again with the campaign's current policy
   * and the stored scores (slice 4.8, ADR-0035): a new engine version is its
   * window's current one, so the history, the communication pages and the
   * review page that show the window's decision move, and, when it is the
   * pair's newest window, the queue (it may enter or leave review), the
   * dashboard and the status. Nothing was scored again and no example was
   * written, so no comparison moves.
   */
  decisionRecomputed: [
    "decisionsList",
    "decisionsGet",
    "communicationsGet",
    "communicationsList",
    ...REVIEW_QUEUE,
    ...DASHBOARD,
    ...CUSTOMER_STATUS,
  ],
  /**
   * A recompute was refused (409, `no_change` aside, which leaves nothing
   * stale): the page's view of the window is out of date when a newer
   * version (`decision_superseded`) or a verdict (`human_verdict_current`)
   * holds it, or its series waits (`window_waiting`), so the history, the
   * pages that show the window's decision and the pair's status, which
   * names its waiting windows, are read again.
   */
  decisionRecomputeRefused: [
    "decisionsList",
    "decisionsGet",
    "communicationsGet",
    "customerStatusList",
  ],
  /** A queue item, a decision or a conflict, was assigned to a reviewer, or unassigned. */
  assignmentChanged: [...REVIEW_QUEUE, "reviewsQueueConflicts"],
  /**
   * A reviewer resolved an identity conflict (ADR-0022): it leaves the queue
   * and the counts, its page shows the verdict, and the review joins the
   * review history. Nothing about a customer changes until a merge.
   */
  conflictResolved: [
    "identityConflictsList",
    "identityConflictsGet",
    "reviewsQueueConflicts",
    "reviewsSummary",
    "reviewsList",
  ],
  /**
   * One customer was merged into another (ADR-0022): nothing moves, but the
   * merged customer resolves to the survivor everywhere. Customer lists and
   * pages change, and every list that covers a customer's merge group (calls,
   * decisions, attempts and their metrics) now covers both. The pairs of the
   * two collapse into the survivor's, so the current decisions, the decision
   * queue, the statuses and the dashboard move; open conflicts between the
   * two are resolved by the merge, and the conflict's page shows it merged.
   */
  customersMerged: [
    "identityConflictsList",
    "identityConflictsGet",
    "reviewsQueueConflicts",
    ...REVIEW_QUEUE,
    "customersList",
    "customersGet",
    ...CUSTOMER_STATUS,
    "communicationsList",
    "communicationsGet",
    "decisionsList",
    "decisionsGet",
    "contactAttemptsList",
    "contactAttemptsSummary",
    ...DASHBOARD,
  ],
  /**
   * A file of decisions, statuses or attempts was downloaded (ADR-0023): an
   * audited read, so only the audit trail, which records it, is stale.
   */
  exportDownloaded: [],
  /**
   * An annotation task was created (ADR-0029): the tasks list shows it with
   * its progress. Its creator goes on to its page, which reads it.
   */
  annotationTaskCreated: ["annotationTasksList"],
  /**
   * A case was added to a case task (slice 4.9): the task's size and open
   * items move, in the list (which the decision page's "Add to a case task"
   * reads too) and on its page, the task's items list shows it, and it may be
   * the next item an annotator reads.
   */
  annotationItemCreated: [
    "annotationTasksList",
    "annotationTasksGet",
    "annotationItemsList",
    "annotationItemsNext",
  ],
  /**
   * An annotator recorded a reading: the item's state moves (agreed or
   * disputed at the second reading), and with it the task's progress and raw
   * agreement in the list and on its page, the agreement figures, the
   * disputed items and the item's page. The next item to read changes, and a
   * second equal label writes a labelled example, which the comparisons
   * count against people, by its scenario and style too.
   */
  annotationRecorded: [
    "annotationTasksList",
    "annotationTasksGet",
    "annotationTasksAgreement",
    "annotationItemsList",
    "annotationItemsGet",
    "annotationItemsNext",
    "labeledExamplesList",
    "modelsCompare",
  ],
  /**
   * A disputed item was settled: it is adjudicated, so the task's progress
   * and its disputed items move, the item's page shows the final label, and
   * the adjudication writes the labelled example, which the comparisons
   * count against people. The agreement figures are computed over the
   * annotations, which do not change.
   */
  annotationAdjudicated: [
    "annotationTasksList",
    "annotationTasksGet",
    "annotationItemsList",
    "annotationItemsGet",
    "labeledExamplesList",
    "modelsCompare",
  ],
  /**
   * A task was closed: its status in the list, which also offers the closed
   * tasks a version is cut from, and on its page. Nothing is left to
   * annotate, and items whose text was purged meanwhile became unavailable.
   */
  annotationTaskClosed: [
    "annotationTasksList",
    "annotationTasksGet",
    "annotationItemsNext",
    "annotationItemsList",
    "annotationItemsGet",
  ],
  /** A dataset was created, to cut versions into: the datasets list shows it. */
  datasetCreated: ["datasetsList"],
  /** A version was cut: its dataset's list of versions shows it. */
  datasetVersionCreated: ["datasetVersionsList"],
  /**
   * A model started shadowing a campaign (ADR-0032): its rules, which the
   * campaign's card and each of its calls' Shadow cards read. It scores only
   * the calls that come after, so no comparison moves yet.
   */
  shadowStarted: ["shadowRulesList"],
  /**
   * A shadow rule was stopped: the campaign's rules move. The rule and its
   * shadow assessments are kept, so no comparison moves.
   */
  shadowStopped: ["shadowRulesList"],
  /**
   * Starting a shadow rule was refused: what the form read is out of date. A
   * 422 on the model means it was disabled since the models list was read
   * (the select offers it, the model's page shows its status); a 409 means
   * the campaign's rules moved.
   */
  shadowRefused: ["modelsList", "modelsGet", "shadowRulesList"],
  /** Stopping a shadow rule was refused: the campaign's rules may have moved. */
  shadowStopRefused: ["shadowRulesList"],
  /**
   * An LLM provider credential was added (ADR-0036): the credentials list
   * shows it, and the scorer form offers it once its host has consent.
   */
  llmCredentialCreated: ["llmCredentialsList"],
  /**
   * A credential was revoked: its status in the list, which no longer
   * offers it to the scorer form. Scorers made from it stay registered; their
   * calls are refused from now on.
   */
  llmCredentialRevoked: ["llmCredentialsList"],
  /**
   * A credential's test call was made: it counts in today's calls against
   * the cap, and sets the last use and the last error.
   */
  llmCredentialTested: ["llmCredentialsList"],
  /**
   * A test or a revocation was refused: the list read is out of date (the
   * credential was revoked meanwhile, its cap reached, or the operator's
   * allowlist moved).
   */
  llmCredentialRefused: ["llmCredentialsList"],
  /**
   * An owner granted or revoked consent for a host: the consents list shows
   * its state, and each credential of the host says whether it has consent.
   */
  egressConsentChanged: ["egressConsentsList", "llmCredentialsList"],
  /**
   * A grant or a revocation was refused: a mistyped slug changes nothing,
   * but a host the allowlist no longer lists means the page read is out of
   * date.
   */
  egressConsentRefused: ["egressConsentsList", "llmCredentialsList"],
  /**
   * An LLM scorer was registered as a candidate: the models list shows it,
   * which the shadow rule form offers it from.
   */
  llmScorerRegistered: ["modelsList"],
  /**
   * Registering an LLM scorer was refused: the consent or the credential it
   * names moved since the page read them (`consent_missing`,
   * `credential_revoked`), or the models list misses a name and version
   * (`model_version_taken`).
   */
  llmScorerRefused: ["llmCredentialsList", "egressConsentsList", "modelsList"],
  /**
   * A backfill was started (slice 4.11): the model's list shows it, and the
   * credential's calls today move as its requests are sent (a provider
   * batch's, once it is submitted). No shadow row exists yet, so no
   * comparison moves.
   */
  backfillStarted: ["backfillsList", "llmCredentialsList"],
  /**
   * A backfill was cancelled: its status and what it had settled, in the
   * list and on its own read. The shadow rows it had written stay, and count
   * in the comparisons and on their calls' Shadow cards.
   */
  backfillCancelled: [
    "backfillsList",
    "backfillsGet",
    "llmCredentialsList",
    "shadowAssessmentsList",
    ...COMPARISON,
  ],
  /**
   * A page watched a backfill settle (completed, failed, or a cancelled
   * provider batch ended): its shadow rows now count in the comparisons of
   * its campaign and on each call's Shadow card, and the credential's usage
   * moved with its requests.
   */
  backfillFinished: [
    "backfillsList",
    "llmCredentialsList",
    "shadowAssessmentsList",
    ...COMPARISON,
  ],
  /**
   * Starting or cancelling a backfill was refused (another is running, the
   * consent or cap moved, or it ended before the cancel arrived): the list
   * read is out of date, and so are the credentials' consent and usage.
   */
  backfillRefused: ["backfillsList", "backfillsGet", "llmCredentialsList"],
} as const satisfies Record<string, readonly OperationId[]>;

export type Write = keyof typeof STALE_AFTER;

/**
 * Marks every cached variant of what a write changed as stale: each path,
 * filter, page and infinite form. Generated keys are `[{ _id, baseUrl,
 * path?, query?, _infinite? }]` and a filter key matches on the fields it
 * names, so `[{ _id }]` covers them all. Queries on screen refetch at once;
 * the rest refetch when a screen shows them again. The audit trail is stale
 * after every write.
 */
export async function invalidateAfter(
  queryClient: QueryClient,
  write: Write,
): Promise<void> {
  const stale: readonly OperationId[] = [...STALE_AFTER[write], AUDIT_TRAIL];
  await Promise.all(
    stale.map((id) =>
      queryClient.invalidateQueries({ queryKey: [{ _id: id }] }),
    ),
  );
}

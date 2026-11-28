import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  BACKEND_CHECKS,
  leakageReportOf,
  versionDetail,
} from "@/test/datasets";

const api = vi.hoisted(() => ({ fetchVersion: vi.fn() }));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    datasetVersionsGetOptions: (
      options: Parameters<typeof actual.datasetVersionsGetQueryKey>[0],
    ) => ({
      queryKey: actual.datasetVersionsGetQueryKey(options),
      queryFn: () => api.fetchVersion(options.path),
    }),
  };
});

import { VersionDetail } from "./version-detail";

function renderDetail(canManage = true) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <VersionDetail versionId="v1" canManage={canManage} />
    </QueryClientProvider>,
  );
}

describe("VersionDetail", () => {
  beforeEach(() => {
    api.fetchVersion.mockReset();
    api.fetchVersion.mockResolvedValue({
      success: true,
      data: versionDetail(),
    });
  });

  it("names the version and its items, with no provisional badge for people's labels", async () => {
    renderDetail();

    expect(await screen.findByTestId("version-title")).toHaveTextContent(
      "intent-calls v1",
    );
    expect(screen.getByTestId("version-items")).toHaveTextContent("2 items");
    expect(screen.getByText(/Cut from annotations/)).toBeInTheDocument();
    expect(screen.queryByTestId("version-provisional")).toBeNull();
    expect(api.fetchVersion).toHaveBeenCalledWith({ version_id: "v1" });
  });

  it("counts the items by split, label, scenario and style", async () => {
    renderDetail();

    const counts = await screen.findByTestId("version-counts");
    const splits = within(counts).getByTestId("count-split");
    // Train before test, whatever order the manifest keeps.
    expect(splits.textContent).toBe("SplitTrain1Test1");
    expect(
      within(counts).getByTestId("count-label-INTERESTED"),
    ).toHaveTextContent("1");
    expect(within(counts).getByTestId("count-scenario")).toHaveTextContent(
      "Not now1",
    );
    expect(within(counts).getByTestId("count-style")).toHaveTextContent(
      "None set.",
    );
  });

  it("shows no cases for an intent version", async () => {
    renderDetail();

    await screen.findByTestId("version-counts");
    expect(screen.queryByTestId("version-cases")).toBeNull();
  });

  it("shows a multichannel version's cases and its texts' own labels (slice 4.9)", async () => {
    api.fetchVersion.mockResolvedValue({
      success: true,
      data: versionDetail({
        item_count: 6,
        counts: {
          items: 6,
          split: { train: 3, test: 3 },
          label: { INTERESTED: 2, UNCERTAIN: 2 },
          scenario: {},
          style: {},
          channel: { call: 2, email: 2, form: 2 },
          cases: 2,
          case_label: { INTERESTED: 1, DISENGAGED: 1 },
          split_cases: { test: 1, train: 1 },
        },
        provenance: {
          cases: 2,
          texts: { count: 6, origin: { synthetic: 6 } },
          text_labels: {
            labelled: 4,
            sources: { annotation_unanimous: 3, review: 1 },
            unlabelled: { count: 2, keys: ["k5", "k6"] },
            conflicting: { count: 1, keys: ["k6"] },
          },
          excluded: { case_changed: { count: 1, keys: ["c/x/2026-10"] } },
        },
      }),
    });
    renderDetail();

    const cases = await screen.findByTestId("version-cases");
    expect(within(cases).getByTestId("version-cases-total")).toHaveTextContent(
      "2 cases of 6 texts",
    );
    expect(within(cases).getByTestId("count-case-split").textContent).toBe(
      "Cases by splitTrain1Test1",
    );
    expect(
      within(cases).getByTestId("count-case-label-DISENGAGED"),
    ).toHaveTextContent("1");
    expect(within(cases).getByTestId("text-labels-labelled")).toHaveTextContent(
      "4 texts have labels of their own",
    );
    expect(
      within(cases).getByTestId("count-text-label-source"),
    ).toHaveTextContent("Two annotators agreed3");
    expect(
      within(cases).getByTestId("text-labels-unlabelled"),
    ).toHaveTextContent("k5, k6");
    expect(
      within(cases).getByTestId("text-labels-conflicting"),
    ).toHaveTextContent("1 text was labelled differently by two tasks");
    expect(screen.getByTestId("version-exclusion")).toHaveTextContent(
      "its texts changed after it was annotated",
    );
  });

  it("shows both checksums whole", async () => {
    renderDetail();

    expect(await screen.findByTestId("content-sha256")).toHaveTextContent(
      "b".repeat(64),
    );
    expect(screen.getByTestId("manifest-sha256")).toHaveTextContent(
      "a".repeat(64),
    );
  });

  it("shows the leakage report: each check, and what it compared against", async () => {
    renderDetail();

    const report = await screen.findByTestId("version-leakage");
    expect(within(report).getByTestId("leakage-passed")).toHaveTextContent(
      "Every check passed.",
    );
    const checks = within(report).getAllByTestId("leakage-check");
    expect(checks).toHaveLength(BACKEND_CHECKS.length);
    expect(checks[4]).toHaveTextContent(
      "PassedA test text another of the organization's datasets trains or validates on",
    );
    expect(checks[5]).toHaveTextContent(
      "PassedA line the baseline trained on, in val or test",
    );
    expect(within(report).getByTestId("leakage-compared")).toHaveTextContent(
      "Compared with 120 registered test texts and 30 texts other datasets train or validate on by hash, and the baseline's 22 training lines and 12 probe lines.",
    );
    // Nothing reported: no note.
    expect(within(report).queryByTestId("leakage-reported")).toBeNull();
  });

  it("marks a provisional version and names a failed check's items by key", async () => {
    api.fetchVersion.mockResolvedValue({
      success: true,
      data: versionDetail({
        provisional: true,
        leakage_report: leakageReportOf({
          checks: { group_in_two_splits: { count: 3, keys: ["k1", "k2"] } },
        }),
      }),
    });
    renderDetail();

    expect(await screen.findByTestId("version-provisional")).toHaveTextContent(
      "Provisional",
    );
    expect(screen.getByTestId("leakage-passed")).toHaveTextContent(
      "A check failed when this report was recorded.",
    );
    const failed = screen
      .getAllByTestId("leakage-check")
      .find((check) => check.textContent?.startsWith("Failed"));
    expect(failed).toHaveTextContent(
      "FailedOne customer in two splits3 items: k1, k2 and more",
    );
  });

  it("names the near-duplicates a check found by pairs", async () => {
    api.fetchVersion.mockResolvedValue({
      success: true,
      data: versionDetail({
        leakage_report: leakageReportOf({
          checks: {
            near_duplicates_across_splits: {
              count: 3,
              keys: ["k1", "k2", "k3"],
              pairs: [
                ["k1", "k2"],
                ["k2", "k3"],
              ],
            },
          },
        }),
      }),
    });
    renderDetail();

    expect(await screen.findByTestId("leakage-items")).toHaveTextContent(
      "3 items, in pairs: k1 ~ k2, k2 ~ k3",
    );
  });

  it("notes texts contained in others across splits, which refuse nothing", async () => {
    api.fetchVersion.mockResolvedValue({
      success: true,
      data: versionDetail({
        leakage_report: leakageReportOf({
          reported: {
            contained_texts_across_splits: {
              count: 2,
              keys: ["k4", "k5"],
              pairs: [["k4", "k5"]],
            },
          },
        }),
      }),
    });
    renderDetail();

    const note = await screen.findByTestId("leakage-reported");
    expect(note).toHaveTextContent("Reported, refusing nothing");
    expect(note).toHaveTextContent(
      "A text contained in another, in two splits (each pair as part ⊂ whole):",
    );
    expect(note).toHaveTextContent("2 items, in pairs: k4 ⊂ k5");
    // A note, never a failure: every check passed.
    expect(screen.getByTestId("leakage-passed")).toHaveTextContent(
      "Every check passed.",
    );
  });

  it("lists the examples the cut left out, by reason, with their keys", async () => {
    api.fetchVersion.mockResolvedValue({
      success: true,
      data: versionDetail({
        provenance: {
          excluded: {
            conflicting_labels: { count: 1, keys: ["k9"] },
            no_consent: { count: 3, keys: ["k7", "k8"] },
          },
        },
      }),
    });
    renderDetail();

    expect(
      await screen.findByTestId("version-excluded-total"),
    ).toHaveTextContent("4 labelled examples were left out of this version.");
    const [conflicting, consent] = screen.getAllByTestId("version-exclusion");
    expect(conflicting).toHaveTextContent(
      "1 Tasks labelled the same communication differentlyk9",
    );
    expect(consent).toHaveTextContent(
      "3 Neither training consent when labelled, nor received as synthetic datak7, k8 and more",
    );
  });

  it("shows no exclusions when every example entered", async () => {
    renderDetail();

    await screen.findByTestId("version-counts");
    expect(screen.queryByTestId("version-exclusions")).toBeNull();
  });
  it("says a version registered from the repository carries no leakage report", async () => {
    api.fetchVersion.mockResolvedValue({
      success: true,
      data: versionDetail({
        source: "files",
        source_path: "datasets/synthetic",
        leakage_report: {},
        file_checksums: { "manifest.json": "c".repeat(64) },
      }),
    });
    renderDetail();

    expect(await screen.findByTestId("version-leakage")).toHaveTextContent(
      "This version carries no leakage report",
    );
    expect(screen.getByTestId("version-checksums")).toHaveTextContent(
      "manifest.json",
    );
  });

  it("reads nothing for a member who does not manage research", () => {
    renderDetail(false);

    expect(screen.getByTestId("version-denied")).toBeInTheDocument();
    expect(api.fetchVersion).not.toHaveBeenCalled();
  });
});

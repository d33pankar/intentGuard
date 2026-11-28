import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  pathname: "/dashboard",
  fetchSummary: vi.fn(),
}));
vi.mock("next/navigation", () => ({ usePathname: () => mocks.pathname }));
vi.mock("@intentguard/api-client", () => ({
  reviewsSummaryOptions: () => ({
    queryKey: [{ _id: "reviewsSummary" }],
    queryFn: () => mocks.fetchSummary(),
  }),
}));

import { isActive, SidebarNav } from "./sidebar-nav";

/** The queue summary: decisions waiting and late, then identity conflicts waiting and late. */
function counts(
  open: number,
  overdue: number,
  conflicts = 0,
  lateConflicts = 0,
) {
  return {
    success: true,
    data: {
      open,
      unassigned: open,
      mine: 0,
      overdue,
      conflicts_open: conflicts,
      conflicts_unassigned: conflicts,
      conflicts_mine: 0,
      conflicts_overdue: lateConflicts,
    },
  };
}

function renderNav(
  props: { showDatasets?: boolean; showExperiments?: boolean } = {},
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SidebarNav {...props} />
    </QueryClientProvider>,
  );
  return within(screen.getByRole("navigation", { name: "Main" }));
}

function reviewLink(nav: ReturnType<typeof renderNav>): HTMLElement {
  return nav
    .getAllByRole("link")
    .find((link) => link.getAttribute("href") === "/review") as HTMLElement;
}

describe("SidebarNav", () => {
  beforeEach(() => {
    mocks.pathname = "/dashboard";
    mocks.fetchSummary.mockReset();
    mocks.fetchSummary.mockResolvedValue(counts(0, 0));
  });

  it("links the batches after the communications, then the contact attempts, the customer status, the review queue and the models", () => {
    const nav = renderNav();

    expect(nav.getAllByRole("link").map((l) => l.getAttribute("href"))).toEqual(
      [
        "/dashboard",
        "/communications/new",
        "/communications",
        "/batches",
        "/contacts",
        "/status",
        "/review",
        "/models",
        "/products",
        "/customers",
        "/settings/members",
        "/settings/api-keys",
        "/settings/organization",
      ],
    );
  });

  it("offers annotators and researchers the datasets, after the review queue", () => {
    const nav = renderNav({ showDatasets: true });

    const hrefs = nav.getAllByRole("link").map((l) => l.getAttribute("href"));
    expect(hrefs.slice(5, 10)).toEqual([
      "/status",
      "/review",
      "/datasets",
      "/models",
      "/products",
    ]);
    expect(hrefs).toHaveLength(14);
  });

  it("leaves the datasets out for everyone else, and until the session is read", () => {
    const nav = renderNav();

    expect(nav.queryByRole("link", { name: "Datasets" })).toBeNull();
  });

  it("offers research managers the experiments, after the datasets", () => {
    const nav = renderNav({ showDatasets: true, showExperiments: true });

    const hrefs = nav.getAllByRole("link").map((l) => l.getAttribute("href"));
    expect(hrefs.slice(6, 10)).toEqual([
      "/review",
      "/datasets",
      "/experiments",
      "/models",
    ]);
    expect(hrefs).toHaveLength(15);
  });

  it("leaves the experiments out for everyone else, annotators included", () => {
    const nav = renderNav({ showDatasets: true });

    expect(nav.queryByRole("link", { name: "Experiments" })).toBeNull();
    expect(nav.getByRole("link", { name: "Datasets" })).toBeInTheDocument();
  });

  it.each([
    "/experiments",
    "/experiments/runs/r1",
  ])("marks the experiments current on %s", (pathname) => {
    mocks.pathname = pathname;
    const nav = renderNav({ showDatasets: true, showExperiments: true });

    expect(nav.getByRole("link", { name: "Experiments" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it.each([
    "/datasets",
    "/datasets/tasks/t1",
    "/datasets/tasks/t1/annotate",
    "/datasets/tasks/t1/items/i1",
    "/datasets/versions/v1",
  ])("marks the datasets current on %s", (pathname) => {
    mocks.pathname = pathname;
    const nav = renderNav({ showDatasets: true });

    expect(nav.getByRole("link", { name: "Datasets" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("badges the review item with how many decisions wait and how many are overdue", async () => {
    mocks.fetchSummary.mockResolvedValue(counts(12, 3));
    const nav = renderNav();
    const review = reviewLink(nav);

    expect(
      await within(review).findByTestId("review-open-count"),
    ).toHaveTextContent("12");
    expect(
      within(review).getByTestId("review-overdue-count"),
    ).toHaveTextContent("3 overdue");
    // Read aloud, the link says what the number counts.
    expect(review).toHaveAccessibleName("Review 12 waiting, 3 overdue");
  });

  it("counts identity conflicts with the decisions: both wait in the queue", async () => {
    mocks.fetchSummary.mockResolvedValue(counts(12, 3, 2, 1));
    const review = reviewLink(renderNav());

    expect(
      await within(review).findByTestId("review-open-count"),
    ).toHaveTextContent("14");
    expect(
      within(review).getByTestId("review-overdue-count"),
    ).toHaveTextContent("4 overdue");
    expect(review).toHaveAccessibleName("Review 14 waiting, 4 overdue");
  });

  it("badges the review item when only identity conflicts wait", async () => {
    mocks.fetchSummary.mockResolvedValue(counts(0, 0, 2, 0));
    const review = reviewLink(renderNav());

    expect(
      await within(review).findByTestId("review-open-count"),
    ).toHaveTextContent("2");
    expect(within(review).queryByTestId("review-overdue-count")).toBeNull();
    expect(review).toHaveAccessibleName("Review 2 waiting");
  });

  it("leaves the overdue hint out when nothing is late", async () => {
    mocks.fetchSummary.mockResolvedValue(counts(2, 0));
    const review = reviewLink(renderNav());

    expect(
      await within(review).findByTestId("review-open-count"),
    ).toHaveTextContent("2");
    expect(within(review).queryByTestId("review-overdue-count")).toBeNull();
    expect(review).toHaveAccessibleName("Review 2 waiting");
  });

  it("shows no badge when nothing waits, or while the counts are unknown", async () => {
    const review = reviewLink(renderNav());

    expect(within(review).queryByTestId("review-open-count")).toBeNull();
    await vi.waitFor(() => expect(mocks.fetchSummary).toHaveBeenCalled());
    expect(within(review).queryByTestId("review-open-count")).toBeNull();
    expect(review).toHaveAccessibleName("Review");
  });

  it.each([
    "/review/decisions/d1",
    "/review/conflicts/f1",
  ])("marks the review item current on a queue item's page: %s", (pathname) => {
    mocks.pathname = pathname;
    const review = reviewLink(renderNav());

    expect(review).toHaveAttribute("aria-current", "page");
  });

  it.each([
    "/batches",
    "/batches/new",
    "/batches/b1",
  ])("offers every member the batches, current on %s", (pathname) => {
    mocks.pathname = pathname;
    const nav = renderNav();
    const batches = nav.getByRole("link", { name: "Batches" });

    expect(batches).toHaveAttribute("href", "/batches");
    expect(batches).toHaveAttribute("aria-current", "page");
    // A batch's communications are listed under Communications, not here.
    expect(
      nav.getByRole("link", { name: "Communications" }),
    ).not.toHaveAttribute("aria-current");
  });

  it.each([
    "/models",
    "/models/m1",
  ])("offers every member the models, current on %s", (pathname) => {
    mocks.pathname = pathname;
    const nav = renderNav();
    const models = nav.getByRole("link", { name: "Models" });

    expect(models).toHaveAttribute("href", "/models");
    expect(models).toHaveAttribute("aria-current", "page");
  });
});

describe("isActive", () => {
  it.each([
    ["/review", "/review", true],
    ["/review/decisions/d1", "/review", true],
    ["/reviews", "/review", false],
    ["/communications/new", "/communications", false],
    ["/communications/k1", "/communications", true],
    ["/contacts/import", "/contacts", true],
    ["/contacts", "/customers", false],
    ["/status", "/status", true],
    ["/statuses", "/status", false],
    ["/campaigns/c1", "/products", true],
    ["/batches/b1", "/batches", true],
    ["/batches/new", "/batches", true],
    ["/batches", "/communications", false],
    ["/datasets/versions/v1", "/datasets", true],
    ["/datasetsx", "/datasets", false],
  ])("%s is under %s: %s", (pathname, href, active) => {
    expect(isActive(pathname, href)).toBe(active);
  });
});

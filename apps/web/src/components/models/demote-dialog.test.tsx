import {
  type CampaignOut,
  campaignsListQueryKey,
  type ModelVersionDetailOut,
  modelPromotionsListInfiniteQueryKey,
  modelsGetQueryKey,
  modelsListQueryKey,
} from "@intentguard/api-client";
import {
  QueryClient,
  QueryClientProvider,
  useQuery,
} from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useRef } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { refused } from "@/test/datasets";
import { campaignUsing, candidate } from "@/test/models";

const mocks = vi.hoisted(() => ({ demote: vi.fn() }));
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  modelsDemoteMutation: () => ({
    mutationFn: (options: unknown) => mocks.demote(options),
  }),
}));

import { DemoteDialog } from "./demote-dialog";

const ACTIVE = candidate({ status: "active" });
const DETAIL = modelsGetQueryKey({ path: { model_id: "m9" } });
/** What a demotion, or its refusal, leaves stale: the campaigns that use it included. */
const CHANGED = [
  modelsListQueryKey(),
  modelPromotionsListInfiniteQueryKey({
    path: { model_id: "m9" },
    query: { limit: 20 },
  }),
  campaignsListQueryKey({ query: { model_version_id: "m9" } }),
];
const REASON = "Scores worse than the baseline on test";

/** The dialog as the model's page holds it: mounted always, its button while the version is active. */
function Page({ inUse }: { inUse: readonly CampaignOut[] }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const read = useQuery({
    queryKey: DETAIL,
    queryFn: () => Promise.resolve({ success: true, data: ACTIVE }),
    enabled: false,
  });
  const model = (read.data?.data ?? ACTIVE) as ModelVersionDetailOut;
  return (
    <>
      <h1 ref={heading} tabIndex={-1}>
        {model.label} {model.status}
      </h1>
      <DemoteDialog
        model={model}
        offered={model.status === "active"}
        inUse={inUse}
        returnFocus={heading}
      />
    </>
  );
}

function renderDialog(inUse: readonly CampaignOut[] = []) {
  const client = new QueryClient({
    defaultOptions: { mutations: { retry: 0 } },
  });
  client.setQueryData(DETAIL, { success: true, data: ACTIVE });
  for (const key of CHANGED) {
    client.setQueryData(key, { data: null });
  }
  const view = render(
    <QueryClientProvider client={client}>
      <Page inUse={inUse} />
    </QueryClientProvider>,
  );
  return { client, view };
}

async function open(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Demote" }));
  return screen.findByTestId("demote-dialog");
}

function submit(dialog: HTMLElement): HTMLElement {
  return within(dialog).getByRole("button", { name: "Demote to candidate" });
}

describe("DemoteDialog", () => {
  beforeEach(() => {
    mocks.demote.mockReset();
  });

  it("refuses a short reason before calling the API", async () => {
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);

    await user.type(within(dialog).getByLabelText("Reason"), "nope");
    await user.click(submit(dialog));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "A reason is at least 10 characters",
    );
    expect(mocks.demote).not.toHaveBeenCalled();
  });

  it("demotes with the reason, shows the version a candidate at once, and moves focus to the heading", async () => {
    const demoted = candidate();
    mocks.demote.mockResolvedValue({ success: true, data: demoted });
    const user = userEvent.setup();
    const { client } = renderDialog();
    const dialog = await open(user);
    await user.type(within(dialog).getByLabelText("Reason"), REASON);

    await user.click(submit(dialog));

    await vi.waitFor(() =>
      expect(screen.queryByTestId("demote-dialog")).toBeNull(),
    );
    expect(mocks.demote).toHaveBeenCalledWith({
      path: { model_id: "m9" },
      body: { reason: REASON },
    });
    expect(client.getQueryData(DETAIL)).toEqual({
      success: true,
      data: demoted,
    });
    for (const key of CHANGED) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(screen.queryByRole("button", { name: "Demote" })).toBeNull();
    await vi.waitFor(() =>
      expect(screen.getByRole("heading", { level: 1 })).toHaveFocus(),
    );
  });

  it("warns, and explains the refusal, while campaigns still use the model, naming them", async () => {
    mocks.demote.mockRejectedValueOnce(refused("model_in_use", "In use"));
    const user = userEvent.setup();
    const inUse = [
      campaignUsing(),
      campaignUsing({ id: "c2", product_name: "Platinum Card" }),
    ];
    const { client } = renderDialog(inUse);
    const dialog = await open(user);

    expect(within(dialog).getByTestId("demote-in-use")).toHaveTextContent(
      "Gold Card · Default and Platinum Card · Default score with this model now",
    );
    // Each links to its page, where it is given another model.
    expect(
      within(within(dialog).getByTestId("demote-in-use"))
        .getAllByRole("link")
        .map((link) => [link.textContent, link.getAttribute("href")]),
    ).toEqual([
      ["Gold Card · Default", "/campaigns/c1"],
      ["Platinum Card · Default", "/campaigns/c2"],
    ]);
    await user.type(within(dialog).getByLabelText("Reason"), REASON);
    await user.click(submit(dialog));

    expect(
      await within(dialog).findByTestId("demote-notice"),
    ).toHaveTextContent(
      "Gold Card · Default and Platinum Card · Default still score with this model. Give each of them a new policy version with another model, then demote it.",
    );
    // The page reads the campaigns that use it again, and the model.
    for (const key of [...CHANGED, DETAIL]) {
      expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    }
    expect(screen.getByTestId("demote-dialog")).toBeInTheDocument();
  });

  it("explains a refusal for a version that is not active any more", async () => {
    mocks.demote.mockRejectedValueOnce(refused("model_not_active", "No"));
    const user = userEvent.setup();
    renderDialog();
    const dialog = await open(user);
    await user.type(within(dialog).getByLabelText("Reason"), REASON);

    await user.click(submit(dialog));

    expect(
      await within(dialog).findByTestId("demote-notice"),
    ).toHaveTextContent(/this one is not active any more/);
  });

  it("starts afresh when opened again", async () => {
    mocks.demote.mockRejectedValueOnce(refused("model_not_active", "No"));
    const user = userEvent.setup();
    renderDialog();
    let dialog = await open(user);
    await user.type(within(dialog).getByLabelText("Reason"), REASON);
    await user.click(submit(dialog));
    await within(dialog).findByText(/not active any more/);

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    dialog = await open(user);

    expect(within(dialog).getByTestId("demote-notice")).toBeEmptyDOMElement();
    expect(within(dialog).getByLabelText("Reason")).toHaveValue("");
  });
});

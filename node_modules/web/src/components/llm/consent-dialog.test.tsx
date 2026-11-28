import {
  egressConsentsListQueryKey,
  llmCredentialsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  CURRENT_STATEMENT_VERSION,
  consent,
  HOST,
  refusal,
  STATEMENT,
} from "@/test/llm";

const mocks = vi.hoisted(() => ({ grant: vi.fn(), revoke: vi.fn() }));

vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    egressConsentsGrantMutation: () => ({
      mutationFn: (o: unknown) => mocks.grant(o),
    }),
    egressConsentsRevokeMutation: () => ({
      mutationFn: (o: unknown) => mocks.revoke(o),
    }),
  };
});

import { ConsentDialog } from "./consent-dialog";

const CONSENTS = egressConsentsListQueryKey();
const CREDENTIALS = llmCredentialsListQueryKey();

function renderDialog(
  current: ReturnType<typeof consent> | null,
  statement = STATEMENT,
  provider = "openai_compatible",
) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  client.setQueryData(CONSENTS, { success: true, data: { items: [] } });
  client.setQueryData(CREDENTIALS, { success: true, data: [] });
  render(
    <QueryClientProvider client={client}>
      <ConsentDialog
        host={HOST}
        provider={provider}
        consent={current}
        slug="lab"
        statement={statement}
        statementVersion={CURRENT_STATEMENT_VERSION}
      />
    </QueryClientProvider>,
  );
  return client;
}

async function open(user: ReturnType<typeof userEvent.setup>, name: RegExp) {
  await user.click(screen.getByRole("button", { name }));
  return screen.findByTestId("consent-dialog");
}

describe("ConsentDialog", () => {
  beforeEach(() => {
    mocks.grant.mockReset();
    mocks.revoke.mockReset();
  });

  it("names the host and shows the API's statement as it is written, in plain text, with what revoking does", async () => {
    const user = userEvent.setup();
    renderDialog(null, `${STATEMENT}\n<b>not markup</b>`);
    const dialog = await open(user, /Grant consent for llm-stub:8090/);

    expect(
      within(dialog).getByRole("heading", {
        name: "Send customers' words to llm-stub:8090?",
      }),
    ).toBeInTheDocument();
    const statement = within(dialog).getByTestId("consent-statement");
    expect(statement).toHaveTextContent(
      "What you consent to, for llm-stub:8090:",
    );
    expect(
      within(dialog).getByTestId("consent-statement-text").textContent,
    ).toBe(`${STATEMENT}\n<b>not markup</b>`);
    expect(dialog.querySelector("b")).toBeNull();
    expect(statement).toHaveTextContent(
      "Revoking consent stops calls to this host at once",
    );
    expect(dialog).toHaveTextContent("Statement version 4.");
    // Version 4 says what a provider keeps of a batch, as the API wrote it.
    expect(dialog).toHaveTextContent(
      "the provider keeps the batch's results for its own retention period",
    );
    expect(within(dialog).queryByTestId("consent-outdated")).toBeNull();
  });

  it("grants nothing while the statement is unread", async () => {
    const user = userEvent.setup();
    renderDialog(null, "");
    const dialog = await open(user, /Grant consent/);
    await user.type(
      within(dialog).getByLabelText("Type lab to consent"),
      "lab",
    );

    expect(
      within(dialog).getByTestId("consent-no-statement"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByRole("button", { name: "Grant consent" }),
    ).toBeDisabled();
  });

  it("asks for consent again when the grant was given to an earlier statement", async () => {
    mocks.grant.mockResolvedValue({ success: true, data: consent() });
    const user = userEvent.setup();
    // Given under version 3: version 4 is another statement, so it asks again.
    renderDialog(consent({ stands: false, statement_version: 3 }));
    const dialog = await open(user, /Grant consent for llm-stub:8090/);

    expect(dialog).toHaveAttribute("data-state", "outdated");
    expect(within(dialog).getByTestId("consent-outdated")).toHaveTextContent(
      "consent was given to an earlier statement, so it no longer counts",
    );
    expect(within(dialog).getByTestId("consent-byline")).toHaveTextContent(
      /statement v3$/,
    );
    await user.type(
      within(dialog).getByLabelText("Type lab to consent"),
      "lab",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Grant consent" }),
    );
    await waitFor(() =>
      expect(mocks.grant).toHaveBeenCalledWith({
        body: { host: HOST, slug: "lab", provider: "openai_compatible" },
      }),
    );
  });

  it("grants only once the organization's slug is typed, and marks the consents and credentials stale", async () => {
    mocks.grant.mockResolvedValue({ success: true, data: consent() });
    const user = userEvent.setup();
    const client = renderDialog(null);
    const dialog = await open(user, /Grant consent/);
    const button = within(dialog).getByRole("button", {
      name: "Grant consent",
    });
    const field = within(dialog).getByLabelText("Type lab to consent");

    expect(button).toBeDisabled();
    await user.type(field, "La");
    expect(button).toBeDisabled();
    await user.clear(field);
    await user.type(field, "lab");
    expect(button).toBeEnabled();
    await user.click(button);

    await waitFor(() =>
      expect(mocks.grant).toHaveBeenCalledWith({
        body: { host: HOST, slug: "lab", provider: "openai_compatible" },
      }),
    );
    await waitFor(() =>
      expect(screen.queryByTestId("consent-dialog")).not.toBeInTheDocument(),
    );
    expect(client.getQueryState(CONSENTS)?.isInvalidated).toBe(true);
    expect(client.getQueryState(CREDENTIALS)?.isInvalidated).toBe(true);
  });

  it("records the grant under the provider the host's credentials name", async () => {
    mocks.grant.mockResolvedValue({
      success: true,
      data: consent({ provider: "anthropic" }),
    });
    const user = userEvent.setup();
    renderDialog(null, STATEMENT, "anthropic");
    const dialog = await open(user, /Grant consent/);
    await user.type(
      within(dialog).getByLabelText("Type lab to consent"),
      "lab",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Grant consent" }),
    );

    await waitFor(() =>
      expect(mocks.grant).toHaveBeenCalledWith({
        body: { host: HOST, slug: "lab", provider: "anthropic" },
      }),
    );
  });

  it("shows the API's slug refusal at the field, and keeps the dialog open", async () => {
    mocks.grant.mockRejectedValue(refusal("slug_mismatch"));
    const user = userEvent.setup();
    renderDialog(null);
    const dialog = await open(user, /Grant consent/);
    await user.type(
      within(dialog).getByLabelText("Type lab to consent"),
      "lab",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Grant consent" }),
    );

    expect(
      await within(dialog).findByText(/not your organization's slug/),
    ).toBeInTheDocument();
    expect(screen.getByTestId("consent-dialog")).toBeInTheDocument();
  });

  it("words a host the allowlist no longer lists", async () => {
    mocks.grant.mockRejectedValue(refusal("host_not_allowed"));
    const user = userEvent.setup();
    renderDialog(null);
    const dialog = await open(user, /Grant consent/);
    await user.type(
      within(dialog).getByLabelText("Type lab to consent"),
      "lab",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Grant consent" }),
    );

    expect(
      await within(dialog).findByTestId("consent-notice"),
    ).toHaveTextContent(/allowlist does not list this host/);
  });

  it("shows a granted consent with who granted it, and revokes it at once without a slug", async () => {
    mocks.revoke.mockResolvedValue({
      success: true,
      data: consent({ action: "revoked", granted: false }),
    });
    const user = userEvent.setup();
    const client = renderDialog(consent());
    const dialog = await open(user, /Review consent for llm-stub:8090/);

    expect(
      within(dialog).getByRole("heading", {
        name: "Consent to send text to llm-stub:8090",
      }),
    ).toBeInTheDocument();
    expect(within(dialog).getByTestId("consent-byline")).toHaveTextContent(
      /^Granted by owner@lab\.test, /,
    );
    expect(
      within(dialog).queryByLabelText(/to consent/),
    ).not.toBeInTheDocument();
    await user.click(
      within(dialog).getByRole("button", { name: "Revoke consent" }),
    );

    await waitFor(() =>
      expect(mocks.revoke).toHaveBeenCalledWith({ body: { host: HOST } }),
    );
    await waitFor(() =>
      expect(screen.queryByTestId("consent-dialog")).not.toBeInTheDocument(),
    );
    expect(client.getQueryState(CONSENTS)?.isInvalidated).toBe(true);
  });

  it("offers a grant again after a revocation, naming who revoked it", async () => {
    const user = userEvent.setup();
    renderDialog(consent({ action: "revoked", granted: false }));
    const dialog = await open(user, /Grant consent for llm-stub:8090/);

    expect(within(dialog).getByTestId("consent-byline")).toHaveTextContent(
      /^Revoked by owner@lab\.test, /,
    );
    expect(
      within(dialog).getByLabelText("Type lab to consent"),
    ).toBeInTheDocument();
  });
});

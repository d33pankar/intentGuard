import { llmCredentialsListQueryKey } from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  CURRENT_STATEMENT_VERSION,
  consent,
  credential,
  HOST,
  refusal,
  STATEMENT,
} from "@/test/llm";

const mocks = vi.hoisted(() => ({
  credentials: vi.fn(),
  consents: vi.fn(),
  test: vi.fn(),
  revoke: vi.fn(),
  grant: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
}));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    llmCredentialsListOptions: () => ({
      ...actual.llmCredentialsListOptions(),
      queryFn: () => mocks.credentials(),
    }),
    egressConsentsListOptions: () => ({
      ...actual.egressConsentsListOptions(),
      queryFn: () => mocks.consents(),
    }),
    llmCredentialsTestMutation: () => ({
      mutationFn: (o: unknown) => mocks.test(o),
    }),
    llmCredentialsRevokeMutation: () => ({
      mutationFn: (o: unknown) => mocks.revoke(o),
    }),
    egressConsentsGrantMutation: () => ({
      mutationFn: (o: unknown) => mocks.grant(o),
    }),
  };
});

import { LlmProvidersPanel } from "./llm-providers-panel";

interface Rights {
  canManage?: boolean;
  canConsent?: boolean;
  canRegisterScorer?: boolean;
}

const OWNER: Rights = {
  canManage: true,
  canConsent: true,
  canRegisterScorer: true,
};
const ADMIN: Rights = {
  canManage: true,
  canConsent: false,
  canRegisterScorer: true,
};

function renderPanel(rights: Rights) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  render(
    <QueryClientProvider client={client}>
      <LlmProvidersPanel
        canManage={rights.canManage ?? false}
        canConsent={rights.canConsent ?? false}
        canRegisterScorer={rights.canRegisterScorer ?? false}
        slug="lab"
      />
    </QueryClientProvider>,
  );
  return client;
}

async function rowOf(label: string) {
  const rows = await screen.findAllByTestId("llm-credential-row");
  const row = rows.find((r) => r.getAttribute("data-label") === label);
  if (!row) {
    throw new Error(`no row for ${label}`);
  }
  return row;
}

describe("LlmProvidersPanel", () => {
  beforeEach(() => {
    for (const mock of Object.values(mocks)) {
      mock.mockReset();
    }
    mocks.credentials.mockResolvedValue({
      success: true,
      data: [
        credential(),
        credential({
          id: "k2",
          label: "Old key",
          status: "revoked",
          secret_prefix: "",
          revoked_at: "2026-11-23T12:00:00Z",
          last_error_code: "llm_auth",
          consent_granted: false,
          host: "api.example.com:443",
        }),
      ],
    });
    mocks.consents.mockResolvedValue({
      success: true,
      data: {
        items: [consent()],
        statement: STATEMENT,
        statement_version: CURRENT_STATEMENT_VERSION,
        allowed_hosts: [],
      },
    });
  });

  it("reads nothing for a member who does not manage credentials, and says who does", () => {
    renderPanel({});

    expect(
      screen.getByText(/LLM providers are managed by owners and admins/),
    ).toBeInTheDocument();
    expect(screen.queryByTestId("llm-credential-form")).not.toBeInTheDocument();
    expect(mocks.credentials).not.toHaveBeenCalled();
    expect(mocks.consents).not.toHaveBeenCalled();
  });

  it("lists each credential's host, model, prefix, status, usage, consent and last error", async () => {
    renderPanel(OWNER);
    const active = await rowOf("Stub provider");

    expect(
      within(active).getByTestId("llm-credential-status"),
    ).toHaveTextContent("Active");
    expect(within(active).getByTestId("llm-host")).toHaveTextContent(HOST);
    expect(active).toHaveTextContent("stub-model");
    expect(active).toHaveTextContent("OpenAI-compatible");
    expect(within(active).getByTestId("llm-secret-prefix")).toHaveTextContent(
      "stub…",
    );
    expect(
      within(active).getByTestId("llm-credential-usage"),
    ).toHaveTextContent("3 of 200 calls today (UTC)");
    expect(
      within(active).getByTestId("llm-credential-consent"),
    ).toHaveTextContent("An owner consented");
    expect(
      within(active).getByTestId("llm-credential-error"),
    ).toHaveTextContent("None");

    const revoked = await rowOf("Old key");
    expect(
      within(revoked).getByTestId("llm-credential-status"),
    ).toHaveTextContent("Revoked");
    expect(within(revoked).getByTestId("llm-secret-prefix")).toHaveTextContent(
      "erased",
    );
    expect(
      within(revoked).getByTestId("llm-credential-error"),
    ).toHaveTextContent(
      "The provider refused the secret (401 or 403). llm_auth",
    );
    // A revoked credential is kept for the record, with nothing to do.
    expect(within(revoked).queryByRole("button")).not.toBeInTheDocument();
  });

  it("tests a credential and shows the outcome and the latency, reading the list again", async () => {
    mocks.test.mockResolvedValue({
      success: true,
      data: {
        outcome: "ok",
        latency_ms: 87,
        status_code: 200,
        llm_call_id: "c1",
      },
    });
    const user = userEvent.setup();
    const client = renderPanel(OWNER);
    const row = await rowOf("Stub provider");

    await user.click(
      within(row).getByRole("button", { name: "Test Stub provider" }),
    );

    const result = await within(row).findByText(
      "Answered in 87 ms (HTTP 200).",
    );
    expect(result).toHaveAttribute("data-outcome", "ok");
    expect(mocks.test).toHaveBeenCalledWith({ path: { credential_id: "k1" } });
    await waitFor(() =>
      expect(
        client.getQueryState(llmCredentialsListQueryKey())?.dataUpdateCount,
      ).toBe(2),
    );
  });

  it("shows a failed test's outcome, and a test refused before anything was sent", async () => {
    mocks.test
      .mockResolvedValueOnce({
        success: true,
        data: {
          outcome: "auth",
          latency_ms: 12,
          status_code: 401,
          llm_call_id: "c2",
        },
      })
      .mockRejectedValueOnce(refusal("llm_daily_cap_reached"));
    const user = userEvent.setup();
    renderPanel(OWNER);
    const row = await rowOf("Stub provider");
    const button = within(row).getByRole("button", {
      name: "Test Stub provider",
    });

    await user.click(button);
    expect(await within(row).findByTestId("llm-test-result")).toHaveTextContent(
      "Credential refused in 12 ms (HTTP 401): the provider refused the secret",
    );
    await user.click(button);
    await waitFor(() =>
      expect(within(row).getByTestId("llm-test-result")).toHaveTextContent(
        /daily request cap: nothing was sent/,
      ),
    );
  });

  it("revokes a credential only after asking", async () => {
    mocks.revoke.mockResolvedValue({
      success: true,
      data: credential({ status: "revoked" }),
    });
    const user = userEvent.setup();
    renderPanel(OWNER);
    const row = await rowOf("Stub provider");

    await user.click(
      within(row).getByRole("button", { name: "Revoke Stub provider" }),
    );
    const dialog = await screen.findByTestId("revoke-credential-dialog");
    expect(dialog).toHaveTextContent("Revoke Stub provider?");
    expect(dialog).toHaveTextContent(
      "every call through it is refused from now on",
    );
    expect(mocks.revoke).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole("button", { name: "Keep it" }));
    await waitFor(() =>
      expect(
        screen.queryByTestId("revoke-credential-dialog"),
      ).not.toBeInTheDocument(),
    );
    expect(mocks.revoke).not.toHaveBeenCalled();

    await user.click(
      within(row).getByRole("button", { name: "Revoke Stub provider" }),
    );
    await user.click(
      within(await screen.findByTestId("revoke-credential-dialog")).getByRole(
        "button",
        {
          name: "Revoke credential",
        },
      ),
    );
    await waitFor(() =>
      expect(mocks.revoke).toHaveBeenCalledWith({
        path: { credential_id: "k1" },
      }),
    );
  });

  it("offers a scorer only from an active credential whose host has consent, to a research manager", async () => {
    mocks.credentials.mockResolvedValue({
      success: true,
      data: [
        credential(),
        credential({
          id: "k3",
          label: "No consent yet",
          consent_granted: false,
        }),
      ],
    });
    renderPanel(OWNER);

    expect(
      within(await rowOf("Stub provider")).getByRole("button", {
        name: "Create a scorer from Stub provider",
      }),
    ).toBeInTheDocument();
    expect(
      within(await rowOf("No consent yet")).queryByRole("button", {
        name: /Create a scorer/,
      }),
    ).not.toBeInTheDocument();
  });

  it("offers no scorer without research.manage", async () => {
    renderPanel({ ...OWNER, canRegisterScorer: false });

    expect(
      within(await rowOf("Stub provider")).queryByRole("button", {
        name: /Create a scorer/,
      }),
    ).not.toBeInTheDocument();
  });

  it("lists each host's consent with who set it; an owner may open the dialog", async () => {
    renderPanel(OWNER);
    const card = await screen.findByTestId("llm-consents");
    const rows = await within(card).findAllByTestId("consent-row");

    expect(rows.map((r) => r.getAttribute("data-host"))).toEqual([
      HOST,
      "api.example.com:443",
    ]);
    expect(within(rows[0]).getByTestId("consent-state")).toHaveTextContent(
      "Granted",
    );
    expect(within(rows[0]).getByTestId("consent-row-byline")).toHaveTextContent(
      /^Granted by owner@lab\.test/,
    );
    expect(within(rows[1]).getByTestId("consent-state")).toHaveTextContent(
      "No consent",
    );
    expect(
      within(rows[0]).getByRole("button", {
        name: `Review consent for ${HOST}`,
      }),
    ).toBeInTheDocument();
    expect(
      within(rows[1]).getByRole("button", {
        name: "Grant consent for api.example.com:443",
      }),
    ).toBeInTheDocument();
  });

  it("shows a host whose consent was given to an earlier statement as needing consent again, and hands the dialog the API's statement", async () => {
    mocks.consents.mockResolvedValue({
      success: true,
      data: {
        // Given under version 3, before a provider's batch retention was said.
        items: [consent({ stands: false, statement_version: 3 })],
        statement: STATEMENT,
        statement_version: CURRENT_STATEMENT_VERSION,
        allowed_hosts: [],
      },
    });
    const user = userEvent.setup();
    renderPanel(OWNER);
    const card = await screen.findByTestId("llm-consents");
    const [row] = await within(card).findAllByTestId("consent-row");

    expect(row).toHaveAttribute("data-state", "outdated");
    expect(within(row).getByTestId("consent-state")).toHaveTextContent(
      "Needs consent again (the statement changed)",
    );
    await user.click(
      within(row).getByRole("button", { name: `Grant consent for ${HOST}` }),
    );
    const dialog = await screen.findByTestId("consent-dialog");
    expect(
      within(dialog).getByTestId("consent-statement-text"),
    ).toHaveTextContent(STATEMENT);
    expect(dialog).toHaveTextContent("Statement version 4.");
    // Who consented, and under which statement: version 3, not the one shown.
    expect(within(dialog).getByTestId("consent-byline")).toHaveTextContent(
      /statement v3$/,
    );
  });

  it("names each credential's provider, and records a grant under the provider of the host's credential", async () => {
    mocks.credentials.mockResolvedValue({
      success: true,
      data: [
        credential({
          id: "k3",
          label: "Claude",
          provider: "anthropic",
          host: "api.anthropic.com:443",
          base_url: "https://api.anthropic.com",
          model: "claude-model",
          consent_granted: false,
        }),
        credential({
          id: "k4",
          label: "Gemini",
          provider: "google",
          host: "generativelanguage.googleapis.com:443",
          base_url: "https://generativelanguage.googleapis.com",
          model: "gemini-model",
          consent_granted: false,
        }),
      ],
    });
    mocks.consents.mockResolvedValue({
      success: true,
      data: {
        items: [],
        statement: STATEMENT,
        statement_version: CURRENT_STATEMENT_VERSION,
        allowed_hosts: [],
      },
    });
    mocks.grant.mockResolvedValue({ success: true, data: consent() });
    const user = userEvent.setup();
    renderPanel(OWNER);

    const claude = await rowOf("Claude");
    expect(
      within(claude).getByTestId("llm-credential-provider"),
    ).toHaveTextContent("Anthropic");
    expect(
      within(await rowOf("Gemini")).getByTestId("llm-credential-provider"),
    ).toHaveTextContent("Google");

    await user.click(
      await screen.findByRole("button", {
        name: "Grant consent for api.anthropic.com:443",
      }),
    );
    const dialog = await screen.findByTestId("consent-dialog");
    await user.type(
      within(dialog).getByLabelText("Type lab to consent"),
      "lab",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Grant consent" }),
    );

    await waitFor(() =>
      expect(mocks.grant).toHaveBeenCalledWith({
        body: {
          host: "api.anthropic.com:443",
          slug: "lab",
          provider: "anthropic",
        },
      }),
    );
  });

  it("lets an admin read the consents, but not grant or revoke them", async () => {
    renderPanel(ADMIN);
    const card = await screen.findByTestId("llm-consents");
    await within(card).findAllByTestId("consent-row");

    expect(card).toHaveTextContent("Only an owner grants or revokes consent.");
    expect(within(card).queryByRole("button")).not.toBeInTheDocument();
    // An admin still manages credentials.
    expect(screen.getByTestId("llm-credential-form")).toBeInTheDocument();
  });
});

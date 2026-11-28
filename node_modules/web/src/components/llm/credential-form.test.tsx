import {
  auditEventsListQueryKey,
  llmCredentialsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { credential, refusal } from "@/test/llm";

const mocks = vi.hoisted(() => ({ create: vi.fn() }));

vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    llmCredentialsCreate: (options: unknown) => mocks.create(options),
  };
});

import { CredentialForm } from "./credential-form";

// Invented for the test; the canary every assertion looks for.
const SECRET = "sk-test-canary-4f2a9c"; // gitleaks:allow (made up)

const LIST = llmCredentialsListQueryKey();
const TRAIL = auditEventsListQueryKey({
  query: { subject_type: "llm_credential" },
});

function renderForm() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  client.setQueryData(LIST, { success: true, data: [] });
  client.setQueryData(TRAIL, { success: true, data: { items: [] } });
  const view = render(
    <QueryClientProvider client={client}>
      <CredentialForm />
    </QueryClientProvider>,
  );
  return { client, ...view };
}

function secretField(): HTMLInputElement {
  return screen.getByLabelText("Secret") as HTMLInputElement;
}

async function fill(user: ReturnType<typeof userEvent.setup>, secret = SECRET) {
  await user.type(screen.getByLabelText("Label"), "Stub provider");
  await user.type(screen.getByLabelText("Base URL"), "http://llm-stub:8090/v1");
  await user.type(screen.getByLabelText("Model id"), "stub-model");
  if (secret) {
    await user.type(secretField(), secret);
  }
}

/** Whether the secret shows anywhere in the page, or in what the form library holds. */
function leaked(container: HTMLElement): boolean {
  return (
    container.innerHTML.includes(SECRET) ||
    document.body.innerHTML.includes(SECRET)
  );
}

describe("CredentialForm", () => {
  beforeEach(() => {
    mocks.create.mockReset();
  });

  it("keeps the secret out of the URL, password managers and autofill", () => {
    renderForm();
    const field = secretField();

    // No name: a native submission never carries it.
    expect(field).not.toHaveAttribute("name");
    // Not a password field, which a browser would save and fill into the sign-in form.
    expect(field).toHaveAttribute("type", "text");
    expect(field).toHaveAttribute("autocomplete", "off");
    expect(field).toHaveAttribute("spellcheck", "false");
    expect(field).toHaveAttribute("data-1p-ignore");
    expect(field).toHaveAttribute("data-lpignore", "true");
    expect(field.closest("form")).toHaveAttribute("method", "post");
  });

  it("sends the secret in the body once, empties the field at once, and never renders it", async () => {
    let answer: (value: unknown) => void = () => {};
    mocks.create.mockImplementation(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );
    const user = userEvent.setup();
    const { client, container } = renderForm();
    await fill(user);

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    // While the request is in flight the field is already empty.
    await waitFor(() => expect(mocks.create).toHaveBeenCalledTimes(1));
    expect(secretField().value).toBe("");
    expect(mocks.create).toHaveBeenCalledWith({
      body: {
        label: "Stub provider",
        provider: "openai_compatible",
        base_url: "http://llm-stub:8090/v1",
        model: "stub-model",
        daily_request_cap: 200,
        secret: SECRET,
      },
      throwOnError: true,
    });
    // The mutation's variables hold the other fields only.
    const variables = client
      .getMutationCache()
      .getAll()
      .map((m) => JSON.stringify(m.state.variables));
    expect(variables.join("")).not.toContain(SECRET);

    answer({ data: { success: true, data: credential() } });

    expect(await screen.findByTestId("llm-credential-added")).toHaveTextContent(
      "Added Stub provider. Its secret is sealed and is never shown again",
    );
    // The form is cleared, and the secret is nowhere on the page.
    expect(screen.getByLabelText("Label")).toHaveValue("");
    expect(screen.getByLabelText("Base URL")).toHaveValue("");
    expect(screen.getByLabelText("Model id")).toHaveValue("");
    expect(secretField().value).toBe("");
    expect(leaked(container)).toBe(false);
    // The list and the audit trail are read again.
    expect(client.getQueryState(LIST)?.isInvalidated).toBe(true);
    expect(client.getQueryState(TRAIL)?.isInvalidated).toBe(true);
  });

  it("empties the secret after a refusal too, keeping the other fields, and asks for it again", async () => {
    mocks.create.mockRejectedValue(
      refusal("host_not_allowed", [{ field: "base_url", message: "x" }]),
    );
    const user = userEvent.setup();
    const { container } = renderForm();
    await fill(user);

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    expect(
      await screen.findByText(/not on the operator's allowlist of LLM hosts/),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Base URL")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    expect(screen.getByLabelText("Label")).toHaveValue("Stub provider");
    expect(secretField().value).toBe("");
    expect(leaked(container)).toBe(false);
  });

  it.each([
    [
      "llm_unavailable",
      [],
      "llm-credential-notice",
      /operator has not configured its credentials keys/,
    ],
    [
      "credential_label_taken",
      [{ field: "label", message: "is taken" }],
      null,
      /Another credential of your organization has this label/,
    ],
    [
      "endpoint_invalid",
      [
        {
          field: "base_url",
          message: "The endpoint takes no query string and no fragment",
        },
      ],
      null,
      /breaks a rule of LLM endpoints: The endpoint takes no query string/,
    ],
    [
      "invalid_input",
      [{ field: "secret", message: "at most 4096 printable characters" }],
      null,
      /A secret is printable characters without spaces/,
    ],
    ["rate_limited", [], "llm-credential-notice", /rate_limited title/],
  ] as const)("words a %s refusal", async (code, fields, testId, text) => {
    mocks.create.mockRejectedValue(refusal(code, [...fields]));
    const user = userEvent.setup();
    renderForm();
    await fill(user);

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    if (testId) {
      await waitFor(() =>
        expect(screen.getByTestId(testId)).toHaveTextContent(text),
      );
    } else {
      expect(await screen.findByText(text)).toBeInTheDocument();
    }
  });

  it("refuses a secret with a space before sending anything, without repeating it", async () => {
    const user = userEvent.setup();
    const { container } = renderForm();
    await fill(user, "sk-two words");

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    expect(
      await screen.findByText(
        "A secret is printable characters without spaces.",
      ),
    ).toBeInTheDocument();
    expect(mocks.create).not.toHaveBeenCalled();
    expect(secretField().value).toBe("");
    expect(container.innerHTML).not.toContain("two words");
  });

  it("sends a blank secret for an endpoint that takes no key", async () => {
    mocks.create.mockResolvedValue({
      data: { success: true, data: credential() },
    });
    const user = userEvent.setup();
    renderForm();
    await fill(user, "");

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith(
        expect.objectContaining({
          body: expect.objectContaining({ secret: "" }),
        }),
      ),
    );
  });

  it("offers OpenAI-compatible, Anthropic and Google, and starts on OpenAI-compatible with no URL", () => {
    renderForm();
    const provider = screen.getByLabelText("Provider") as HTMLSelectElement;

    expect(
      within(provider)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["OpenAI-compatible", "Anthropic", "Google"]);
    expect(provider.value).toBe("openai_compatible");
    expect(screen.getByLabelText("Base URL")).toHaveValue("");
    expect(screen.getByTestId("llm-base-url-help")).toHaveTextContent(
      "Requests go to /chat/completions under it.",
    );
  });

  it.each([
    ["anthropic", "https://api.anthropic.com"],
    ["google", "https://generativelanguage.googleapis.com"],
  ])("fills in %s's endpoint when it is chosen, which stays editable", async (value, url) => {
    const user = userEvent.setup();
    renderForm();

    await user.selectOptions(screen.getByLabelText("Provider"), value);

    const field = screen.getByLabelText("Base URL");
    expect(field).toHaveValue(url);
    expect(screen.getByTestId("llm-base-url-help")).toHaveTextContent(
      "The vendor's own API endpoint, filled in for you",
    );
    expect(
      screen.getByText(/Required: .* takes no request without a key/),
    ).toBeInTheDocument();
    // Editable: a gateway the operator lists.
    await user.clear(field);
    await user.type(field, "https://gateway.example.com");
    expect(field).toHaveValue("https://gateway.example.com");
  });

  it("changes the endpoint with the provider, but never replaces one the member typed", async () => {
    const user = userEvent.setup();
    renderForm();
    const provider = screen.getByLabelText("Provider");
    const field = screen.getByLabelText("Base URL");

    await user.selectOptions(provider, "anthropic");
    await user.selectOptions(provider, "google");
    expect(field).toHaveValue("https://generativelanguage.googleapis.com");
    // Back to a provider with no starting URL: the vendor's is cleared, not kept.
    await user.selectOptions(provider, "openai_compatible");
    expect(field).toHaveValue("");

    await user.type(field, "http://llm-stub:8090/v1");
    await user.selectOptions(provider, "anthropic");
    expect(field).toHaveValue("http://llm-stub:8090/v1");
  });

  it.each([
    ["anthropic", "Anthropic needs a key: paste its API key."],
    ["google", "Google needs a key: paste its API key."],
  ])("needs a secret for %s, and sends nothing without one", async (value, message) => {
    const user = userEvent.setup();
    renderForm();
    await user.selectOptions(screen.getByLabelText("Provider"), value);
    await user.type(screen.getByLabelText("Label"), "Vendor");
    await user.type(screen.getByLabelText("Model id"), "a-model");

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(mocks.create).not.toHaveBeenCalled();
  });

  it("sends an Anthropic credential with its provider, its endpoint and its secret", async () => {
    mocks.create.mockResolvedValue({
      data: {
        success: true,
        data: credential({ provider: "anthropic" }),
      },
    });
    const user = userEvent.setup();
    const { container } = renderForm();
    await user.selectOptions(screen.getByLabelText("Provider"), "anthropic");
    await user.type(screen.getByLabelText("Label"), "Claude");
    await user.type(screen.getByLabelText("Model id"), "claude-model");
    await user.type(secretField(), SECRET);

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        body: {
          label: "Claude",
          provider: "anthropic",
          base_url: "https://api.anthropic.com",
          model: "claude-model",
          daily_request_cap: 200,
          secret: SECRET,
        },
        throwOnError: true,
      }),
    );
    expect(await screen.findByTestId("llm-credential-added")).toBeVisible();
    expect(secretField().value).toBe("");
    expect(leaked(container)).toBe(false);
  });

  it("words the API's own refusal of a missing secret at the field", async () => {
    mocks.create.mockRejectedValue(
      refusal("invalid_input", [{ field: "secret", message: "is required" }]),
    );
    const user = userEvent.setup();
    renderForm();
    // An OpenAI-compatible form may send a blank secret; the API can still refuse it.
    await fill(user, "");

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    expect(
      await screen.findByText("This provider needs a key: paste its API key."),
    ).toBeInTheDocument();
  });

  it("checks the other fields before anything is sent", async () => {
    const user = userEvent.setup();
    renderForm();
    await user.type(secretField(), SECRET);

    await user.click(screen.getByRole("button", { name: "Add credential" }));

    expect(
      await screen.findByText("Give the credential a label"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Enter the endpoint's base URL"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Enter the provider's model id"),
    ).toBeInTheDocument();
    expect(mocks.create).not.toHaveBeenCalled();
  });
});

import {
  egressConsentsListQueryKey,
  llmCredentialsListQueryKey,
  modelsListQueryKey,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { credential, refusal } from "@/test/llm";
import { candidate } from "@/test/models";

const mocks = vi.hoisted(() => ({ create: vi.fn(), push: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mocks.push }),
}));
vi.mock("@intentguard/api-client", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@intentguard/api-client")>();
  return {
    ...actual,
    llmScorersCreateMutation: () => ({
      mutationFn: (o: unknown) => mocks.create(o),
    }),
  };
});

import { LlmScorerDialog } from "./llm-scorer-dialog";

const MODELS = modelsListQueryKey();
const CREDENTIALS = llmCredentialsListQueryKey();
const CONSENTS = egressConsentsListQueryKey();

function renderDialog() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
  for (const key of [MODELS, CREDENTIALS, CONSENTS]) {
    client.setQueryData(key, { success: true, data: [] });
  }
  render(
    <QueryClientProvider client={client}>
      <LlmScorerDialog credential={credential()} />
    </QueryClientProvider>,
  );
  return client;
}

async function submit(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    screen.getByRole("button", { name: "Create a scorer from Stub provider" }),
  );
  const dialog = await screen.findByTestId("llm-scorer-dialog");
  await user.type(within(dialog).getByLabelText("Name"), "acme-llm");
  await user.type(within(dialog).getByLabelText("Version"), "v1");
  await user.click(
    within(dialog).getByRole("button", { name: "Register candidate" }),
  );
  return dialog;
}

describe("LlmScorerDialog", () => {
  beforeEach(() => {
    mocks.create.mockReset();
    mocks.push.mockReset();
  });

  it("says what the candidate sends where, and that it never decides until promoted", async () => {
    const user = userEvent.setup();
    renderDialog();
    await user.click(
      screen.getByRole("button", {
        name: "Create a scorer from Stub provider",
      }),
    );
    const dialog = await screen.findByTestId("llm-scorer-dialog");

    expect(dialog).toHaveTextContent(
      "A candidate model that asks stub-model at llm-stub:8090 (OpenAI-compatible) through Stub provider. It never decides until it is shadowed, measured and promoted.",
    );
  });

  it("registers the candidate from the credential and opens its page", async () => {
    mocks.create.mockResolvedValue({
      success: true,
      data: candidate({ id: "m42", family: "llm" }),
    });
    const user = userEvent.setup();
    const client = renderDialog();
    await submit(user);

    await waitFor(() =>
      expect(mocks.create).toHaveBeenCalledWith({
        body: {
          credential_id: "k1",
          name: "acme-llm",
          version: "v1",
          label: "",
          description: "",
        },
      }),
    );
    await waitFor(() => expect(mocks.push).toHaveBeenCalledWith("/models/m42"));
    expect(client.getQueryState(MODELS)?.isInvalidated).toBe(true);
  });

  it("words consent_missing, and reads the credentials and consents again", async () => {
    mocks.create.mockRejectedValue(refusal("consent_missing"));
    const user = userEvent.setup();
    const client = renderDialog();
    const dialog = await submit(user);

    expect(
      await within(dialog).findByTestId("llm-scorer-notice"),
    ).toHaveTextContent(
      "No owner has consented to sending text to this credential's host. An owner grants consent under Consents on this page; then register the scorer.",
    );
    expect(mocks.push).not.toHaveBeenCalled();
    expect(client.getQueryState(CREDENTIALS)?.isInvalidated).toBe(true);
    expect(client.getQueryState(CONSENTS)?.isInvalidated).toBe(true);
  });

  it("shows a taken name and version at the version field", async () => {
    mocks.create.mockRejectedValue(refusal("model_version_taken"));
    const user = userEvent.setup();
    renderDialog();
    const dialog = await submit(user);

    expect(
      await within(dialog).findByText(
        /already has a model with this name and version/,
      ),
    ).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Version")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
  });

  it("checks the name before anything is sent", async () => {
    const user = userEvent.setup();
    renderDialog();
    await user.click(
      screen.getByRole("button", {
        name: "Create a scorer from Stub provider",
      }),
    );
    const dialog = await screen.findByTestId("llm-scorer-dialog");
    await user.type(within(dialog).getByLabelText("Name"), "Acme LLM");
    await user.type(within(dialog).getByLabelText("Version"), "v1");
    await user.click(
      within(dialog).getByRole("button", { name: "Register candidate" }),
    );

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Lowercase letters and digits joined by hyphens",
    );
    expect(mocks.create).not.toHaveBeenCalled();
  });
});

import {
  communicationsListInfiniteQueryKey,
  type ExtractOut,
} from "@intentguard/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MAX_FORM_ANSWERS, NO_WORDS } from "./ingest-values";

/*
 * The score page's channels (ADR-0034): a call's transcript, an email (a
 * `.eml` previewed by `communications_extract`, or the reply pasted) and a
 * feedback form, which goes to `communications_create`.
 */

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
const extract = vi.fn();
const upload = vi.fn();
const create = vi.fn();
// The real query-key helpers stay: the cache is seeded with the keys other screens build.
vi.mock("@intentguard/api-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@intentguard/api-client")>()),
  communicationsExtractMutation: () => ({
    mutationFn: (options: unknown) => extract(options),
  }),
  communicationsUploadMutation: () => ({
    mutationFn: (options: unknown) => upload(options),
  }),
  communicationsCreateMutation: () => ({
    mutationFn: (options: unknown) => create(options),
  }),
  productsListOptions: () => ({
    queryKey: ["products"],
    queryFn: async () => ({
      data: [
        { id: "p1", code: "gold-card", name: "Gold Card", is_archived: false },
      ],
    }),
  }),
  modelsListOptions: () => ({
    queryKey: ["models"],
    queryFn: async () => ({ data: [] }),
  }),
  campaignsListOptions: () => ({
    queryKey: ["campaigns"],
    queryFn: async () => ({ data: [] }),
  }),
}));

import { IngestForm } from "./ingest-form";

function newClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: 0 } },
  });
}

function wrap(children: ReactNode, client: QueryClient = newClient()) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

type User = ReturnType<typeof userEvent.setup>;

const SCORED = {
  success: true,
  data: { communication: { id: "c-9", status: "scored" } },
};

/** What `communications_extract` answers for a `.eml` (ADR-0034). */
const EMAIL_PREVIEW: ExtractOut = {
  fields: {
    customer_name: { value: null, found: false },
    customer_phone: { value: null, found: false },
    customer_email: { value: "asha@example.com", found: true },
    customer_address: { value: null, found: false },
    product_id: { value: "gold-card", found: true },
    product_name: { value: null, found: false },
    date_of_call: { value: "2026-11-20", found: true },
  },
  missing: ["customer_name", "customer_phone"],
  scope: "full",
  customer_turns: 0,
  body_chars: 40,
  email: {
    sender: "asha@example.com",
    sent_at: "2026-11-20T09:30:00Z",
    reply_chars: 33,
    subject_scored: false,
    attachments: 2,
    quoted_lines: 3,
    has_message_id: true,
  },
};

function emlFile(): File {
  return new File(
    ["From: Asha <asha@example.com>\r\n\r\nYes, send me the details."],
    "reply.eml",
    { type: "message/rfc822" },
  );
}

function emailField() {
  return screen.getByLabelText("Customer email");
}

async function openChannel(user: User, name: string) {
  await user.click(screen.getByRole("tab", { name }));
  expect(screen.getByRole("tab", { name })).toHaveAttribute(
    "aria-selected",
    "true",
  );
}

async function chooseProduct(user: User) {
  await screen.findByRole("option", { name: /gold card/i });
  await user.selectOptions(screen.getByLabelText(/^product/i), "gold-card");
}

function submit(user: User) {
  return user.click(
    screen.getByRole("button", { name: /score the communication/i }),
  );
}

describe("IngestForm channels", () => {
  beforeEach(() => {
    push.mockReset();
    extract.mockReset();
    upload.mockReset();
    create.mockReset();
  });

  it("offers Call, Email and Feedback form, a call first, and keeps each tab's text on a switch", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    const tabs = within(screen.getByRole("tablist", { name: "Channel" }));
    expect(tabs.getAllByRole("tab").map((t) => t.textContent)).toEqual([
      "Call",
      "Email",
      "Feedback form",
    ]);
    expect(screen.getByRole("tab", { name: "Call" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByText("Call transcript")).toBeVisible();
    await user.type(
      screen.getByLabelText(/or paste the transcript/i),
      "Customer: Yes",
    );

    await openChannel(user, "Email");
    expect(screen.getByText("Email reply")).toBeVisible();
    expect(screen.getByLabelText(/transcript file/i)).not.toBeVisible();
    expect(screen.getByLabelText(/message file/i)).toHaveAttribute(
      "accept",
      ".eml,message/rfc822",
    );
    // Only what the customer wrote: our own email is a contact attempt.
    expect(screen.getByTestId("ingest-email")).toHaveTextContent(
      "an email we sent them is a contact attempt",
    );
    expect(screen.getByLabelText(/date sent/i)).toBeInTheDocument();
    await user.type(
      screen.getByLabelText(/or paste the customer's reply/i),
      "Yes, please.",
    );

    await openChannel(user, "Feedback form");
    expect(screen.getByLabelText(/^rating/i)).toBeVisible();
    expect(screen.getByTestId("ingest-form-channel")).toHaveTextContent(
      "The rating is stored as a number beside them and never scored",
    );

    // Back on each text tab: what was pasted there is still there.
    await openChannel(user, "Call");
    expect(screen.getByLabelText(/or paste the transcript/i)).toHaveValue(
      "Customer: Yes",
    );
    await openChannel(user, "Email");
    expect(screen.getByLabelText(/or paste the customer's reply/i)).toHaveValue(
      "Yes, please.",
    );
    expect(upload).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
  });

  it("keeps pasted text when a file picker is cancelled", async () => {
    extract.mockResolvedValue({
      success: true,
      data: { ...EMAIL_PREVIEW, email: null },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await user.upload(
      screen.getByLabelText(/transcript file/i),
      new File(["Customer: hi"], "call.txt", { type: "text/plain" }),
    );
    // Typing drops the file, and empties the input that showed it.
    await user.type(
      screen.getByLabelText(/or paste the transcript/i),
      "Customer: I typed this",
    );
    const input = screen.getByLabelText(/transcript file/i) as HTMLInputElement;
    expect(input.files).toHaveLength(0);

    // A cancelled picker sends a change with no file.
    fireEvent.change(input, { target: { files: [] } });

    expect(screen.getByLabelText(/or paste the transcript/i)).toHaveValue(
      "Customer: I typed this",
    );
  });

  it("refuses a file larger than the API reads before sending it", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    const big = new File(["x"], "call.txt", { type: "text/plain" });
    Object.defineProperty(big, "size", { value: 200 * 1024 + 1 });
    await user.upload(screen.getByLabelText(/transcript file/i), big);
    expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
      "The transcript is larger than 200 KiB: it cannot be scored.",
    );

    await openChannel(user, "Email");
    const huge = emlFile();
    Object.defineProperty(huge, "size", { value: 1024 * 1024 + 1 });
    await user.upload(screen.getByLabelText(/message file/i), huge);
    expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
      "The email is larger than 1 MiB: it cannot be scored.",
    );
    expect(extract).not.toHaveBeenCalled();
  });

  it("previews a .eml, names the customer by its sender and uploads it as an email", async () => {
    extract.mockResolvedValue({ success: true, data: EMAIL_PREVIEW });
    upload.mockResolvedValue(SCORED);
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await screen.findByRole("option", { name: /gold card/i });
    await openChannel(user, "Email");
    const file = emlFile();

    await user.upload(screen.getByLabelText(/message file/i), file);

    const shown = await screen.findByTestId("extract-preview");
    expect(shown).toHaveTextContent("Found in the email");
    expect(within(shown).getByTestId("email-sender")).toHaveTextContent(
      "asha@example.com",
    );
    expect(within(shown).getByTestId("email-reply")).toHaveTextContent(
      "33 characters of the customer's reply; the subject repeats ours and is left out",
    );
    expect(within(shown).getByTestId("email-attachments")).toHaveTextContent(
      "2 attachments · counted, never read or stored",
    );
    // A count of what the reply left out, never its text.
    expect(within(shown).getByTestId("email-quoted-lines")).toHaveTextContent(
      "3 lines of quoted thread or signature left out · counted, never stored",
    );
    expect(shown).toHaveTextContent("gold-card (named in its subject)");
    expect(within(shown).getByTestId("email-sent-at")).not.toHaveTextContent(
      "No date",
    );
    expect(extract).toHaveBeenCalledWith({ body: { file } });
    // The product its subject names is filled in; the sender and the date
    // are left to the API, which keeps the Date's time of day.
    expect(screen.getByLabelText(/^product/i)).toHaveValue("gold-card");
    expect(emailField()).toHaveValue("");
    expect(screen.getByLabelText(/date sent/i)).toHaveValue("");
    expect(screen.getByTestId("sender-hint")).toHaveTextContent(
      "The sender, asha@example.com, names the customer.",
    );

    // No identity typed: the sender is enough.
    await submit(user);

    await vi.waitFor(() =>
      expect(push).toHaveBeenCalledWith("/communications/c-9"),
    );
    expect(upload).toHaveBeenCalledWith({
      body: expect.objectContaining({
        file,
        channel: "email",
        product_code: "gold-card",
        mid: undefined,
        phone: undefined,
        email: undefined,
        date_of_call: undefined,
      }),
      query: { wait: 8 },
    });
  });

  it("clears an earlier submission's customer when an email file is chosen, and says which field names the customer", async () => {
    extract.mockResolvedValue({ success: true, data: EMAIL_PREVIEW });
    upload.mockResolvedValue(SCORED);
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await chooseProduct(user);
    // What the last call left in the form: the page stays mounted after a submit.
    await user.type(emailField(), "ravi@example.com");
    await user.type(screen.getByLabelText(/^phone/i), "+91 98765 43210");
    await user.type(screen.getByLabelText(/^existing customer mid/i), "MID-7");
    await user.type(screen.getByLabelText(/^customer name/i), "Ravi");
    await user.type(screen.getByLabelText(/date of call/i), "2026-11-01");
    await openChannel(user, "Email");

    await user.upload(screen.getByLabelText(/message file/i), emlFile());

    await screen.findByTestId("extract-preview");
    expect(emailField()).toHaveValue("");
    expect(screen.getByLabelText(/^phone/i)).toHaveValue("");
    expect(screen.getByLabelText(/^existing customer mid/i)).toHaveValue("");
    expect(screen.getByLabelText(/^customer name/i)).toHaveValue("");
    expect(screen.getByLabelText(/date sent/i)).toHaveValue("");
    const hint = screen.getByTestId("sender-hint");
    expect(hint).toHaveTextContent(
      "The sender, asha@example.com, names the customer.",
    );

    // An identifier typed after the file names the customer instead, as the
    // API reads it, and the page says so.
    await user.type(screen.getByLabelText(/^phone/i), "+91 98765 43210");
    expect(hint).toHaveTextContent(
      "The phone entered here names the customer, not the sender (asha@example.com); clear it to use the sender.",
    );
    await user.type(emailField(), "bob@example.com");
    expect(hint).toHaveTextContent(
      "The phone and customer email entered here name the customer, not the sender (asha@example.com); clear them to use the sender.",
    );

    await submit(user);

    await vi.waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(upload.mock.calls[0][0].body).toMatchObject({
      channel: "email",
      phone: "+91 98765 43210",
      email: "bob@example.com",
      mid: undefined,
      date_of_call: undefined,
    });
  });

  it("asks who the customer is when the email's sender holds no address", async () => {
    extract.mockResolvedValue({
      success: true,
      data: {
        ...EMAIL_PREVIEW,
        email: { ...EMAIL_PREVIEW.email, sender: null, sent_at: null },
      },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Email");
    await user.upload(screen.getByLabelText(/message file/i), emlFile());
    const shown = await screen.findByTestId("extract-preview");
    expect(within(shown).getByTestId("email-sender")).toHaveTextContent(
      "No valid address: name the customer below to score it",
    );
    expect(within(shown).getByTestId("email-sent-at")).toHaveTextContent(
      "No date",
    );

    await submit(user);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /identify the customer/i,
    );
    expect(upload).not.toHaveBeenCalled();
  });

  it("uploads a pasted reply on the email channel without previewing it", async () => {
    upload.mockResolvedValue(SCORED);
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Email");
    await chooseProduct(user);
    await user.type(
      screen.getByLabelText(/or paste the customer's reply/i),
      "Yes, please send the details.",
    );
    await user.type(emailField(), "asha@example.com");

    await submit(user);

    await vi.waitFor(() => expect(upload).toHaveBeenCalledTimes(1));
    expect(extract).not.toHaveBeenCalled();
    const { body } = upload.mock.calls[0][0];
    expect(body).toMatchObject({
      channel: "email",
      email: "asha@example.com",
    });
    expect(body.file.name).toBe("pasted-email.txt");
    expect(await body.file.text()).toBe("Yes, please send the details.");
  });

  it("asks for the email when none is given, and refuses a file on the wrong channel", async () => {
    // A file picker can show every file, whatever the input accepts.
    const user = userEvent.setup({ applyAccept: false });
    render(wrap(<IngestForm />));
    await chooseProduct(user);
    await user.type(screen.getByLabelText(/^phone/i), "+91 98765 43210");
    // An email file chosen as a call's transcript.
    await user.upload(screen.getByLabelText(/transcript file/i), emlFile());
    expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
      "A .eml file is an email: score it on the Email tab.",
    );

    await openChannel(user, "Email");
    const text = new File(["Customer: Yes"], "call.txt", {
      type: "text/plain",
    });
    await user.upload(screen.getByLabelText(/message file/i), text);
    expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
      "Choose a .eml file, or paste the customer's reply.",
    );
    await submit(user);
    expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
      "Add the email: choose a .eml file or paste the customer's reply.",
    );
    expect(extract).not.toHaveBeenCalled();
    expect(upload).not.toHaveBeenCalled();
  });

  it("shows why the API refused an email file", async () => {
    extract.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "The email names a charset that is not supported",
        fields: [{ field: "file", message: "unknown charset" }],
      },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Email");

    await user.upload(screen.getByLabelText(/message file/i), emlFile());

    await vi.waitFor(() =>
      expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
        "The email names a charset that is not supported",
      ),
    );
    expect(screen.queryByTestId("extract-preview")).toBeNull();
  });

  it("adds question rows up to the limit and removes them", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Feedback form");
    const add = screen.getByRole("button", { name: "Add a question" });
    expect(screen.getAllByTestId("form-answer-row")).toHaveLength(1);
    // The only row stays: a form starts from one.
    expect(
      screen.queryByRole("button", { name: /remove question/i }),
    ).toBeNull();

    await user.click(add);
    await user.type(screen.getByLabelText("Question 2"), "Anything else?");
    expect(screen.getAllByTestId("form-answer-row")).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Remove question 1" }));
    expect(screen.getAllByTestId("form-answer-row")).toHaveLength(1);
    expect(screen.getByLabelText("Question 1")).toHaveValue("Anything else?");
    // Focus moves to the question that took the removed row's place.
    await vi.waitFor(() =>
      expect(screen.getByLabelText("Question 1")).toHaveFocus(),
    );

    for (let n = 1; n < MAX_FORM_ANSWERS; n += 1) {
      await user.click(add);
    }
    expect(screen.getAllByTestId("form-answer-row")).toHaveLength(
      MAX_FORM_ANSWERS,
    );
    expect(add).toBeDisabled();
    expect(
      screen.getByText(`${MAX_FORM_ANSWERS} of ${MAX_FORM_ANSWERS}`),
    ).toBeInTheDocument();
  });

  it("refuses a rating alone: only words are scored", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Feedback form");
    await chooseProduct(user);
    await user.type(screen.getByLabelText(/^phone/i), "+91 98765 43210");
    await user.type(screen.getByLabelText(/^rating/i), "4");
    await user.type(screen.getByLabelText("Question 1"), "How was the call?");

    await submit(user);

    expect(await screen.findByText(NO_WORDS)).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
  });

  it("checks the rating against its scale", async () => {
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Feedback form");
    await user.type(screen.getByLabelText(/^rating/i), "7");
    await user.type(screen.getByLabelText(/^comment/i), "Fine.");

    await submit(user);

    expect(await screen.findByText("At most 5")).toBeInTheDocument();
    await user.clear(screen.getByLabelText(/out of/i));
    await submit(user);
    expect(
      await screen.findByText("Enter the scale, from 1 to 100"),
    ).toBeInTheDocument();
    expect(create).not.toHaveBeenCalled();
  });

  it("sends a form to communications_create with its rating, rows and comment", async () => {
    create.mockResolvedValue(SCORED);
    const client = newClient();
    const list = communicationsListInfiniteQueryKey({
      query: { status: null, channel: null, customer: null, limit: 50 },
    });
    client.setQueryData(list, { data: null });
    const user = userEvent.setup();
    render(wrap(<IngestForm />, client));
    await openChannel(user, "Feedback form");
    await chooseProduct(user);
    await user.type(emailField(), "asha@example.com");
    await user.type(screen.getByLabelText("Customer name"), "Asha");
    await user.type(screen.getByLabelText(/^rating/i), "2");
    await user.type(screen.getByLabelText("Question 1"), "How was the call?");
    await user.type(screen.getByLabelText("Answer 1"), "Too long.");
    // A row left blank is not sent.
    await user.click(screen.getByRole("button", { name: "Add a question" }));
    await user.type(
      screen.getByLabelText(/^comment/i),
      "Please stop calling me.",
    );

    await submit(user);

    await vi.waitFor(() =>
      expect(push).toHaveBeenCalledWith("/communications/c-9"),
    );
    expect(create).toHaveBeenCalledWith({
      body: {
        product_code: "gold-card",
        model: undefined,
        prompt_style: undefined,
        date_of_call: undefined,
        // No text, no channel: a form implies its channel.
        form: {
          rating: 2,
          max_rating: 5,
          answers: [{ question: "How was the call?", answer: "Too long." }],
          comment: "Please stop calling me.",
        },
        customer: {
          mid: undefined,
          phone: undefined,
          email: "asha@example.com",
          full_name: "Asha",
          address: "",
        },
      },
      query: { wait: 8 },
    });
    expect(upload).not.toHaveBeenCalled();
    expect(client.getQueryState(list)?.isInvalidated).toBe(true);
  });

  it("sends no rating when none is given, and shows the API's refusals where they belong", async () => {
    // Rows are named as sent: the blank first row was not.
    create.mockRejectedValueOnce({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "Validation failed",
        fields: [
          {
            field: "body.payload.form.answers.0.answer",
            message: "is too long",
          },
          { field: "body.payload.idempotency_key", message: "is too long" },
        ],
      },
    });
    create.mockRejectedValueOnce({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail:
          "The form holds no words from the customer: a rating alone is not scored",
        fields: [
          {
            field: "form",
            message:
              "holds no words from the customer: a rating alone is not scored",
          },
        ],
      },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Feedback form");
    await chooseProduct(user);
    await user.type(screen.getByLabelText(/^phone/i), "+91 98765 43210");
    await user.click(screen.getByRole("button", { name: "Add a question" }));
    await user.type(screen.getByLabelText("Answer 2"), "Fine.");

    await submit(user);

    const rows = await screen.findAllByTestId("form-answer-row");
    await vi.waitFor(() =>
      expect(within(rows[1]).getByRole("alert")).toHaveTextContent(
        "is too long",
      ),
    );
    expect(within(rows[0]).queryByRole("alert")).toBeNull();
    // What no field shows is said in the notice.
    expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
      "Validation failed (idempotency_key: is too long)",
    );
    expect(create.mock.calls[0][0].body.form).toMatchObject({
      rating: null,
      max_rating: null,
      answers: [{ question: "", answer: "Fine." }],
    });

    await submit(user);
    await vi.waitFor(() =>
      expect(screen.getByTestId("ingest-notice")).toHaveTextContent(
        "The form holds no words from the customer: a rating alone is not scored",
      ),
    );
    expect(push).not.toHaveBeenCalled();
  });

  it("shows an email's refused Date on the date field", async () => {
    extract.mockResolvedValue({ success: true, data: EMAIL_PREVIEW });
    upload.mockRejectedValue({
      success: false,
      error: {
        code: "invalid_input",
        title: "Invalid input",
        detail: "The communication is not valid",
        fields: [{ field: "event_time", message: "is in the future" }],
      },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Email");
    await user.upload(screen.getByLabelText(/message file/i), emlFile());
    await screen.findByTestId("extract-preview");

    await submit(user);

    expect(await screen.findByText("is in the future")).toBeInTheDocument();
    expect(screen.getByLabelText(/date sent/i)).toHaveAttribute(
      "aria-invalid",
      "true",
    );
  });

  it.each([
    [
      "rate_limited",
      "Too many requests",
      "Too many submissions for now: wait a minute, then try again. Nothing was stored.",
    ],
    [
      "forbidden",
      "Requires communications.ingest",
      "Your role cannot score communications (communications.ingest): ask an owner or an admin.",
    ],
  ])("explains a %s refusal of the preview", async (code, detail, said) => {
    extract.mockRejectedValue({
      success: false,
      error: { code, title: code, detail },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Email");

    await user.upload(screen.getByLabelText(/message file/i), emlFile());

    await vi.waitFor(() =>
      expect(screen.getByTestId("ingest-notice")).toHaveTextContent(said),
    );
  });

  it.each([
    [
      "rate_limited",
      [],
      "Too many submissions for now: wait a minute, then try again. Nothing was stored.",
    ],
    [
      "email_stored_for_another_customer",
      [
        {
          field: "interaction_ref",
          message: "names an email stored for another customer",
        },
      ],
      "This email is already stored for another customer, and an email is stored once. Leave the MID, phone and customer email empty so its sender names the customer, or find the stored email under Communications.",
    ],
  ])("explains a %s refusal of the upload", async (code, fields, said) => {
    extract.mockResolvedValue({ success: true, data: EMAIL_PREVIEW });
    upload.mockRejectedValue({
      success: false,
      error: { code, title: code, detail: "Refused", fields },
    });
    const user = userEvent.setup();
    render(wrap(<IngestForm />));
    await openChannel(user, "Email");
    await user.upload(screen.getByLabelText(/message file/i), emlFile());
    await screen.findByTestId("extract-preview");

    await submit(user);

    await vi.waitFor(() =>
      expect(screen.getByTestId("ingest-notice")).toHaveTextContent(said),
    );
    expect(screen.getByTestId("ingest-notice")).not.toHaveTextContent(
      "interaction_ref",
    );
    expect(push).not.toHaveBeenCalled();
  });
});

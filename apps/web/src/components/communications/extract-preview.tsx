import type { EmailPreviewOut, ExtractOut } from "@intentguard/api-client";
import { Badge } from "@/components/ui/badge";
import { attachmentsText, quotedLinesText } from "@/lib/communications";
import { formatDate } from "@/lib/format";

const FIELD_LABELS: Record<string, string> = {
  product_id: "Product",
  product_name: "Product name",
  date_of_call: "Date of call",
  customer_name: "Customer name",
  customer_phone: "Phone",
  customer_email: "Email",
  customer_address: "Address",
};

const BOX = "md:col-span-2 rounded-md border bg-muted/40 p-3 text-sm";

/**
 * What `communications_extract` found in a file before anything is stored: a
 * transcript's header fields and scope, or, for a `.eml`, what the email
 * brings (ADR-0034).
 */
export function ExtractPreview({ preview }: { preview: ExtractOut }) {
  if (preview.email) {
    return <EmailPreview email={preview.email} preview={preview} />;
  }
  return (
    <div className={BOX} data-testid="extract-preview">
      <p className="mb-2 font-medium">
        Found in the transcript
        <span className="ml-2 font-normal text-muted-foreground">
          scope: {preview.scope} · customer turns: {preview.customer_turns} ·
          body: {preview.body_chars} chars
        </span>
      </p>
      <ul className="flex flex-wrap gap-2">
        {Object.entries(preview.fields).map(([name, status]) => (
          <li key={name}>
            <Badge variant={status.found ? "secondary" : "outline"}>
              {FIELD_LABELS[name] ?? name}
              {status.found && status.value ? `: ${status.value}` : ": missing"}
            </Badge>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * An email's sender, date, the length of the reply that will be scored, the
 * lines left out of it (the thread it quotes, attributions, a signature:
 * counted, never shown), its attachments (counted, never read) and a product
 * its subject names.
 */
function EmailPreview({
  email,
  preview,
}: {
  email: EmailPreviewOut;
  preview: ExtractOut;
}) {
  const product = preview.fields.product_id;
  return (
    <div className={BOX} data-testid="extract-preview">
      <p className="mb-2 font-medium">Found in the email</p>
      <dl className="grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1">
        <dt className="text-muted-foreground">Sender</dt>
        <dd data-testid="email-sender">
          {email.sender ??
            "No valid address: name the customer below to score it"}
        </dd>
        <dt className="text-muted-foreground">Sent</dt>
        <dd data-testid="email-sent-at">
          {email.sent_at
            ? formatDate(email.sent_at)
            : "No date: dated when it is stored, unless one is given below"}
        </dd>
        <dt className="text-muted-foreground">Scored</dt>
        <dd data-testid="email-reply">
          {email.reply_chars.toLocaleString("en")} characters of the
          customer&apos;s reply
          {email.subject_scored
            ? ", after its subject"
            : "; the subject repeats ours and is left out"}
        </dd>
        <dt className="text-muted-foreground">Left out</dt>
        <dd data-testid="email-quoted-lines">
          {quotedLinesText(email.quoted_lines)}
        </dd>
        <dt className="text-muted-foreground">Attachments</dt>
        <dd data-testid="email-attachments">
          {attachmentsText(email.attachments)}
          {email.attachments > 0 ? " · counted, never read or stored" : ""}
        </dd>
        <dt className="text-muted-foreground">Message-ID</dt>
        <dd>
          {email.has_message_id
            ? "Present: the same email sent again is a duplicate"
            : "None"}
        </dd>
        {product?.found && product.value ? (
          <>
            <dt className="text-muted-foreground">Product</dt>
            <dd>{product.value} (named in its subject)</dd>
          </>
        ) : null}
      </dl>
    </div>
  );
}

import type { Channel } from "@intentguard/api-client";
import { labelOf } from "@/lib/format";

/*
 * The channels a communication arrives on (ADR-0034) and how the screens
 * name them. The roadmap's feedback channel is `form`; `chat` is scored like
 * a call and has no form of its own on the score page.
 */

/** Every channel, as `communications_list` filters by it. */
export const COMMUNICATION_CHANNELS = [
  "call",
  "email",
  "chat",
  "form",
] as const satisfies readonly Channel[];

/** The channels the score page takes, in the order its switch offers them. */
export const SCORING_CHANNELS = [
  "call",
  "email",
  "form",
] as const satisfies readonly Channel[];

export type ScoringChannel = (typeof SCORING_CHANNELS)[number];

const CHANNEL_LABELS: Readonly<Record<string, string>> = {
  call: "Call",
  email: "Email",
  chat: "Chat",
  form: "Feedback form",
};

/** What the text card of a communication is called on its channel. */
const TEXT_TITLES: Readonly<Record<string, string>> = {
  call: "Call transcript",
  email: "Email reply",
  chat: "Chat transcript",
  form: "Feedback form",
};

/** How a communication's page names it with its customer: "Call with", "Email from". */
const TITLE_LEADS: Readonly<Record<string, string>> = {
  call: "Call with",
  email: "Email from",
  chat: "Chat with",
  form: "Feedback form from",
};

export function isChannel(value: string): value is Channel {
  return (COMMUNICATION_CHANNELS as readonly string[]).includes(value);
}

export function isScoringChannel(value: string): value is ScoringChannel {
  return (SCORING_CHANNELS as readonly string[]).includes(value);
}

export function channelName(channel: string): string {
  return labelOf(CHANNEL_LABELS, channel);
}

/** The title of a communication's text card: a channel the screens do not know yet reads "Transcript". */
export function textCardTitle(channel: string): string {
  return labelOf(TEXT_TITLES, channel, () => "Transcript");
}

export function titleLead(channel: string): string {
  return labelOf(TITLE_LEADS, channel, (value) => `${channelName(value)} with`);
}

/** A form's rating as stored: "4 out of 5", "4" without a scale, or null when it had none. */
export function ratingText(
  rating: number | null,
  maxRating: number | null,
): string | null {
  if (rating === null) {
    return null;
  }
  return maxRating === null ? `${rating}` : `${rating} out of ${maxRating}`;
}

/** An email's attachments, counted on receipt and never read or stored. */
export function attachmentsText(count: number): string {
  if (count === 0) {
    return "No attachments";
  }
  return count === 1 ? "1 attachment" : `${count} attachments`;
}

/**
 * The lines an email's body held besides the customer's reply (the thread it
 * quotes, the attributions, a signature), left out: a count, never their text.
 */
export function quotedLinesText(count: number): string {
  if (count === 0) {
    return "Nothing quoted left out";
  }
  const lines = count === 1 ? "1 line" : `${count} lines`;
  return `${lines} of quoted thread or signature left out · counted, never stored`;
}

import { describe, expect, it } from "vitest";
import {
  attachmentsText,
  channelName,
  isChannel,
  isScoringChannel,
  quotedLinesText,
  ratingText,
  textCardTitle,
  titleLead,
} from "./communications";

describe("channel names", () => {
  it("names the four channels, the feedback channel as a form", () => {
    expect(["call", "email", "chat", "form"].map(channelName)).toEqual([
      "Call",
      "Email",
      "Chat",
      "Feedback form",
    ]);
    // A value the API adds first reads as its words.
    expect(channelName("voice_note")).toBe("Voice Note");
  });

  it("titles the text card and the page by channel", () => {
    expect(textCardTitle("email")).toBe("Email reply");
    expect(textCardTitle("form")).toBe("Feedback form");
    expect(textCardTitle("call")).toBe("Call transcript");
    expect(textCardTitle("constructor")).toBe("Transcript");
    expect(titleLead("email")).toBe("Email from");
    expect(titleLead("call")).toBe("Call with");
    expect(titleLead("sms")).toBe("Sms with");
  });

  it("knows which channels the list filters by and the score page takes", () => {
    expect(isChannel("chat")).toBe(true);
    expect(isChannel("sms")).toBe(false);
    expect(isScoringChannel("form")).toBe(true);
    expect(isScoringChannel("chat")).toBe(false);
  });
});

describe("what a form or an email keeps beside its text", () => {
  it("reads a rating on its scale, alone, or not at all", () => {
    expect(ratingText(4, 5)).toBe("4 out of 5");
    expect(ratingText(0, 10)).toBe("0 out of 10");
    expect(ratingText(7, null)).toBe("7");
    expect(ratingText(null, 5)).toBeNull();
  });

  it("counts the lines a reply left out", () => {
    expect(quotedLinesText(0)).toBe("Nothing quoted left out");
    expect(quotedLinesText(1)).toBe(
      "1 line of quoted thread or signature left out · counted, never stored",
    );
    expect(quotedLinesText(7)).toMatch(/^7 lines of quoted thread/);
  });

  it("counts attachments", () => {
    expect(attachmentsText(0)).toBe("No attachments");
    expect(attachmentsText(1)).toBe("1 attachment");
    expect(attachmentsText(12)).toBe("12 attachments");
  });
});

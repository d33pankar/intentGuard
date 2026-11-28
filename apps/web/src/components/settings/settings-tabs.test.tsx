import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ pathname: "/settings/members" }));
vi.mock("next/navigation", () => ({ usePathname: () => mocks.pathname }));

import { SettingsTabs } from "./settings-tabs";

function tabs() {
  return within(screen.getByRole("navigation", { name: "Settings" }))
    .getAllByRole("link")
    .map((link) => [link.textContent, link.getAttribute("href")]);
}

describe("SettingsTabs", () => {
  beforeEach(() => {
    mocks.pathname = "/settings/members";
  });

  it("offers the sections every member has", () => {
    render(<SettingsTabs canViewAudit={false} />);

    expect(tabs()).toEqual([
      ["Members", "/settings/members"],
      ["API keys", "/settings/api-keys"],
      ["Organization", "/settings/organization"],
    ]);
  });

  it("adds the audit log for a member who may read it", () => {
    render(<SettingsTabs canViewAudit />);

    expect(tabs()).toEqual([
      ["Members", "/settings/members"],
      ["API keys", "/settings/api-keys"],
      ["Organization", "/settings/organization"],
      ["Audit log", "/settings/audit"],
    ]);
  });

  it("adds the LLM providers for a member who manages credentials, before the audit log", () => {
    render(<SettingsTabs canViewAudit canManageCredentials />);

    expect(tabs()).toEqual([
      ["Members", "/settings/members"],
      ["API keys", "/settings/api-keys"],
      ["Organization", "/settings/organization"],
      ["LLM providers", "/settings/llm-providers"],
      ["Audit log", "/settings/audit"],
    ]);
  });

  it("marks the open section as the current page", () => {
    mocks.pathname = "/settings/audit";
    render(<SettingsTabs canViewAudit />);

    expect(screen.getByRole("link", { name: "Audit log" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Members" })).not.toHaveAttribute(
      "aria-current",
    );
  });
});

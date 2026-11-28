import { describe, expect, it } from "vitest";
import { CONSENTERS, CREDENTIAL_MANAGERS } from "@/test/session";
import { can } from "./permissions";

describe("can", () => {
  it("lets owners and admins manage the catalog", () => {
    expect(can("owner", "catalog.manage")).toBe(true);
    expect(can("admin", "catalog.manage")).toBe(true);
    expect(can("analyst", "catalog.manage")).toBe(false);
  });

  it("lets analysts ingest but not reviewers", () => {
    expect(can("analyst", "communications.ingest")).toBe(true);
    expect(can("reviewer", "communications.ingest")).toBe(false);
    expect(can("reviewer", "reviews.decide")).toBe(true);
  });

  it.each([
    ["owner", true],
    ["admin", true],
    ["analyst", false],
    ["reviewer", false],
    ["researcher", false],
  ])("lets the %s role read the audit log: %s", (role, views) => {
    expect(can(role, "audit.view")).toBe(views);
  });

  it.each([
    ["owner", true],
    ["admin", true],
    ["analyst", false],
    ["reviewer", false],
    ["researcher", false],
  ])("lets the %s role merge customers after a resolved conflict: %s", (role, merges) => {
    // Reviewers resolve conflicts; only owners and admins merge (ADR-0022).
    expect(can(role, "customers.merge")).toBe(merges);
  });

  it.each([
    ["owner", true],
    ["admin", true],
    ["analyst", true],
    ["reviewer", false],
    ["researcher", false],
  ])("lets the %s role download decisions, status and attempts as files: %s", (role, exports) => {
    // Analysts export what they work with; reviewers and researchers do not (ADR-0023).
    expect(can(role, "data.export")).toBe(exports);
  });

  it.each([
    ["owner", true],
    ["admin", true],
    ["analyst", false],
    ["reviewer", true],
    ["researcher", true],
  ])("lets the %s role annotate communications: %s", (role, annotates) => {
    // Annotators label; research.manage holders also create tasks and adjudicate (ADR-0029).
    expect(can(role, "datasets.annotate")).toBe(annotates);
  });

  it.each([
    ["owner", true],
    ["admin", true],
    ["analyst", false],
    ["reviewer", false],
    ["researcher", false],
  ])("lets the %s role promote and demote models: %s", (role, promotes) => {
    // Researchers register and evaluate; owners and admins decide what decides (ADR-0030).
    expect(can(role, "models.promote")).toBe(promotes);
  });

  it.each(
    CREDENTIAL_MANAGERS,
  )("lets the %s role manage LLM provider credentials: %s", (role, manages) => {
    // Owners and admins add, test and revoke credentials (ADR-0036).
    expect(can(role, "credentials.manage")).toBe(manages);
  });

  it.each(
    CONSENTERS,
  )("lets the %s role consent to sending text to an LLM host: %s", (role, consents) => {
    // Only an owner consents; an admin reads the consents (ADR-0036).
    expect(can(role, "egress.consent")).toBe(consents);
  });

  it("denies unknown or missing roles", () => {
    expect(can(undefined, "org.view")).toBe(false);
    expect(can("ghost", "org.view")).toBe(false);
    expect(can(null, "customers.merge")).toBe(false);
  });
});

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const requestPasswordReset = vi.fn();
const resetPassword = vi.fn();
vi.mock("@/lib/auth/api", () => ({
  requestPasswordReset: (...args: unknown[]) => requestPasswordReset(...args),
  resetPassword: (...args: unknown[]) => resetPassword(...args),
}));

import {
  RequestPasswordResetForm,
  ResetPasswordForm,
} from "./password-reset-forms";

describe("password reset forms", () => {
  beforeEach(() => {
    requestPasswordReset.mockReset();
    resetPassword.mockReset();
  });

  it("lead back to sign in from the request page", async () => {
    requestPasswordReset.mockResolvedValue({ ok: true, data: {} });
    const user = userEvent.setup();
    render(<RequestPasswordResetForm />);
    const back = screen.getByRole("link", { name: "Back to sign in" });
    expect(back).toHaveAttribute("href", "/login");

    await user.type(screen.getByLabelText(/email/i), "a@example.com");
    await user.click(screen.getByRole("button", { name: /send reset link/i }));
    expect(
      await screen.findByText(/a reset link is on its way/i),
    ).toBeInTheDocument();
    expect(back).toBeInTheDocument();
  });

  it("lead back to sign in from the new password page", () => {
    render(<ResetPasswordForm resetKey="key-1" />);
    expect(
      screen.getByRole("link", { name: "Back to sign in" }),
    ).toHaveAttribute("href", "/login");
  });

  it("offer a single sign-in link once the password is set", async () => {
    resetPassword.mockResolvedValue({ ok: true, data: {} });
    const user = userEvent.setup();
    render(<ResetPasswordForm resetKey="key-1" />);
    await user.type(
      screen.getByLabelText(/new password/i),
      "correct-horse-battery",
    );
    await user.click(screen.getByRole("button", { name: /set password/i }));

    expect(await screen.findByText(/password updated/i)).toBeInTheDocument();
    expect(resetPassword).toHaveBeenCalledWith(
      "key-1",
      "correct-horse-battery",
    );
    const links = screen.getAllByRole("link");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveTextContent("Sign in");
    expect(links[0]).toHaveAttribute("href", "/login");
  });
});

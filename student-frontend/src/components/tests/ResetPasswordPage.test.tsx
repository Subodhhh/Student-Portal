import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import ResetPasswordPage from "../ResetPasswordPage";

afterEach(() => vi.unstubAllGlobals());

function open() {
  render(<MemoryRouter initialEntries={["/reset-password?token=abc"]}><ResetPasswordPage /></MemoryRouter>);
  fireEvent.change(screen.getByLabelText("New Password"), { target: { value: "New-password-456" } });
  fireEvent.change(screen.getByLabelText("Confirm Password"), { target: { value: "New-password-456" } });
}

describe("Reset Password page", () => {
  it("needs the Privacy Notice accepted and sends the acceptance with the new password", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ message: "ok" }) });
    vi.stubGlobal("fetch", fetchMock);
    open();

    fireEvent.click(screen.getByRole("button", { name: "Reset Password" }));
    expect(await screen.findByText("Please accept the Privacy Notice to continue.")).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByLabelText(/I have read and accept/));
    fireEvent.click(screen.getByRole("button", { name: "Reset Password" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({ token: "abc", accept_privacy: true });
  });
});

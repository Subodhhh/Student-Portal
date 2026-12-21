import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import ConfirmEmailPage from "../ConfirmEmailPage";

afterEach(() => vi.unstubAllGlobals());

const open = (url: string) => render(<MemoryRouter initialEntries={[url]}><ConfirmEmailPage /></MemoryRouter>);

describe("Confirm email page", () => {
  it("sends the token and shows the new email", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ message: "Your email address has been changed.", email: "new@example.com" }) });
    vi.stubGlobal("fetch", fetchMock);
    open("/confirm-email?token=abc");
    expect(await screen.findByText(/Sign in with new@example.com/)).toBeTruthy();
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ token: "abc" });
  });

  it("shows the server's reason when the link is bad, and does not call without a token", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, json: async () => ({ detail: "This confirmation link is invalid or has expired." }) }));
    open("/confirm-email?token=old");
    expect(await screen.findByText("This confirmation link is invalid or has expired.")).toBeTruthy();
    const none = vi.fn();
    vi.stubGlobal("fetch", none);
    open("/confirm-email");
    expect(await screen.findByText("Invalid or missing confirmation link.")).toBeTruthy();
    expect(none).not.toHaveBeenCalled();
  });
});

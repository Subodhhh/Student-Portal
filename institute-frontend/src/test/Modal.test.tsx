import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Modal } from "../components/ui";

afterEach(cleanup);

describe("pop-up dialog", () => {
  const open = () => {
    const onClose = vi.fn();
    render(<Modal title="Details" onClose={onClose}><button type="button">Inside</button></Modal>);
    const dialog = screen.getByRole("dialog");
    return { onClose, dialog, backdrop: dialog.parentElement! };
  };

  it("closes from the cross and from a click outside, not from a click inside", () => {
    const { onClose, dialog, backdrop } = open();
    fireEvent.mouseDown(dialog); fireEvent.click(dialog);
    fireEvent.click(screen.getByRole("button", { name: "Inside" }));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close dialog" }));
    fireEvent.mouseDown(backdrop); fireEvent.click(backdrop);
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("stays open when a text selection is dragged out of the dialog", () => {
    const { onClose, dialog, backdrop } = open();
    fireEvent.mouseDown(dialog); fireEvent.click(backdrop);
    expect(onClose).not.toHaveBeenCalled();
  });
});

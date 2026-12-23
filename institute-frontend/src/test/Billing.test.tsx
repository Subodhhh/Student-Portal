import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as razorpay from "../services/razorpay";
import { me, page, stubApi } from "./stubApi";
import { renderApp } from "./renderApp";

const common = {
  "/api/v1/notifications/unread-count": { unread_count: 0 },
  "/api/v1/providers": page([{ provider_id: "p1", name: "Alpha", status: "ACTIVE", email: "a@x.io" }]),
  "/api/v1/providers/p1/branches": page([{ branch_id: "b1", provider_id: "p1", name: "Main", city: null, status: "ACTIVE" }]),
};
const invoice = { invoice_id: "i1", invoice_number: "INV-2627-00001", provider_id: "p1", amount: "944.00", due_on: "2026-07-01", status: "ISSUED",
  paid: "0.00", refunded: "0.00", balance: "944.00", academic_year: "2026-2027", quantity: 1, unit_price: "800.00" };
const detail = { ...invoice, payments: [], adjustments: [] };
const invoices = { "/api/v1/providers/p1/invoices": page([invoice]), "/api/v1/invoices/i1": detail };
const sign = (role: string, permissions: string[]) => ({ "/api/v1/auth/me": me(role, permissions), ...common, ...invoices });

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

describe("billing", () => {
  it("lets an Institute Admin pay online without sending an amount, and trusts only the server's answer", async () => {
    const open = vi.spyOn(razorpay, "openCheckout").mockResolvedValue();
    const calls = stubApi({ ...sign("PROVIDER_ADMIN", ["billing.read", "billing.pay", "billing.renewal_request"]),
      "POST /api/v1/invoices/i1/pay-online": { attempt_id: "a1", order_id: "order_1", key_id: "rzp_test_x", amount: 94400, currency: "INR" },
      "POST /api/v1/payment-attempts/a1/check": { status: "CREATED" } });
    renderApp("/billing");
    fireEvent.click(await screen.findByRole("button", { name: "INV-2627-00001" }));
    fireEvent.click(await screen.findByRole("button", { name: "Pay online" }));
    await screen.findByText(/have not received a payment yet/);
    expect(open).toHaveBeenCalledOnce();
    expect(calls.find((c) => c.path.endsWith("pay-online"))?.body).toBeUndefined();
    expect(screen.queryByRole("button", { name: "Record payment" })).toBeNull();
    expect(screen.queryByRole("tab", { name: "All institutes" })).toBeNull();
  });

  it("shows a Branch Admin the invoice but nothing that changes money", async () => {
    stubApi(sign("BRANCH_ADMIN", ["billing.read"]));
    renderApp("/billing");
    fireEvent.click(await screen.findByRole("button", { name: "INV-2627-00001" }));
    await screen.findByRole("link", { name: "Download PDF" });
    for (const name of ["Pay online", "Record payment", "Issue invoice", "Send request", "Apply"])
      expect(screen.queryByRole("button", { name })).toBeNull();
    expect(screen.queryByRole("tab", { name: "Refunds" })).toBeNull();
  });

  it("pre-ticks 11th but not 12th for renewal and sends only the ticked students", async () => {
    const calls = stubApi({ ...sign("PROVIDER_ADMIN", ["billing.read", "billing.renewal_request"]),
      "/api/v1/providers/p1/renewals/due": [{ academic_year: "2025-2026", next_year: "2026-2027", year_end: "2026-03-31", pause_date: "2026-06-29", candidates: 2 }],
      "/api/v1/providers/p1/renewals/candidates": [
        { student_id: "STU000001", class_level: "11TH", to_class: "12TH", selected: true },
        { student_id: "STU000002", class_level: "12TH", to_class: "DROPPER", selected: false }],
      "/api/v1/renewal-requests": [],
      "POST /api/v1/providers/p1/renewal-requests": {} });
    renderApp("/billing?tab=renewals");
    expect((await screen.findByRole<HTMLInputElement>("checkbox", { name: "Continue STU000001" })).checked).toBe(true);
    expect(screen.getByRole<HTMLInputElement>("checkbox", { name: "Continue STU000002" }).checked).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Send request (1)" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual(
      { academic_year: "2025-2026", students: [{ student_id: "STU000001", class_level: "12TH" }] }));
  });

  it("lets a Super Admin approve their own refund request", async () => {
    stubApi({ ...sign("SUPER_ADMIN", ["billing.read", "billing.refund", "billing.refund_request"]),
      "/api/v1/refund-requests": [{ request_id: "r1", invoice_number: "INV-2627-00001", amount: "10.00", reason: "left", status: "PENDING", requested_by: "me", reference: null }] });
    renderApp("/billing?tab=refunds");
    expect((await screen.findByRole<HTMLButtonElement>("button", { name: "Approve" })).disabled).toBe(false);
  });
});

describe("adding a late student to a published exam", () => {
  const exam = { "/api/v1/exams/e1": { exam_id: "e1", name: "Weekly", status: "PUBLISHED", start_at: "2099-01-01T00:00:00Z", end_at: "2099-01-02T00:00:00Z",
    duration_minutes: 60, total_questions: 1, total_marks: "4", missing_subjects: [], papers: [], assigned_students: 0, delivery_status: "SENT" } };

  it("sends the student and the reason for an institute admin", async () => {
    const calls = stubApi({ ...sign("PROVIDER_ADMIN", ["exam.read", "exam.generate"]), ...exam, "POST /api/v1/exams/e1/students": { student_id: "STU000003" } });
    renderApp("/exams/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Add student" }));
    fireEvent.change(screen.getByLabelText("Student ID"), { target: { value: "stu000003" } });
    fireEvent.change(screen.getByLabelText("Reason (required)"), { target: { value: "renewed late" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Add student" }).at(-1)!);
    await screen.findByText(/can now take this test/);
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ student_id: "STU000003", reason: "renewed late" });
  });

  it("is not offered to a Super Admin", async () => {
    stubApi({ ...sign("SUPER_ADMIN", ["exam.read", "exam.generate"]), ...exam });
    renderApp("/exams/e1");
    await screen.findByText("Rules this exam was generated with (immutable)");
    expect(screen.queryByRole("button", { name: "Add student" })).toBeNull();
  });
});

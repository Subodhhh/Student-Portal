import { useState } from "react";
import { useAuth } from "../../auth/AuthContext";
import { Alert, Button, Card, DataTable, EmptyState, Field, Modal, Pagination, SelectField, Spinner, StatusBadge, TextAreaField } from "../../components/ui";
import { useAction, useApi } from "../../hooks/useApi";
import { API_URL, api, type Page } from "../../services/api";
import { openCheckout, type Order } from "../../services/razorpay";
import { idempotencyKey, type Inv, type InvDetail } from "./shared";

/** The invoices of one institute. What each person can do is decided by their permissions (and checked again by the API). */
export default function Invoices({ providerId }: { providerId: string }) {
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const list = useApi<Page<Inv>>(`/api/v1/providers/${providerId}/invoices?page=${page}&page_size=20`);
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [manual, setManual] = useState({ amount: "", due_on: "" });
  const act = useAction();

  return (
    <div className="stack">
      {can("billing.routine") && (
        <div className="quick-actions">
          <Button small busy={act.busy} onClick={() => void act.run(async () => { await api(`/api/v1/providers/${providerId}/billing/build-draft`, { method: "POST" }); list.reload(); })}>Update draft from enrollments</Button>
          <Button small variant="secondary" onClick={() => setCreating(true)}>+ Other invoice</Button>
        </div>
      )}
      {act.error && <Alert kind="error">{act.error}</Alert>}
      {list.error && <Alert kind="error">{list.error}</Alert>}
      <Card className="p-0 overflow-hidden">
        <DataTable rows={list.data?.items ?? []} rowKey={(i) => i.invoice_id} empty={<EmptyState title="No invoices" />}
          columns={[
            { header: "Invoice", render: (i) => <button className="link-btn" onClick={() => setOpen(i.invoice_id)}>{i.status === "DRAFT" ? "Draft" : i.invoice_number}</button> },
            { header: "Year", render: (i) => i.academic_year ?? "-" },
            { header: "Students", render: (i) => i.quantity ?? "-" },
            { header: "Amount", render: (i) => i.amount },
            { header: "Balance", render: (i) => <strong>{i.balance}</strong> },
            { header: "Due", render: (i) => (i.status === "DRAFT" ? "-" : i.due_on) },
            { header: "Status", render: (i) => <StatusBadge status={i.status} /> },
          ]} />
        <Pagination page={page} pageSize={20} total={list.data?.total ?? 0} onChange={setPage} />
      </Card>

      {creating && (
        <Modal title="Other invoice" onClose={() => setCreating(false)}>
          <Field label="Amount (INR)" inputMode="decimal" value={manual.amount} onChange={(e) => setManual({ ...manual, amount: e.target.value })} />
          <Field label="Due date" type="date" value={manual.due_on} onChange={(e) => setManual({ ...manual, due_on: e.target.value })} />
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setCreating(false)}>Cancel</Button>
            <Button busy={act.busy} disabled={!manual.amount || !manual.due_on} onClick={() => void act.run(async () => { await api(`/api/v1/providers/${providerId}/invoices`, { method: "POST", body: manual }); setCreating(false); list.reload(); })}>Issue invoice</Button>
          </div>
        </Modal>
      )}
      {open && <InvoiceDialog id={open} onClose={() => { setOpen(null); list.reload(); }} />}
    </div>
  );
}

export function InvoiceDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const { can } = useAuth();
  const d = useApi<InvDetail>(`/api/v1/invoices/${id}`);
  const act = useAction();
  const [pay, setPay] = useState({ amount: "", method: "BANK_TRANSFER", external_reference: "" });
  const [adj, setAdj] = useState({ kind: "CREDIT", amount: "", reason: "" });
  const [refund, setRefund] = useState({ payment_id: "", amount: "", reason: "" });
  const [note, setNote] = useState("");
  const inv = d.data;
  const issued = inv && inv.status !== "DRAFT";
  const owes = issued && Number(inv.balance) > 0;

  /** Creates the order on our server, shows Razorpay, then asks our server what really happened. */
  const payOnline = () => act.run(async () => {
    setNote("");
    const order = await api<Order>(`/api/v1/invoices/${id}/pay-online`, { method: "POST" });
    await openCheckout(order);
    const result = await api<{ status: string }>(`/api/v1/payment-attempts/${order.attempt_id}/check`, { method: "POST" });
    setNote(result.status === "PAID" ? "Payment received. Thank you." : "We have not received a payment yet. If money left your account, it will show here shortly.");
    d.reload();
  });
  const change = (call: () => Promise<unknown>) => act.run(async () => { await call(); d.reload(); });

  return (
    <Modal title={inv ? (issued ? inv.invoice_number : "Draft invoice") : "Invoice"} onClose={onClose}>
      {d.loading && !inv && <Spinner />}
      {d.error && <Alert kind="error">{d.error}</Alert>}
      {act.error && <Alert kind="error">{act.error}</Alert>}
      {note && <Alert kind="info">{note}</Alert>}
      {inv && (
        <>
          <p><StatusBadge status={inv.status} /> {inv.quantity && <span className="muted">{inv.quantity} students x {inv.unit_price} ({inv.academic_year})</span>}</p>
          <dl className="figures">
            {[["Amount", inv.amount], ["Paid", inv.paid], ["Refunded", inv.refunded], ["Balance", inv.balance]].map(([label, value]) =>
              <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
          </dl>
          {!issued && <p className="muted small">GST is added when the invoice is issued.</p>}

          <div className="quick-actions">
            {!issued && can("billing.routine") && <>
              <Button busy={act.busy} onClick={() => void change(() => api(`/api/v1/invoices/${id}/issue`, { method: "POST" }))}>Issue invoice</Button>
              <Button variant="danger" busy={act.busy} onClick={() => void act.run(async () => { await api(`/api/v1/invoices/${id}`, { method: "DELETE" }); onClose(); })}>Delete draft</Button>
            </>}
            {owes && can("billing.pay") && <Button busy={act.busy} onClick={() => void payOnline()}>Pay online</Button>}
            {issued && <a className="btn secondary" href={`${API_URL}/api/v1/invoices/${id}/pdf`} target="_blank" rel="noreferrer">Download PDF</a>}
          </div>

          <h3>Payments</h3>
          <DataTable rows={inv.payments} rowKey={(p) => p.payment_id} empty={<EmptyState title="No payments recorded" />}
            columns={[
              { header: "Amount", render: (p) => p.amount },
              { header: "Method", render: (p) => p.method },
              { header: "Reference", render: (p) => <span className="muted">{p.reference}</span> },
              { header: "When", render: (p) => new Date(p.at).toLocaleString() },
            ]} />
          {inv.adjustments.length > 0 && <>
            <h3>Adjustments</h3>
            <DataTable rows={inv.adjustments} rowKey={(a) => a.at} columns={[
              { header: "Adjustment", render: (a) => `${a.kind} ${a.amount}` },
              { header: "Reason", render: (a) => a.reason },
            ]} />
          </>}

          {owes && can("billing.routine") && <>
            <h3>Record an offline payment</h3>
            <div className="grid cols-2">
              <Field label="Amount" inputMode="decimal" value={pay.amount} onChange={(e) => setPay({ ...pay, amount: e.target.value })} />
              <SelectField label="Method" value={pay.method} onChange={(e) => setPay({ ...pay, method: e.target.value })}>
                {["BANK_TRANSFER", "CHEQUE", "CASH", "UPI", "CARD", "OTHER"].map((m) => <option key={m}>{m}</option>)}
              </SelectField>
            </div>
            <Field label="External reference" value={pay.external_reference} onChange={(e) => setPay({ ...pay, external_reference: e.target.value })} />
            <Button busy={act.busy} disabled={!pay.amount || pay.external_reference.length < 3} onClick={() => void change(() => api(`/api/v1/invoices/${id}/payments`, { method: "POST", body: pay, headers: { "Idempotency-Key": idempotencyKey() } }))}>Record payment</Button>
          </>}

          {inv.payments.length > 0 && can("billing.refund_request") && <>
            <h3>Request a refund</h3>
            <p className="muted small">A Super Admin must approve it.</p>
            <SelectField label="Payment" value={refund.payment_id} onChange={(e) => setRefund({ ...refund, payment_id: e.target.value })}>
              <option value="">Choose a payment</option>
              {inv.payments.map((p) => <option key={p.payment_id} value={p.payment_id}>{p.amount} - {p.method} - {p.reference}</option>)}
            </SelectField>
            <Field label="Refund amount" inputMode="decimal" value={refund.amount} onChange={(e) => setRefund({ ...refund, amount: e.target.value })} />
            <TextAreaField label="Reason (required, permanent)" value={refund.reason} onChange={(e) => setRefund({ ...refund, reason: e.target.value })} />
            <Button busy={act.busy} disabled={!refund.payment_id || !refund.amount || refund.reason.length < 5}
              onClick={() => void act.run(async () => { await api(`/api/v1/invoices/${id}/refund-requests`, { method: "POST", body: refund }); setRefund({ payment_id: "", amount: "", reason: "" }); setNote("Refund requested."); })}>Send request</Button>
          </>}

          {owes && can("billing.adjust") && <>
            <h3>Credit or write-off</h3>
            <div className="grid cols-2">
              <SelectField label="Type" value={adj.kind} onChange={(e) => setAdj({ ...adj, kind: e.target.value })}>
                <option>CREDIT</option><option>WRITE_OFF</option>
              </SelectField>
              <Field label="Adjustment amount" inputMode="decimal" value={adj.amount} onChange={(e) => setAdj({ ...adj, amount: e.target.value })} />
            </div>
            <TextAreaField label="Adjustment reason" value={adj.reason} onChange={(e) => setAdj({ ...adj, reason: e.target.value })} />
            <Button variant="danger" busy={act.busy} disabled={!adj.amount || adj.reason.length < 5} onClick={() => void change(() => api(`/api/v1/invoices/${id}/adjustments`, { method: "POST", body: adj, headers: { "Idempotency-Key": idempotencyKey() } }))}>Apply</Button>
          </>}
        </>
      )}
    </Modal>
  );
}

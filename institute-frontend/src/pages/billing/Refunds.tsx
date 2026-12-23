import { useAuth } from "../../auth/AuthContext";
import { Alert, Button, Card, DataTable, EmptyState, StatusBadge } from "../../components/ui";
import { useAction, useApi } from "../../hooks/useApi";
import { api } from "../../services/api";

type Refund = { request_id: string; invoice_number: string; amount: string; reason: string; status: string; requested_by: string; reference: string | null };

export default function Refunds() {
  const { can } = useAuth();
  const list = useApi<Refund[]>("/api/v1/refund-requests");
  const act = useAction();
  const post = (id: string, action: string, body?: unknown) =>
    act.run(async () => { try { await api(`/api/v1/refund-requests/${id}/${action}`, { method: "POST", body }); } finally { list.reload(); } });

  return (
    <Card>
      {(list.error || act.error) && <Alert kind="error">{list.error || act.error}</Alert>}
      <DataTable rows={list.data ?? []} rowKey={(r) => r.request_id} empty={<EmptyState title="No refund requests" />}
        columns={[
          { header: "Invoice", render: (r) => r.invoice_number },
          { header: "Amount", render: (r) => r.amount },
          { header: "Reason", render: (r) => r.reason },
          { header: "Status", render: (r) => <StatusBadge status={r.status} /> },
          { header: "Action", render: (r) => {
            if (!can("billing.refund")) return "-";
            const retry = r.status === "PROCESSING" && !r.reference;
            if (r.status === "PENDING" || retry) return (
              <>
                <Button small busy={act.busy}
                  onClick={() => { if (window.confirm(`Refund INR ${r.amount}?`)) void post(r.request_id, "approve"); }}>{retry ? "Try again" : "Approve"}</Button>{" "}
                {!retry && <Button small variant="danger" busy={act.busy} onClick={() => void post(r.request_id, "reject")}>Reject</Button>}
              </>);
            if (r.status === "MANUAL") return (
              <Button small busy={act.busy} onClick={() => { const reference = window.prompt("Bank reference of the money sent back"); if (reference) void post(r.request_id, "manual-complete", { reference }); }}>Money sent</Button>);
            return "-";
          } },
        ]} />
    </Card>
  );
}

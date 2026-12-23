import { useSearchParams } from "react-router-dom";
import { useAuth } from "../../auth/AuthContext";
import { useScope } from "../../auth/ScopeContext";
import ScopeBar from "../../components/ScopeBar";
import { Alert, Card, DataTable, PageHeader, Tabs } from "../../components/ui";
import { useApi } from "../../hooks/useApi";
import BillingSettings from "./BillingSettings";
import Invoices from "./Invoices";
import Refunds from "./Refunds";
import Renewals from "./Renewals";
import StudentFees from "./StudentFees";

type Row = { provider_id: string; name: string; rate: string | null; billed: string; net_paid: string; outstanding: string };

/** Super Admin: every institute's money on one screen. */
function Overview() {
  const list = useApi<Row[]>("/api/v1/billing/overview");
  return (
    <Card>
      {list.error && <Alert kind="error">{list.error}</Alert>}
      <DataTable rows={list.data ?? []} rowKey={(r) => r.provider_id} columns={[
        { header: "Institute", render: (r) => r.name },
        { header: "Price per student", render: (r) => r.rate ?? "-" },
        { header: "Billed", render: (r) => r.billed },
        { header: "Received", render: (r) => r.net_paid },
        { header: "Outstanding", render: (r) => <strong>{r.outstanding}</strong> },
      ]} />
    </Card>
  );
}

export default function BillingPage() {
  const { can } = useAuth();
  const { providerId } = useScope();
  const [params, setParams] = useSearchParams();
  const tabs = [
    { id: "invoices", label: "Invoices" },
    { id: "students", label: "Student fees" },
    { id: "renewals", label: "Renewals" },
    ...(can("billing.refund_request") ? [{ id: "refunds", label: "Refunds" }] : []),
    ...(can("billing.overview") ? [{ id: "overview", label: "All institutes" }] : []),
    ...(can("billing.routine") ? [{ id: "settings", label: "Billing settings" }] : []),
  ];
  const tab = tabs.some((t) => t.id === params.get("tab")) ? params.get("tab")! : "invoices";

  return (
    <>
      <PageHeader subtitle="Invoices, payments, student fees and renewals" />
      {tab !== "overview" && tab !== "refunds" && <ScopeBar branch={false} />}
      <Tabs tabs={tabs} active={tab} onChange={(id) => setParams({ tab: id })} />
      {tab === "overview" && <Overview />}
      {tab === "refunds" && <Refunds />}
      {/* key: a different institute starts every screen afresh */}
      {providerId && tab === "invoices" && <Invoices key={providerId} providerId={providerId} />}
      {providerId && tab === "students" && <StudentFees key={providerId} providerId={providerId} />}
      {providerId && tab === "renewals" && <Renewals key={providerId} providerId={providerId} />}
      {providerId && tab === "settings" && <BillingSettings key={providerId} providerId={providerId} />}
    </>
  );
}

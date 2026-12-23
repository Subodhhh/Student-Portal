import { useState } from "react";
import { useScope } from "../../auth/ScopeContext";
import { Alert, Card, DataTable, EmptyState, Pagination, SearchField, SelectField, StatusBadge } from "../../components/ui";
import { useApi } from "../../hooks/useApi";
import { API_URL, type Page } from "../../services/api";
import { currentYear, yearChoices } from "./shared";

type Fee = {
  student_id: string; name: string | null; class_level: string | null; branch_id: string | null; fee: string | null; status: string;
  invoice_number: string | null; paid_on: string | null; payment_method: string | null; payment_reference: string | null;
};

/** Each student's fee and whether it is covered by the institute's payments. A Branch Admin gets only their own students. */
export default function StudentFees({ providerId }: { providerId: string }) {
  const { branches } = useScope();
  const [year, setYear] = useState(currentYear());
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const query = new URLSearchParams({ academic_year: year, page: String(page), page_size: "25", ...(status && { status }), ...(q && { q }) });
  const list = useApi<Page<Fee>>(`/api/v1/providers/${providerId}/student-fees?${query}`);
  const incomplete = useApi<{ student_ids: string[] }>(`/api/v1/providers/${providerId}/billing/incomplete-enrollments`);

  return (
    <div className="stack">
      <div className="grid cols-2">
        <SelectField label="Academic year" value={year} onChange={(e) => { setYear(e.target.value); setPage(1); }}>
          {yearChoices().map((y) => <option key={y}>{y}</option>)}
        </SelectField>
        <SelectField label="Fee status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }}>
          <option value="">All</option><option value="PAID">Paid</option><option value="AWAITING_PAYMENT">Awaiting payment</option><option value="NOT_INVOICED">Not invoiced</option>
        </SelectField>
      </div>
      <SearchField label="Student ID" value={q} onChange={(v) => { setQ(v); setPage(1); }} placeholder="STU000001" />
      {!!incomplete.data?.student_ids.length && (
        <Alert kind="warn">{incomplete.data.student_ids.length} student(s) have no academic year, so they are not billed: {incomplete.data.student_ids.slice(0, 10).join(", ")}</Alert>
      )}
      {list.error && <Alert kind="error">{list.error}</Alert>}
      <Card className="p-0 overflow-hidden">
        <DataTable rows={list.data?.items ?? []} rowKey={(f) => f.student_id} empty={<EmptyState title="No billed students for this year" />}
          columns={[
            { header: "Student", render: (f) => <>{f.name ?? f.student_id}<div className="muted small">{f.student_id}</div></> },
            { header: "Class", render: (f) => f.class_level ?? "-" },
            { header: "Branch", render: (f) => branches.find((b) => b.branch_id === f.branch_id)?.name ?? "-" },
            { header: "Fee", render: (f) => f.fee ?? "-" },
            { header: "Invoice", render: (f) => f.invoice_number ?? "-" },
            { header: "Status", render: (f) => <StatusBadge status={f.status} /> },
            { header: "Paid", render: (f) => (f.paid_on ? <span className="small muted">{f.paid_on} {f.payment_method} {f.payment_reference}</span> : "-") },
            { header: "Receipt", render: (f) => (f.status === "PAID"
              ? <a href={`${API_URL}/api/v1/providers/${providerId}/students/${f.student_id}/receipt.pdf?academic_year=${year}`} target="_blank" rel="noreferrer">PDF</a> : "-") },
          ]} />
        <Pagination page={page} pageSize={25} total={list.data?.total ?? 0} onChange={setPage} />
      </Card>
    </div>
  );
}

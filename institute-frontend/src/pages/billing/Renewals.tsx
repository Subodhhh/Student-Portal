import { useState } from "react";
import { useAuth } from "../../auth/AuthContext";
import { Alert, Button, Card, DataTable, EmptyState, SelectField, StatusBadge } from "../../components/ui";
import { useAction, useApi } from "../../hooks/useApi";
import { api } from "../../services/api";

const CLASSES = ["6TH", "7TH", "8TH", "9TH", "10TH", "11TH", "12TH", "DROPPER", "OTHER"];
type Due = { academic_year: string; next_year: string; year_end: string; pause_date: string; candidates: number };
type Candidate = { student_id: string; class_level: string; to_class: string; selected: boolean };
type Request = { request_id: string; academic_year: string; status: string; students: { student_id: string }[]; created_at: string; note: string | null };

/** The Institute Admin asks to continue students; platform staff confirm. A Branch Admin only looks. */
export default function Renewals({ providerId }: { providerId: string }) {
  const { can } = useAuth();
  const due = useApi<Due[]>(`/api/v1/providers/${providerId}/renewals/due`);
  const [year, setYear] = useState("");
  const chosenYear = year || due.data?.[0]?.academic_year || "";
  const canSee = can("billing.renewal_request") || can("billing.renewal_confirm");
  const requests = useApi<Request[]>(canSee ? `/api/v1/renewal-requests?provider_id=${providerId}` : null);

  return (
    <div className="stack">
      {due.error && <Alert kind="error">{due.error}</Alert>}
      {due.data?.length === 0 && <EmptyState title="No students are due for renewal" />}
      {!!due.data?.length && (
        <>
          <SelectField label="Ending academic year" value={chosenYear} onChange={(e) => setYear(e.target.value)}>
            {due.data.map((d) => <option key={d.academic_year} value={d.academic_year}>{d.academic_year} ({d.candidates} students, tests pause after {d.pause_date})</option>)}
          </SelectField>
          <CandidateList key={chosenYear} providerId={providerId} year={chosenYear} onSent={requests.reload} />
        </>
      )}
      {requests.data && <RequestList rows={requests.data} onDecided={() => { requests.reload(); due.reload(); }} />}
    </div>
  );
}

function CandidateList({ providerId, year, onSent }: { providerId: string; year: string; onSent: () => void }) {
  const { can } = useAuth();
  const found = useApi<Candidate[]>(`/api/v1/providers/${providerId}/renewals/candidates?academic_year=${year}`);
  // Only what the user changed is kept; everything else follows the server's suggestion.
  const [ticks, setTicks] = useState<Record<string, boolean>>({});
  const [classes, setClasses] = useState<Record<string, string>>({});
  const act = useAction();
  const ticked = (c: Candidate) => ticks[c.student_id] ?? c.selected;
  const chosen = (found.data ?? []).filter(ticked);
  const ask = can("billing.renewal_request");

  return (
    <Card>
      <h3>Do you want to continue these students for the next academic year?</h3>
      {(found.error || act.error) && <Alert kind="error">{found.error || act.error}</Alert>}
      <DataTable rows={found.data ?? []} rowKey={(c) => c.student_id}
        columns={[
          { header: "Continue", render: (c) => <input type="checkbox" aria-label={`Continue ${c.student_id}`} disabled={!ask} checked={ticked(c)} onChange={(e) => setTicks({ ...ticks, [c.student_id]: e.target.checked })} /> },
          { header: "Student", render: (c) => c.student_id },
          { header: "Current class", render: (c) => c.class_level },
          { header: "Next class", render: (c) => (
            <select aria-label={`Next class of ${c.student_id}`} disabled={!ask} value={classes[c.student_id] ?? c.to_class} onChange={(e) => setClasses({ ...classes, [c.student_id]: e.target.value })}>
              {CLASSES.map((v) => <option key={v}>{v}</option>)}
            </select>) },
        ]} />
      {ask && (
        <Button busy={act.busy} disabled={chosen.length === 0} onClick={() => void act.run(async () => {
          await api(`/api/v1/providers/${providerId}/renewal-requests`, { method: "POST", body: { academic_year: year, students: chosen.map((c) => ({ student_id: c.student_id, class_level: classes[c.student_id] ?? c.to_class })) } });
          onSent();
        })}>Send request ({chosen.length})</Button>
      )}
    </Card>
  );
}

function RequestList({ rows, onDecided }: { rows: Request[]; onDecided: () => void }) {
  const { can } = useAuth();
  const act = useAction();
  const decide = (id: string, action: "confirm" | "reject", body: unknown) =>
    act.run(async () => { await api(`/api/v1/renewal-requests/${id}/${action}`, { method: "POST", body }); onDecided(); });
  return (
    <Card>
      <h3>Renewal requests</h3>
      {act.error && <Alert kind="error">{act.error}</Alert>}
      <DataTable rows={rows} rowKey={(r) => r.request_id} empty={<EmptyState title="No requests yet" />}
        columns={[
          { header: "Sent", render: (r) => new Date(r.created_at).toLocaleDateString() },
          { header: "For year", render: (r) => r.academic_year },
          { header: "Students", render: (r) => r.students.length },
          { header: "Status", render: (r) => <><StatusBadge status={r.status} />{r.note && <div className="muted small">{r.note}</div>}</> },
          { header: "Decision", render: (r) => (r.status === "PENDING" && can("billing.renewal_confirm") ? (
            <>
              {/* Confirming moves the students to the new class at once. */}
              <Button small busy={act.busy} onClick={() => { if (window.confirm(`Confirm ${r.students.length} student(s)? They move to their new class immediately.`)) void decide(r.request_id, "confirm", {}); }}>Confirm</Button>{" "}
              <Button small variant="danger" busy={act.busy} onClick={() => { const note = window.prompt("Why is this rejected? (at least 5 characters)"); if (note) void decide(r.request_id, "reject", { note }); }}>Reject</Button>
            </>) : "-") },
        ]} />
    </Card>
  );
}

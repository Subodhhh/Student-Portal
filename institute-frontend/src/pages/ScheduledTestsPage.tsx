import { useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, DataTable, EmptyState, PageHeader, Pagination, SelectField, Spinner, StatusBadge } from "../components/ui";
import { useAction, useApi } from "../hooks/useApi";
import { api, type Page } from "../services/api";
import { TEST_TYPE_LABEL, type ScheduledTest } from "../services/createTest";
import { StudentCount } from "../components/StudentCount";

// Test -> Scheduled Tests: Daily, Weekly and Global tests the caller may see (the API scopes the list: admins their branches,
// teachers the tests that target students they teach one of the test's subjects to). A draft plan is activated here and a plan without
// an exam can be generated here (formerly the Exam Plans page; the same APIs and permissions).
const STATE_TEXT: Record<string, string> = {
  PUBLISHED: "Published and delivered", PUBLISHED_DELIVERY_PENDING: "Published, delivery in progress", DELIVERY_FAILED: "Published, delivery failed (retrying)",
  PUBLICATION_FAILED: "Not published (failed)", PUBLISHING: "Publishing", CANCELLED: "Cancelled", NOT_PUBLISHED: "Not published",
  // a published Global Test date whose exam is generated at the paper deadline
  SCHEDULED: "Published; the exam is generated at the paper deadline", GENERATION_FAILED: "Published; generation stopped (retry on the date's page)",
  NO_EXAM: "Generated; no eligible students",
};

export default function ScheduledTestsPage({ only }: { only?: "DAILY" } = {}) {   // only: the Daily Test list in the sidebar
  const { can } = useAuth();
  const [page, setPage] = useState(1);
  const [type, setType] = useState<string>(only ?? "");
  const list = useApi<Page<ScheduledTest>>(`/api/v1/tests?page=${page}&page_size=25${type ? `&test_type=${type}` : ""}`);
  const act = useAction();
  const [job, setJob] = useState<{ status: string; exam_id: string | null; error: string | null } | null>(null);
  const fmt = (v: string) => new Date(v).toLocaleString();
  return (
    <div className="stack">
      <PageHeader subtitle={only ? "Every Daily Test you may see, with its state, schedule and audience." : "Daily, Weekly and Global tests you may see, with their state, schedule and audience."}
        actions={can("test.create") && (only ? <Link className="btn" to="/tests/daily/new">Create New Daily Test</Link>
          : <div className="row"><Link className="btn" to="/tests/daily/new">Daily Test</Link><Link className="btn secondary" to="/tests/weekly/new">Weekly Test</Link></div>)} />
      {!only && <div className="toolbar">
        <SelectField label="Type" value={type} onChange={(e) => { setType(e.target.value); setPage(1); }}>
          <option value="">All types</option><option value="DAILY">Daily</option><option value="WEEKLY">Weekly</option><option value="GLOBAL">Global</option>
        </SelectField>
      </div>}
      {list.error && <Alert kind="error">{list.error}</Alert>}
      {act.error && <Alert kind="error">{act.error}</Alert>}
      {job && <Alert kind={job.status === "FAILED" ? "error" : job.status === "PARTIAL" ? "warn" : "success"}>
        Generation {job.status.toLowerCase()}{job.error ? `: ${job.error}` : ""}. {job.exam_id && <Link to={`/exams/${job.exam_id}`}>Open the exam</Link>}
      </Alert>}
      {list.loading && !list.data ? <Spinner /> : (
        <>
          <DataTable rows={list.data?.items ?? []} rowKey={(t) => t.plan_id ?? `occ-${t.occurrence_id}`}
            empty={<EmptyState title={only ? "No Daily Tests yet" : "No scheduled tests yet"} hint={can("test.create") ? (only ? "Create one to see it here." : "Create a Daily or Weekly Test to see it here.") : undefined} />}
            columns={[
              { header: "Test", render: (t) => <>{t.exam_id ? <Link to={`/exams/${t.exam_id}`}>{t.name}</Link>
                : t.occurrence_id ? <Link to={`/tests/global/occurrences/${t.occurrence_id}`} state={{ generated: t.state === "NO_EXAM" }}>{t.name}</Link> : t.name}
                {t.submission_deadline && t.state === "SCHEDULED" && <div className="muted small">Papers accepted until {fmt(t.submission_deadline)}</div>}
                {t.series_id && <div className="muted small"><Link to={`/tests/weekly/${t.series_id}`}>Weekly Test plan</Link></div>}</> },
              { header: "Type", render: (t) => <Badge tone={t.test_type === "GLOBAL" ? "info" : undefined}>{TEST_TYPE_LABEL[t.test_type] ?? t.test_type}</Badge> },
              { header: "State", render: (t) => <span title={t.error ?? undefined}><StatusBadge status={t.state} /> <span className="muted small">{STATE_TEXT[t.state] ?? ""}</span></span> },
              { header: "Window", render: (t) => `${fmt(t.start_at)} – ${fmt(t.end_at)}` },
              { header: "Subjects", render: (t) => t.subjects.join(", ") },
              { header: "Audience", render: (t) => [t.audience.branches.length ? `branches: ${t.audience.branches.join(", ")}` : "", t.audience.batches.length ? `batches: ${t.audience.batches.join(", ")}` : "",
                t.audience.students ? `${t.audience.students} individual student(s)` : ""].filter(Boolean).join(" · ") || (t.audience.type === "GLOBAL" ? "Eligible students of every contributing institute" : t.audience.type) },
              { header: "Assigned", render: (t) => (t.exam_id ? <StudentCount count={t.assigned_students} url={`/api/v1/exams/${t.exam_id}/assignments`} title={`Students assigned to ${t.name}`} context="The students this exam is assigned to that you may see, with their attempt status." /> : t.assigned_students) },
              { header: "Questions / marks", render: (t) => (t.question_count == null ? "—" : `${t.question_count} / ${t.total_marks}`) },
              { header: "Provider / branch", render: (t) => [t.provider_name, t.home_branch].filter(Boolean).join(" · ") },
              { header: "", render: (t) => (
                <div className="row">
                  {t.plan_status === "DRAFT" && can("examplan.manage") && <Button small variant="secondary" busy={act.busy} onClick={() => void act.run(async () => {
                    await api(`/api/v1/exam-plans/${t.plan_id}`, { method: "PATCH", body: { status: "ACTIVE" } });
                    list.reload();
                  })}>Activate</Button>}
                  {t.plan_status === "ACTIVE" && !t.exam_id && can("exam.generate") && <Button small busy={act.busy} onClick={() => void act.run(async () => {
                    setJob(await api(`/api/v1/exam-plans/${t.plan_id}/generate`, { method: "POST", body: {} }));
                    list.reload();
                  })}>Generate now</Button>}
                </div>
              ) },
            ]} />
          {list.data && <Pagination page={page} pageSize={25} total={list.data.total} onChange={setPage} />}
        </>
      )}
    </div>
  );
}

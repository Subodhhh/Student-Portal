import { useState } from "react";
import { useAuth } from "../auth/AuthContext";
import { Alert, Button, DataTable, Modal } from "./ui";
import { API_URL, api, type Page } from "../services/api";

// Bulk student upload (CSV / Excel / Word): choose the level, check the file, review, confirm, watch the enrolment, resend links.
// The server checks everything and creates nothing until "Import" is pressed; rows are enrolled a few at a time, so the progress bar is real.

type Mode = "BRANCH" | "INSTITUTE";
type Summary = { job_id: string; mode: Mode; status: "PREVIEW" | "RUNNING" | "DONE"; total: number; file_name: string;
  counts: { VALID: number; INVALID: number; SKIPPED: number; ENROLLED: number; FAILED: number }; new_students: number;
  links: { PENDING: number; SENT: number; FAILED: number }; resent?: number };
type Row = { row_no: number; status: string; errors: string[]; warning: string | null; name: string; email: string | null; branch: string | null; student_id: string | null };

const COLUMNS: Record<Mode, string> = {
  BRANCH: "first_name, last_name, email, phone, class_level, academic_year, batches",
  INSTITUTE: "branch_name, first_name, last_name, email, phone, class_level, academic_year, batches",
};

/** Download through fetch so the session cookie goes with it, whatever origin the API is on. */
async function download(path: string, filename: string) {
  const r = await fetch(`${API_URL}${path}`, { credentials: "include" });
  if (!r.ok) throw new Error("The download failed.");
  const url = URL.createObjectURL(await r.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

export function StudentImportDialog({ providerId, branchId, onClose, onDone }: { providerId: string; branchId: string; onClose: () => void; onDone: () => void }) {
  const { me } = useAuth();
  // the server decides; this only decides whether to offer the institute level
  const mayInstitute = !!me?.assignments.some((a) => (a.role === "PROVIDER_ADMIN" && a.provider_id === providerId) || a.role === "SUPER_ADMIN" || a.role === "ADMIN");
  const [mode, setMode] = useState<Mode>("BRANCH");
  const [file, setFile] = useState<File | null>(null);
  const [job, setJob] = useState<Summary | null>(null);
  const [problems, setProblems] = useState<Row[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const attempt = async (work: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await work(); } catch (e) { setError(e instanceof Error ? e.message : "Something went wrong."); } finally { setBusy(false); }
  };

  const check = () => attempt(async () => {
    const form = new FormData();
    form.set("file", file!); form.set("mode", mode);
    if (mode === "BRANCH") form.set("branch_id", branchId); else form.set("provider_id", providerId);
    const s = await api<Summary>("/api/v1/student-imports", { method: "POST", form });
    setJob(s);
    const [bad, skipped] = await Promise.all(["INVALID", "SKIPPED"].map((st) => api<Page<Row>>(`/api/v1/student-imports/${s.job_id}/rows?status=${st}&page_size=100`)));
    setProblems([...bad.items, ...skipped.items].sort((a, b) => a.row_no - b.row_no));
  });

  const start = () => attempt(async () => {
    let s = await api<Summary>(`/api/v1/student-imports/${job!.job_id}/confirm`, { method: "POST" });
    setJob(s);
    while (s.status !== "DONE") { s = await api<Summary>(`/api/v1/student-imports/${job!.job_id}/run`, { method: "POST" }); setJob(s); }
  });

  const resend = () => attempt(async () => setJob(await api<Summary>(`/api/v1/student-imports/${job!.job_id}/resend-links`, { method: "POST" })));
  const report = () => attempt(() => download(`/api/v1/student-imports/${job!.job_id}/report.csv`, "student-import-report.csv"));
  const template = (fmt: string) => attempt(() => download(`/api/v1/student-imports/template?mode=${mode}&format=${fmt}`, `students-${mode.toLowerCase()}-template.${fmt}`));

  const finished = job?.status === "DONE";
  const toDo = job ? job.counts.VALID + job.counts.ENROLLED + job.counts.FAILED : 0;
  return (
    <Modal title="Bulk upload students" onClose={() => (finished ? onDone() : onClose())}>
      {error && <Alert kind="error">{error}</Alert>}

      {!job && (
        <div className="stack">
          {mayInstitute && (
            <fieldset className="field">
              <legend>Upload level</legend>
              <label className="row checkbox-field"><input type="radio" name="level" checked={mode === "BRANCH"} onChange={() => setMode("BRANCH")} /> Branch level: every student joins this branch</label>
              <label className="row checkbox-field"><input type="radio" name="level" checked={mode === "INSTITUTE"} onChange={() => setMode("INSTITUTE")} /> Institute level: each student names the branch</label>
            </fieldset>
          )}
          <p className="muted small">
            A CSV, Excel (.xlsx) or Word (.docx, one table) file with the columns <code>{COLUMNS[mode]}</code>. Every student needs an email and a 10-digit phone number.
            Write <code>batches</code> as <code>JEE-A | NEET-B</code>; to choose subjects, <code>JEE-A[Physics;Chemistry]</code> (without brackets: all of the batch's subjects).
            Branch, batch and subject names must exist already. Each student is e-mailed a link to set a password, valid for 24 hours.
          </p>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            Template:
            {(["csv", "xlsx", "docx"] as const).map((f) => (
              <Button key={f} small variant="secondary" disabled={busy} onClick={() => void template(f)}>{f === "csv" ? "CSV" : f === "xlsx" ? "Excel" : "Word"}</Button>
            ))}
          </div>
          <label>File <input type="file" accept=".csv,.xlsx,.docx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
          <div className="modal-actions">
            <Button variant="secondary" onClick={onClose}>Cancel</Button>
            <Button busy={busy} disabled={!file} onClick={() => void check()}>Check file</Button>
          </div>
        </div>
      )}

      {job?.status === "PREVIEW" && (
        <div className="stack">
          <Alert kind={job.counts.INVALID ? "warn" : "success"}>
            <strong>{job.counts.VALID} of {job.total} students are ready to import</strong> ({job.new_students} new, {job.counts.VALID - job.new_students} already registered with the portal).
            {job.counts.SKIPPED > 0 && <> {job.counts.SKIPPED} already enrolled here and will be skipped.</>}
            {job.counts.INVALID > 0 && <> {job.counts.INVALID} rows have problems and will be left out.</>}
          </Alert>
          {problems.length > 0 && (
            <DataTable rows={problems} rowKey={(r) => String(r.row_no)}
              columns={[{ header: "Row", render: (r) => r.row_no }, { header: "Student", render: (r) => `${r.name || "—"} ${r.email ?? ""}` },
                { header: "Problem", render: (r) => r.errors.join(" ") }]} />
          )}
          <div className="modal-actions">
            <Button variant="secondary" disabled={busy} onClick={() => { setJob(null); setProblems([]); }}>Choose another file</Button>
            <Button variant="secondary" disabled={busy} onClick={() => void report()}>Download report</Button>
            <Button busy={busy} disabled={job.counts.VALID === 0} onClick={() => void start()}>Import {job.counts.VALID} students</Button>
          </div>
        </div>
      )}

      {job && job.status !== "PREVIEW" && (
        <div className="stack">
          <progress max={toDo} value={job.counts.ENROLLED + job.counts.FAILED + job.counts.SKIPPED} style={{ width: "100%" }} aria-label="Import progress" />
          <Alert kind={finished ? (job.counts.FAILED || job.links.FAILED ? "warn" : "success") : "info"}>
            <strong>{finished ? "Import finished: " : "Importing… "}{job.counts.ENROLLED} enrolled</strong>
            {job.counts.FAILED > 0 && <>, {job.counts.FAILED} could not be enrolled</>}
            {job.counts.SKIPPED > 0 && <>, {job.counts.SKIPPED} skipped</>}
            . Setup links: {job.links.SENT} sent{job.links.FAILED > 0 && <>, {job.links.FAILED} failed</>}.
            {job.resent !== undefined && <> {job.resent} sent again.</>}
          </Alert>
          {finished && (
            <div className="modal-actions">
              <Button variant="secondary" disabled={busy} onClick={() => void resend()}>Resend setup links</Button>
              <Button variant="secondary" disabled={busy} onClick={() => void report()}>Download report</Button>
              <Button onClick={onDone}>Close</Button>
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

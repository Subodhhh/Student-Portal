/* Question papers read by the paper reader (PDF or Word): upload one, follow its reading, then open its review page (/papers/reads/:jobId).
   This is separate from the older "Upload a question file" flow; nothing here touches the Question Bank until a paper is created. */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { useAction, useApi } from "../hooks/useApi";
import { api, errorMessage, type Page } from "../services/api";
import { isBusy, readPath, type ReadJob } from "../services/paperReads";
import { Alert, Badge, Button, Card, EmptyState, SelectField } from "./ui";

type Subject = { subject_id: string; name: string };
const POLL_MS = 5000;
type Layout = "PAPER" | "ONE" | "TWO" | "THREE";
const LAYOUTS: [Layout, string][] = [
  ["PAPER", "Question paper only"],
  ["ONE", "One file: questions with answers and solutions"],
  ["TWO", "Two files: question paper, answers and solutions"],
  ["THREE", "Three files: question paper, answer key, solutions"],
];
const ANSWER_TYPES = ".pdf,.docx,.xlsx,.csv";
const TONE: Record<ReadJob["status"], "ok" | "warn" | "danger" | "info"> = { UPLOADED: "info", READING: "info", REVIEW: "warn", DONE: "ok", FAILED: "danger", CANCELLED: "danger" };
const LABEL: Record<ReadJob["status"], string> = { UPLOADED: "Waiting", READING: "Reading", REVIEW: "Ready to review", DONE: "Paper created", FAILED: "Failed", CANCELLED: "Cancelled" };

export function PaperReads({ providerId, branchId, branchField, subjects }: { providerId: string; branchId: string; branchField: ReactNode; subjects: Subject[] }) {
  const { can } = useAuth();
  const list = useApi<Page<ReadJob>>(`/api/v1/paper-reads?provider_id=${providerId}&page_size=20`);
  const [subjectId, setSubjectId] = useState("");
  const [progress, setProgress] = useState<number | null>(null);
  const [layout, setLayout] = useState<Layout | "">("");
  const file = useRef<HTMLInputElement>(null);
  const answerKey = useRef<HTMLInputElement>(null);
  const solutions = useRef<HTMLInputElement>(null);
  const up = useAction();
  const items = list.data?.items ?? [];
  const busy = items.some(isBusy);
  useEffect(() => {                                                    // follow the reading while any paper is being read
    if (!busy) return undefined;
    const timer = setInterval(list.reload, POLL_MS);
    return () => clearInterval(timer);
  }, [busy, list.reload]);
  const upload = () => up.run(async () => {
    if (!layout) throw new Error("Choose what you are uploading first.");
    const f = file.current?.files?.[0];
    if (!f) throw new Error("Choose the paper (PDF or Word) first.");
    const key = layout === "THREE" ? answerKey.current?.files?.[0] : undefined;
    const solved = layout === "TWO" || layout === "THREE" ? solutions.current?.files?.[0] : undefined;
    if (layout === "TWO" && !solved) throw new Error("Choose the answers and solutions file.");
    if (layout === "THREE" && !key && !solved) throw new Error("Choose the answer key, the solutions file, or both.");
    if (!subjectId) throw new Error("Choose the subject.");
    const form = new FormData();
    form.append("file", f);
    form.append("layout", layout);
    if (key) form.append("answer_key", key);
    if (solved) form.append("solutions", solved);
    form.append("subject_id", subjectId);
    form.append("target", "BRANCH");
    form.append("branch_id", branchId);
    setProgress(0);
    try {
      await api<ReadJob>("/api/v1/paper-reads", { method: "POST", form });
      for (const input of [file, answerKey, solutions]) if (input.current) input.current.value = "";
      list.reload();                                            // the new paper appears in the list; its reading is followed there
    } finally { setProgress(null); }
  });
  const cancel = (id: string) => api(`${readPath(id)}/cancel`, { method: "POST" }).then(list.reload).catch((e) => alert(errorMessage(e)));

  return (
    <Card>
      <h2>Read a paper (PDF or Word)</h2>
      <p className="muted small">
        The paper is read in the background, up to 100 pages. Answers and solutions can be uploaded with it (PDF, Word, Excel or CSV), only at the same time. Then you check every question beside the page it came from, correct it and confirm it.
        The paper can be made only when every question is confirmed. Nothing enters the Question Bank.
      </p>
      {can("paper.upload") && (
        <div className="row" style={{ alignItems: "flex-end", gap: "1rem", flexWrap: "wrap" }}>
          {branchField}
          <SelectField label="What are you uploading?" value={layout} onChange={(e) => setLayout(e.target.value as Layout | "")}>
            <option value="">Choose…</option>
            {LAYOUTS.map(([value, words]) => <option key={value} value={value}>{words}</option>)}
          </SelectField>
          <SelectField label="Subject for the paper" value={subjectId} onChange={(e) => setSubjectId(e.target.value)}>
            <option value="">Choose…</option>
            {subjects.map((s) => <option key={s.subject_id} value={s.subject_id}>{s.name}</option>)}
          </SelectField>
          {layout && <div className="field"><label htmlFor="paper-read-file">Paper file</label><input id="paper-read-file" type="file" ref={file} accept=".pdf,.docx,application/pdf" /></div>}
          {layout === "THREE" && <div className="field"><label htmlFor="paper-read-key">Answer key file</label><input id="paper-read-key" type="file" ref={answerKey} accept={ANSWER_TYPES} /></div>}
          {(layout === "TWO" || layout === "THREE") && (
            <div className="field"><label htmlFor="paper-read-solutions">{layout === "TWO" ? "Answers and solutions file" : "Solutions file"}</label>
              <input id="paper-read-solutions" type="file" ref={solutions} accept={ANSWER_TYPES} /></div>
          )}
          <Button onClick={upload} busy={up.busy}>{progress === null ? "Upload and read" : "Uploading…"}</Button>
        </div>
      )}
      {up.error && <Alert kind="error">{up.error}</Alert>}
      {list.error && <Alert kind="error">{list.error}</Alert>}
      {items.length === 0 ? <EmptyState title="No papers read yet" /> : (
        <table className="table">
          <thead><tr><th>File</th><th>Status</th><th>Questions</th><th /></tr></thead>
          <tbody>
            {items.map((j) => (
              <tr key={j.job_id}>
                <td>{j.file_name}</td>
                <td><Badge tone={TONE[j.status]}>{LABEL[j.status]}</Badge>{isBusy(j) && j.page_count > 0 && <span className="small muted"> page {j.pages_done} of {j.page_count}</span>}
                  {j.last_error && <div className="small muted">{j.last_error}</div>}</td>
                <td>{j.status === "REVIEW" || j.status === "DONE" ? `${j.question_count} (${j.flagged_count} to check)` : "—"}</td>
                <td>
                  {j.status === "REVIEW" && <Link className="btn small" to={`/papers/reads/${j.job_id}`}>Review</Link>}{" "}
                  {(isBusy(j) || j.status === "REVIEW") && can("paper.upload") && <Button small variant="secondary" onClick={() => cancel(j.job_id)}>Discard</Button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

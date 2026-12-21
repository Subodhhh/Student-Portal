import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { paperActions } from "../auth/roles";
import { Alert, Button, Card, ConfirmDialog, DataTable, EmptyState, Field, Modal, PageHeader, SelectField, Spinner, StatusBadge, TextAreaField } from "../components/ui";
import { useAction, useApi } from "../hooks/useApi";
import { ApiError, API_URL, api, downloadFile } from "../services/api";
import { MathText } from "../components/MathText";
import { RecognitionPreview } from "../components/RecognitionPreview";
import type { FieldName } from "../components/recognitionModel";
import { marksText, PAPER_STATUS_HINT, type QuestionVersion } from "../services/questions";
import { QuestionPicture, TypeBadge, TypedAnswerView } from "../components/questionBank";

type PV = { paper_version_id: string; paper_id: string; version_no: number; status: string; question_count: number; total_marks: string | null; created_at: string; published_at?: string | null };
type PaperRow = { paper_id: string; scope?: string; subject_id: string; title: string; latest_version: PV | null };
type Q = { question_version_id: string; version_no: number; stem: string; option_a: string; option_b: string; option_c: string; option_d: string; correct_option: string | null; marks_positive: string | null; marks_negative: string | null; explanation: string | null; topic: string | null; answers_hidden?: boolean }
  & Pick<QuestionVersion, "question_type" | "content" | "answer_key" | "question_id" | "stem_image_id" | "option_a_image_id" | "option_b_image_id" | "option_c_image_id" | "option_d_image_id" | "explanation_image_id">;
type Detail = PaperRow & { questions: Q[]; history: { event: string; from: string | null; to: string | null; reason: string | null; at: string }[] };
type UploadError = { row: number | null; field: string | null; message: string };

export function PaperDetailPage() {
  const { versionId = "" } = useParams();
  const { me } = useAuth();
  const d = useApi<Detail>(`/api/v1/paper-versions/${versionId}`);
  const versions = useApi<PV[]>(d.data ? `/api/v1/papers/${d.data.paper_id}/versions` : null);
  const [confirm, setConfirm] = useState<null | "approve" | "approve-publish" | "publish" | "withdraw" | "override">(null);
  const [publishedNotice, setPublishedNotice] = useState(false);
  const [reason, setReason] = useState("");
  const [toStatus, setToStatus] = useState("PUBLISHED");
  const [editing, setEditing] = useState<{ position: number; q: Q; marks?: boolean } | null>(null);
  const navigate = useNavigate();
  const act = useAction();
  const dl = useAction();
  if (d.loading) return <Spinner />;
  if (d.error || !d.data) return <Alert kind="error">{d.error || "Not found"}</Alert>;
  const v = d.data.latest_version!;
  const allow = paperActions(me, d.data.scope);
  const downloadable = ["APPROVED", "PUBLISHED", "SUPERSEDED"].includes(v.status);
  // a question without marks of its own blocks approval here (a test that decides the marks can still use it through the test wizard)
  const unmarked = d.data.questions.map((q, i) => ({ q, position: i + 1 })).filter((x) => x.q.marks_positive === null);
  const canEditMarks = allow.correct && ["VALIDATED", "APPROVED", "PUBLISHED"].includes(v.status);
  const noMarksTip = unmarked.length ? `${unmarked.length} question${unmarked.length === 1 ? " has" : "s have"} no marks: assign marks first.` : undefined;
  const run = () => act.run(async () => {
    const body = confirm === "override" ? { to_status: toStatus, reason } : confirm === "withdraw" ? { reason } : { note: reason || null };
    await api(`/api/v1/paper-versions/${versionId}/${confirm === "override" ? "override-status" : confirm}`, { method: "POST", body });
    setConfirm(null); setReason(""); d.reload();
  });
  return (
    <>
      <PageHeader crumbs={[<Link key="papers" to="/papers">Question Bank & Papers</Link>, d.data.title]} title={`${d.data.title} — v${v.version_no}`} subtitle={`${v.question_count} questions · ${v.total_marks === null ? "marks set by the test" : `${v.total_marks} marks`}`}
        actions={<><StatusBadge status={v.status} />
          {/* the server enforces the same rule on every download */}
          {downloadable && <Button variant="secondary" busy={dl.busy} onClick={() => void dl.run(() => downloadFile(`/api/v1/paper-versions/${versionId}/pdf`, "question-paper.pdf"))}>Download Question Paper</Button>}
          {/* offered when this page shows the answers; the server refuses the key otherwise, whatever the page shows */}
          {downloadable && !d.data.questions.some((q) => q.answers_hidden) && <Button variant="secondary" busy={dl.busy}
            onClick={() => void dl.run(() => downloadFile(`/api/v1/paper-versions/${versionId}/answer-key`, "answer-key.pdf"))}>Download Answer Key</Button>}
          {allow.approve && v.status === "VALIDATED" && <Button disabled={unmarked.length > 0} title={noMarksTip} onClick={() => setConfirm("approve")}>Approve</Button>}
          {allow.approve && allow.publish && v.status === "VALIDATED" && <Button disabled={unmarked.length > 0} title={noMarksTip} onClick={() => setConfirm("approve-publish")}>Approve & publish</Button>}
          {allow.publish && v.status === "APPROVED" && <Button onClick={() => setConfirm("publish")}>Publish</Button>}
          {allow.withdraw && (v.status === "VALIDATED" || v.status === "APPROVED" || v.status === "PUBLISHED") && <Button variant="danger" onClick={() => setConfirm("withdraw")}>{v.status === "VALIDATED" ? "Reject draft" : "Withdraw"}</Button>}
          {allow.override && ["VALIDATED", "APPROVED", "PUBLISHED"].includes(v.status)
            && <Button variant="secondary" onClick={() => (v.status === "PUBLISHED" ? setPublishedNotice(true) : setConfirm("override"))}>Override status</Button>}</>} />
      {dl.error && <Alert kind="error">{dl.error}</Alert>}
      <Alert kind="info"><strong>{PAPER_STATUS_HINT[v.status] ?? v.status}</strong>{" "}{v.status === "VALIDATED" ? "A correction saves a new version; nothing is overwritten." : "Versions are immutable: exams already generated keep the exact version they used, and a correction creates the next version, which you approve and publish again."}</Alert>
      {v.status === "VALIDATED" && unmarked.length > 0 && <Alert kind="error">{unmarked.length} question{unmarked.length === 1 ? " has" : "s have"} no marks. Assign marks before you can approve.</Alert>}
      <div style={{ height: "var(--space-4)" }} />
      <div className="stack">
        <Card>
          <h2>Questions (preview — visible to authorized staff only)</h2>
          {d.data.questions.map((q, i) => (
            <article key={q.question_version_id} style={{ borderBottom: "1px solid var(--c-border)", padding: "var(--space-3) 0" }}>
              <div className="row between"><strong>{i + 1}. <TypeBadge type={q.question_type} /> <MathText text={q.stem} /></strong>
                {allow.correct && v.status !== "WITHDRAWN" && (!q.question_type || q.question_type === "MCQ_SINGLE")
                  && <Button variant="secondary" small onClick={() => setEditing({ position: i + 1, q })}>Correct</Button>}</div>
              {q.marks_positive === null && v.status !== "WITHDRAWN" && v.status !== "SUPERSEDED"
                ? (canEditMarks
                  ? <button type="button" onClick={() => setEditing({ position: i + 1, q, marks: true })}
                      style={{ background: "none", border: 0, padding: 0, color: "var(--c-danger)", textDecoration: "underline", cursor: "pointer", font: "inherit" }}>
                      Marks are not assigned to this question. Assign marks</button>
                  : <span style={{ color: "var(--c-danger)" }}>Marks are not assigned to this question.</span>)
                : <span className="muted small">({marksText(q)}{q.topic ? ` · ${q.topic}` : ""})</span>}
              {q.marks_positive !== null && canEditMarks && <>{" "}<button type="button" className="small" onClick={() => setEditing({ position: i + 1, q, marks: true })}
                style={{ background: "none", border: 0, padding: 0, color: "var(--c-primary)", textDecoration: "underline", cursor: "pointer", font: "inherit" }}>Edit marks</button></>}
              {q.stem_image_id && <QuestionPicture assetId={q.stem_image_id} alt="Question picture" />}
              {q.question_type && q.question_type !== "MCQ_SINGLE"
                ? <><TypedAnswerView v={q as unknown as QuestionVersion} />
                  {allow.correct && <p className="small muted">MSQ and NAT questions are corrected in the Question Bank (a new version); then build the paper again.</p>}</>
                : <ol type="A" style={{ margin: "6px 0" }}>{[q.option_a, q.option_b, q.option_c, q.option_d].map((o, k) => { const pic = [q.option_a_image_id, q.option_b_image_id, q.option_c_image_id, q.option_d_image_id][k];
                    return <li key={k} style={q.correct_option === "ABCD"[k] ? { fontWeight: 700, color: "var(--c-ok)" } : undefined}><MathText text={o} />{pic && <QuestionPicture assetId={pic} alt={`Option ${"ABCD"[k]} picture`} />}</li>; })}</ol>}
              {q.explanation && <p className="small muted">Explanation: <MathText text={q.explanation} /></p>}
              {q.explanation_image_id && <QuestionPicture assetId={q.explanation_image_id} alt="Solution picture" />}
              {q.answers_hidden && <p className="small muted">Answer and explanation are hidden until your students' review window opens.</p>}
            </article>
          ))}
        </Card>
        <VersionChanges current={v} versions={versions.data} questions={d.data.questions} />
        <Card>
          <h2>Versions</h2>
          <p className="muted small">{d.data.scope === "GLOBAL" ? "Platform paper: providers may use it; only platform administrators change it." : "Exams always keep the exact version they were generated with."}</p>
          <DataTable rows={versions.data ?? []} rowKey={(x) => x.paper_version_id} empty={versions.loading ? <Spinner /> : <EmptyState title="No versions" />}
            columns={[
              { header: "Version", render: (x) => (x.paper_version_id === versionId ? <strong>v{x.version_no} (this one)</strong> : <Link to={`/papers/${x.paper_version_id}`}>v{x.version_no}</Link>) },
              { header: "Questions", render: (x) => x.question_count }, { header: "Marks", render: (x) => (x.total_marks === null ? "Set by the test" : Number(x.total_marks)) },
              { header: "Created", render: (x) => new Date(x.created_at).toLocaleString() }, { header: "Status", render: (x) => <StatusBadge status={x.status} /> },
            ]} />
        </Card>
        <Card>
          <h2>History</h2>
          <DataTable rows={d.data.history} rowKey={(h) => h.at + h.event} columns={[{ header: "When", render: (h) => new Date(h.at).toLocaleString() }, { header: "Event", render: (h) => h.event }, { header: "From → to", render: (h) => `${h.from ?? "—"} → ${h.to ?? "—"}` }, { header: "Reason", render: (h) => h.reason ?? "" }]} />
        </Card>
      </div>
      {confirm && (
        <ConfirmDialog title={confirm === "approve-publish" ? "Approve and publish this version" : `${confirm[0].toUpperCase()}${confirm.slice(1)} this version`} message={confirm === "override" ? "Override. Your reason is recorded permanently." : confirm === "withdraw" ? "Withdrawn papers cannot be used in new exams." : confirm === "approve-publish" ? "Approves and publishes in one step: students' exams can use it straight away. Both steps are recorded in the paper history." : "This action is recorded in the paper history."}
          danger={confirm === "withdraw"} busy={act.busy} onCancel={() => setConfirm(null)} onConfirm={() => void run()}>
          {act.error && <Alert kind="error">{act.error}</Alert>}
          {confirm === "override" && <SelectField label="New status" value={toStatus} onChange={(e) => setToStatus(e.target.value)}>{["VALIDATED", "APPROVED", "PUBLISHED", "WITHDRAWN"].filter((s) => s !== v.status).map((s) => <option key={s}>{s}</option>)}</SelectField>}
          <TextAreaField label={confirm === "override" || confirm === "withdraw" ? "Reason (required)" : "Note (optional)"} value={reason} onChange={(e) => setReason(e.target.value)} />
        </ConfirmDialog>
      )}
      {publishedNotice && (
        <Modal title="Change a published paper" onClose={() => setPublishedNotice(false)}>
          <p>A published version is never changed in place: students and exams may be using it.</p>
          <p>To change it, use <strong>Correct</strong> or <strong>Edit marks</strong> on a question. That saves a new draft version, which you approve and publish; the older version is then replaced.</p>
          <div className="row" style={{ justifyContent: "flex-end" }}><Button onClick={() => setPublishedNotice(false)}>OK</Button></div>
        </Modal>
      )}
      {editing && <CorrectQuestion versionId={versionId} position={editing.position} q={editing.q} marksMode={!!editing.marks}
        others={unmarked.filter((x) => x.position !== editing.position).map((x) => ({ position: x.position, msq: x.q.question_type === "MCQ_MULTI" }))} onClose={() => setEditing(null)}
        onSaved={(newVersionId) => { setEditing(null); navigate(`/papers/${newVersionId}`); }} />}
      <span className="sr-only">{API_URL}</span>
    </>
  );
}


const COMPARED: [keyof Q, string][] = [["stem", "Question"], ["option_a", "Option A"], ["option_b", "Option B"], ["option_c", "Option C"],
  ["option_d", "Option D"], ["correct_option", "Correct answer"], ["marks_positive", "Marks"], ["marks_negative", "Negative marks"],
  ["explanation", "Explanation"], ["topic", "Topic"]];
const TYPESET = new Set<keyof Q>(["stem", "option_a", "option_b", "option_c", "option_d", "explanation"]);

/** What the correction that created this version changed: every field that differs from the version before it, both typeset. The
    earlier version is unchanged (versions are immutable), so the extracted original is always one click away. */
function VersionChanges({ current, versions, questions }: { current: PV; versions: PV[] | null; questions: Q[] }) {
  const prev = versions?.find((x) => x.version_no === current.version_no - 1);
  const before = useApi<Detail>(prev ? `/api/v1/paper-versions/${prev.paper_version_id}` : null);
  if (!prev || !before.data) return null;
  const old = before.data.questions;
  const rows = questions.flatMap((q, i) => (old[i] ? COMPARED.filter(([k]) => String(q[k] ?? "") !== String(old[i][k] ?? ""))
    .map(([k, label]) => ({ key: `${i}-${String(k)}`, position: i + 1, label, typeset: TYPESET.has(k), before: String(old[i][k] ?? ""), after: String(q[k] ?? "") })) : []));
  return (
    <Card>
      <h2>Changes from <Link to={`/papers/${prev.paper_version_id}`}>v{prev.version_no}</Link></h2>
      <p className="muted small">{rows.length ? "Each corrected field: the earlier version (unchanged) and this version." : "No question text, answer or marks differ from the earlier version."}</p>
      {rows.length > 0 && (
        <DataTable rows={rows} rowKey={(r) => r.key} columns={[
          { header: "Question", render: (r) => r.position }, { header: "Field", render: (r) => r.label },
          { header: `v${prev.version_no}`, render: (r) => (r.typeset ? <MathText text={r.before} /> : r.before) },
          { header: `v${current.version_no}`, render: (r) => (r.typeset ? <MathText text={r.after} /> : r.after) },
        ]} />
      )}
    </Card>
  );
}

function CorrectQuestion({ versionId, position, q, marksMode = false, others = [], onClose, onSaved }:
  { versionId: string; position: number; q: Q; marksMode?: boolean; others?: { position: number; msq: boolean }[]; onClose: () => void; onSaved: (newVersionId: string) => void }) {
  const act = useAction();
  const typed = !!q.question_type && q.question_type !== "MCQ_SINGLE";      // MSQ / NAT: only the marks can be set on the paper
  const msq = q.question_type === "MCQ_MULTI";                               // an MSQ never loses marks
  const missing = q.marks_positive === null;
  const [applyAll, setApplyAll] = useState(false);
  const [f, setF] = useState({ stem: q.stem, option_a: q.option_a, option_b: q.option_b, option_c: q.option_c, option_d: q.option_d, correct_option: q.correct_option ?? "A",
    marks_positive: q.marks_positive ?? "", marks_negative: q.marks_negative ?? "", explanation: q.explanation ?? "", topic: q.topic ?? "" });
  const [reason, setReason] = useState(marksMode ? (missing ? `Marks assigned to question ${position}` : `Marks changed on question ${position}`) : "");
  const [problems, setProblems] = useState<UploadError[]>([]);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }));
  // the live preview of a changed text field: the server's recognition of exactly what would be saved
  const live = (k: "stem" | "option_a" | "option_b" | "option_c" | "option_d" | "explanation", field: FieldName) =>
    f[k] !== (k === "explanation" ? (q.explanation ?? "") : q[k]) && f[k].trim()
      ? <RecognitionPreview target={{ versionId }} text={f[k]} field={field}
          onPick={(t) => setF((x) => ({ ...x, [k]: t }))} />
      : null;
  const submit = () => act.run(async () => {
    setProblems([]);
    // Only fields that actually changed are sent; the server re-validates the whole paper.
    const edit: Record<string, unknown> = { position };
    (Object.keys(f) as (keyof typeof f)[]).filter((k) => !typed || k === "marks_positive" || k === "marks_negative").forEach((k) => {
      // fields that may be empty (no explanation, topic or marks of its own) compare as ""
      const before = k === "explanation" || k === "topic" || k === "marks_positive" || k === "marks_negative" ? (q[k] ?? "") : String(q[k as keyof Q]);
      if (f[k] !== before) edit[k] = f[k];
    });
    try {
      const edits = [edit, ...(marksMode && missing && applyAll && f.marks_positive.trim()
        ? others.map((o) => ({ position: o.position, marks_positive: f.marks_positive, ...(!o.msq && f.marks_negative.trim() ? { marks_negative: f.marks_negative } : {}) })) : [])];
      const r = await api<{ paper_version_id: string }>(`/api/v1/paper-versions/${versionId}/revisions`, { method: "POST", body: { edits, reason } });
      onSaved(r.paper_version_id);
    } catch (e) {
      if (e instanceof ApiError && e.code === "REVISION_INVALID") { setProblems((e.extra.errors as UploadError[]) ?? []); throw new Error("The corrected paper is not valid. Nothing was saved.", { cause: e }); }
      throw e;
    }
  });
  return (
    <Modal title={marksMode ? `${missing ? "Assign marks to" : "Edit marks of"} question ${position}` : `Correct question ${position}`} onClose={onClose}>
      <p className="small muted">Saving creates the next version of this paper (a draft you then approve and publish); this version stays exactly as it is.</p>
      {!typed && <p className="small muted">Type mathematics as you would on paper (½(ln x)²+C, ∫ (ln x)/x dx, x^(n+1), [[1,0],[0,2]]) or as LaTeX. Every field you change shows a live preview of exactly what will be saved; a formula that cannot be read with certainty is explained there, with the possible readings to choose from.</p>}
      {act.error && <Alert kind="error">{act.error}</Alert>}
      {problems.length > 0 && <DataTable rows={problems} rowKey={(e) => `${e.row}-${e.field}-${e.message}`} columns={[{ header: "Question", render: (e) => e.row ?? "—" }, { header: "Field", render: (e) => e.field ?? "—" }, { header: "Problem", render: (e) => e.message }]} />}
      {typed ? <div className="stack"><strong><MathText text={q.stem} /></strong><TypedAnswerView v={q as unknown as QuestionVersion} />
        <p className="small muted">This is an {msq ? "MSQ" : "NAT"} question: its text and answer are corrected in the Question Bank. Here you set its marks.</p></div> : <>
      <TextAreaField label="Question" value={f.stem} onChange={set("stem")} />
      {live("stem", "question")}
      <div className="grid cols-2">
        {(["option_a", "option_b", "option_c", "option_d"] as const).map((k) => <div key={k}><Field label={`Option ${k.slice(-1).toUpperCase()}`} value={f[k]} onChange={set(k)} />{live(k, k)}</div>)}
      </div>
      <SelectField label="Correct answer" value={f.correct_option} onChange={set("correct_option")}>{["A", "B", "C", "D"].map((o) => <option key={o}>{o}</option>)}</SelectField></>}
      {/* in the marks flow the marks are what the user came for: outlined red until filled, and focused */}
      <div className="grid cols-2" style={marksMode && missing ? { outline: "2px solid var(--c-danger)", outlineOffset: 4, borderRadius: 6 } : undefined}>
        <Field label="Marks" value={f.marks_positive} onChange={set("marks_positive")} inputMode="decimal" autoFocus={marksMode} />
        {msq ? <p className="small muted">An MSQ question never loses marks.</p> : <Field label="Negative marks" value={f.marks_negative} onChange={set("marks_negative")} inputMode="decimal" />}
      </div>
      {marksMode && missing && others.length > 0 && <label className="row checkbox-field"><input type="checkbox" checked={applyAll} onChange={(e) => setApplyAll(e.target.checked)} />
        Apply the same marks to the other {others.length} unmarked question{others.length === 1 ? "" : "s"} (saves one version)</label>}
      {!typed && <>
      <Field label="Topic (optional)" value={f.topic} onChange={set("topic")} />
      <TextAreaField label="Explanation (optional)" value={f.explanation} onChange={set("explanation")} />
      {live("explanation", "explanation")}</>}
      <TextAreaField label="Why are you correcting this? (required)" value={reason} onChange={(e) => setReason(e.target.value)} />
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button busy={act.busy} disabled={reason.trim().length < 5 || (marksMode && missing && !f.marks_positive.trim())} onClick={() => void submit()}>Save as new version</Button>
      </div>
    </Modal>
  );
}

/* The review page of one paper read by the paper reader (address: /papers/reads/:jobId).
   Staff check every question beside the page it came from, correct it and confirm it. When all are confirmed they create the paper.

   Layout:   the question numbers under the progress bar, then [ editor of the chosen question ]  [ picture of the page ]
   The question numbers are green when confirmed, yellow when there is nothing doubtful but it is not confirmed yet, red when it has doubts.
   The server decides what is valid; this page only shows it and asks again. */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useScope } from "../auth/ScopeContext";
import { PaperReadAddDialog, type AddResult } from "../components/PaperReadAddDialog";
import { PaperReadEditor } from "../components/PaperReadEditor";
import { PagePreview, QuestionNav } from "../components/PaperReadParts";
import { Alert, Button, Card, EmptyState, Field, PageHeader, SelectField, Spinner } from "../components/ui";
import { useAction, useApi } from "../hooks/useApi";
import { api, type Page } from "../services/api";
import { readPath, type DraftQuestion, type ReadJob, formPart } from "../services/paperReads";
import "../styles/paperReview.css";

const BACK = "/papers?tab=imports";          // the "Import Processing" tab, where the list of read papers is
const MOST_QUESTIONS = 500;                  // the most questions a paper may have (the server enforces it too)

export function PaperReadReviewPage() {
  const { jobId = "" } = useParams();
  const base = readPath(jobId);
  const scope = useScope();

  // ----- data from the server -----
  const job = useApi<ReadJob>(base);
  const questions = useApi<Page<DraftQuestion>>(`${base}/questions?page_size=${MOST_QUESTIONS}`);
  const action = useAction();                                          // runs a request and keeps its error and "busy" state

  // ----- what staff are doing on this page -----
  const [adding, setAdding] = useState(false);                         // the "Add question" dialog is open
  const [current, setCurrent] = useState(1);                           // the number of the question being edited
  const [title, setTitle] = useState("");                              // the title of the paper to create
  const [paperBranch, setPaperBranch] = useState(scope.branchId);      // the branch the paper is created in
  const [paperNotesSeen, setPaperNotesSeen] = useState(false);         // staff ticked "I checked the notes about the whole paper"
  const [createdVersion, setCreatedVersion] = useState<string | null>(null);   // set once the paper exists

  const reload = () => { job.reload(); questions.reload(); };
  const readingSolution = (questions.data?.items ?? []).some((x) => x.data.solution_read === "waiting");
  useEffect(() => {                                        // fetch the text once the reader has it
    if (!readingSolution) return undefined;
    const timer = setInterval(questions.reload, 5000);
    return () => clearInterval(timer);
  }, [readingSolution, questions.reload]);
  /** Runs a request, then loads the page data again so the numbers and flags are up to date. */
  const run = (work: () => Promise<unknown>) => action.run(async () => { await work(); reload(); });

  const crumbs = [<Link key="qb" to="/papers">Question Bank & Papers</Link>, <Link key="ip" to={BACK}>Import Processing</Link>, job.data?.file_name ?? "Paper"];

  // ----- loading, error and "not open" states -----
  if (job.error) {
    return (
      <>
        <PageHeader crumbs={crumbs} title="Review a paper" />
        <EmptyState title="This paper is not available" hint="It does not exist, or you do not have access to it."
          action={<Link className="btn secondary" to={BACK}>Back to Import Processing</Link>} />
      </>
    );
  }
  const j = job.data;
  if (!j || !questions.data) return <Spinner label="Loading the paper" />;

  if (createdVersion) {
    return (
      <>
        <PageHeader crumbs={crumbs} title="Paper created" />
        <Card>
          <Alert kind="success">The paper was created. Its questions belong to the paper and are not in the Question Bank.</Alert>
          <div className="row" style={{ gap: "0.5rem" }}>
            <Link className="btn" to={`/papers/${createdVersion}`}>Open the paper</Link>
            <Link className="btn secondary" to={BACK}>Back to Import Processing</Link>
          </div>
        </Card>
      </>
    );
  }
  if (j.status !== "REVIEW") {
    return (
      <>
        <PageHeader crumbs={crumbs} title={j.file_name} />
        <Card>
          <Alert kind="info">This paper is not open for review (status: {j.status}).</Alert>
          <Link className="btn secondary" to={BACK}>Back to Import Processing</Link>
        </Card>
      </>
    );
  }

  // ----- numbers for the summary -----
  const items = questions.data.items;
  const chosen = items.find((x) => x.number === current) ?? items[0];       // the question shown (the first, if the chosen one was deleted)
  const nextNumber = items.find((x) => x.number > (chosen?.number ?? 0))?.number ?? chosen?.number ?? 1;   // the question after the shown one (the last one stays)
  const confirmedCount = items.filter((x) => x.confirmed).length;
  const toResolve = items.length - confirmedCount;
  const percent = items.length ? Math.round((confirmedCount / items.length) * 100) : 0;
  const paperNotes = j.paper_flags ?? [];

  // ----- actions -----
  const confirmAll = () => run(() => api(`${base}/confirm-all`, { method: "POST" }));          // the server skips questions with doubts or problems
  const addQuestion = () => run(() => api(`${base}/questions`, { method: "POST", body: { after: chosen?.number ?? items.length } }));
  const afterAdd = (r: AddResult) => { run(async () => undefined); if (r.first_number) setCurrent(r.first_number); };      // reload the list, show the first copy
  const createPaper = () => action.run(async () => {
    const made = await api<{ paper_version_id: string }>(`${base}/create-paper`, {
      method: "POST", body: { title, branch_id: paperBranch, acknowledge_paper_flags: paperNotesSeen },
    });
    setCreatedVersion(made.paper_version_id);
  });

  return (
    <>
      <PageHeader crumbs={crumbs} title={j.file_name}
        subtitle={`${items.length} questions · ${confirmedCount} confirmed · ${toResolve} to resolve`}
        actions={<Link className="btn secondary" to={BACK}>Back to Import Processing</Link>} />

      <Card>
        <div className="row between"><strong>Progress</strong><span className="muted small">{confirmedCount} of {items.length} confirmed ({percent}%)</span></div>
        <div className="pr-progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} aria-label="Questions confirmed">
          <div style={{ width: `${percent}%` }} />
        </div>
        {adding && <PaperReadAddDialog jobId={jobId} onClose={() => setAdding(false)} onAdded={afterAdd}
          existingStems={items.flatMap((x) => x.data.stem.filter((p) => p.type === "text").map((p) => p.value))}
          onBlank={() => { setAdding(false); addQuestion(); }} />}
        <QuestionNav items={items} current={chosen?.number ?? 1} onPick={setCurrent} onAdd={() => setAdding(true)} busy={action.busy} />

        {paperNotes.length > 0 && (
          <Alert kind="warn">
            Notes about the whole paper: {paperNotes.join("; ")}.
            <label style={{ display: "block" }}><input type="checkbox" checked={paperNotesSeen} onChange={(e) => setPaperNotesSeen(e.target.checked)} /> I have checked this</label>
          </Alert>
        )}
        {action.error && <Alert kind="error">{action.error}</Alert>}

        <div className="pr-create" style={{ marginTop: "var(--space-3)" }}>
          <Button variant="secondary" busy={action.busy} onClick={confirmAll}>Confirm all questions without doubts</Button>
          <Field label="Paper title" value={title} onChange={(e) => setTitle(e.target.value)} />
          <SelectField label="Branch" value={paperBranch} onChange={(e) => setPaperBranch(e.target.value)}>
            {scope.branches.map((b) => <option key={b.branch_id} value={b.branch_id}>{b.name}</option>)}
          </SelectField>
          <Button busy={action.busy} disabled={toResolve > 0 || title.trim().length < 3} onClick={createPaper}>
            {toResolve > 0 ? `Resolve ${toResolve} more to create the paper` : "Create paper"}
          </Button>
        </div>
      </Card>

      <div className="pr-grid" style={{ marginTop: "var(--space-4)" }}>
        {chosen ? (
          // The key makes the editor start again from the server's copy whenever the question changes or is saved
          <PaperReadEditor key={`${chosen.number}-${formPart(chosen.data)}-${chosen.confirmed}`} jobId={jobId} q={chosen} count={items.length} busy={action.busy} run={run} onConfirmed={() => setCurrent(nextNumber)} />
        ) : <Card>No questions were found in this paper. Use “Add question” to write one.</Card>}
        <PagePreview key={(chosen?.data.pages ?? []).join(",")} jobId={jobId} pages={chosen?.data.pages ?? []} />
      </div>
    </>
  );
}

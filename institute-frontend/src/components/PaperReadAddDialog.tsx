/* The "+ Add question" dialog of the paper review page: write a blank question, or copy finished questions into the paper from the
   institute's Question Bank, the platform bank, or another stored paper. The server does the copying (POST .../add-existing) and decides
   what may be copied: this dialog only lists, lets staff tick questions, and shows what the server skipped. */
import { useState } from "react";
import { useAction, useApi } from "../hooks/useApi";
import { api, type Page } from "../services/api";
import { readPath } from "../services/paperReads";
import { TYPE_LABEL, type BankQuestion, type QuestionVersion } from "../services/questions";
import { Alert, Badge, Button, Modal, Pagination, SearchField, SelectField, Spinner, Tabs } from "./ui";

export type AddResult = { added: number; first_number: number | null; skipped: { question_version_id: string; reason: string }[] };
type PaperRow = { paper_id: string; title: string; latest_version: { paper_version_id: string; version_no: number } | null };
const PAGE_SIZE = 10;
const TABS = [{ id: "bank", label: "Question Bank" }, { id: "platform", label: "Platform questions" }, { id: "papers", label: "Other papers" }];

/** A short plain-text line for a question: its text, or a note when it is only a picture. */
const preview = (v: QuestionVersion) => (v.stem.trim() ? (v.stem.length > 160 ? `${v.stem.slice(0, 160)}…` : v.stem) : "(a picture question)");

type Props = {
  jobId: string;
  existingStems: string[];                               // the texts already in this paper, to warn about a question that may be there twice
  onBlank: () => void;                                   // staff chose to write a new question
  onAdded: (result: AddResult) => void;                  // the server copied some questions (the page reloads its list)
  onClose: () => void;
};

export function PaperReadAddDialog({ jobId, existingStems, onBlank, onAdded, onClose }: Props) {
  const [tab, setTab] = useState("bank");
  const [text, setText] = useState("");
  const [page, setPage] = useState(1);
  const [type, setType] = useState("");
  const [paperVersion, setPaperVersion] = useState("");        // the stored paper whose questions are listed (Other papers tab)
  const [chosen, setChosen] = useState<Record<string, string>>({});     // ticked questions: version id -> preview (kept while staff change tab or page)
  const [skipped, setSkipped] = useState<AddResult["skipped"]>([]);
  const add = useAction();

  const bankPath = tab === "papers" ? null
    : `/api/v1/questions?scope=${tab === "platform" ? "GLOBAL" : "PROVIDER"}&page=${page}&page_size=${PAGE_SIZE}&q=${encodeURIComponent(text)}${type ? `&question_type=${type}` : ""}`;
  const bank = useApi<Page<BankQuestion>>(bankPath);
  const papers = useApi<Page<PaperRow>>(tab === "papers" ? "/api/v1/papers?page_size=100" : null);
  const paper = useApi<{ questions: QuestionVersion[] }>(tab === "papers" && paperVersion ? `/api/v1/paper-versions/${paperVersion}` : null);

  const versions: QuestionVersion[] = tab === "papers" ? (paper.data?.questions ?? []) : (bank.data?.items.map((q) => q.latest) ?? []);
  const loading = tab === "papers" ? Boolean(paperVersion) && paper.loading : bank.loading;
  const error = bank.error || papers.error || paper.error;
  const tick = (v: QuestionVersion, on: boolean) => setChosen((now) => {
    const next = { ...now };
    if (on) next[v.question_version_id] = preview(v); else delete next[v.question_version_id];
    return next;
  });
  const ids = Object.keys(chosen);
  const submit = () => add.run(async () => {
    const result = await api<AddResult>(`${readPath(jobId)}/add-existing`, { method: "POST", body: { question_version_ids: ids } });
    onAdded(result);
    const left = new Set(result.skipped.map((s) => s.question_version_id));
    setChosen((now) => Object.fromEntries(Object.entries(now).filter(([id]) => left.has(id))));     // the added ones are done; the skipped stay ticked
    setSkipped(result.skipped);
    if (result.skipped.length === 0) onClose();
  });

  return (
    <Modal title="Add question" onClose={onClose}>
      <p><Button variant="secondary" onClick={onBlank}>Write a new question</Button></p>
      <p className="muted small">Or copy finished questions into this paper. The copies are independent of the originals and are added at the end, already confirmed.</p>
      <Tabs tabs={TABS} active={tab} onChange={(id) => { setTab(id); setPage(1); }} />
      {tab !== "papers" ? (
        <div className="row">
          <SearchField label="Search the question text" value={text} onChange={(v) => { setText(v); setPage(1); }} />
          <SelectField label="Type" value={type} onChange={(e) => { setType(e.target.value); setPage(1); }}>
            <option value="">All types</option>
            <option value="MCQ_SINGLE">MCQ</option><option value="MCQ_MULTI">MSQ</option><option value="NUMERICAL">NAT</option>
          </SelectField>
        </div>
      ) : (
        <SelectField label="Paper" value={paperVersion} onChange={(e) => setPaperVersion(e.target.value)}>
          <option value="">Choose a paper</option>
          {papers.data?.items.filter((p) => p.latest_version).map((p) => (
            <option key={p.paper_id} value={p.latest_version!.paper_version_id}>{p.title} (version {p.latest_version!.version_no})</option>))}
        </SelectField>
      )}
      {error && <Alert kind="error">{error}</Alert>}
      {loading && <Spinner />}
      <ul className="pr-add-list">
        {versions.map((v) => {
          const stem = v.stem.trim();
          return (
            <li key={v.question_version_id}>
              <label>
                <input type="checkbox" aria-label={`Select: ${preview(v)}`} checked={v.question_version_id in chosen} onChange={(e) => tick(v, e.target.checked)} />{" "}
                <Badge>{TYPE_LABEL[v.question_type ?? "MCQ_SINGLE"]}</Badge> {preview(v)}
                {stem && existingStems.some((s) => s.trim() === stem) && <> <Badge tone="warn">may already be in this paper</Badge></>}
              </label>
            </li>
          );
        })}
      </ul>
      {!loading && versions.length === 0 && (tab !== "papers" || paperVersion) && <p className="muted">No questions found.</p>}
      {tab !== "papers" && <Pagination page={page} pageSize={PAGE_SIZE} total={bank.data?.total ?? 0} onChange={setPage} />}
      {skipped.length > 0 && (
        <Alert kind="warn">Some questions were not added: {skipped.map((s) => `${chosen[s.question_version_id] ?? "a question"} — ${s.reason}`).join("; ")}</Alert>
      )}
      {add.error && <Alert kind="error">{add.error}</Alert>}
      <Button busy={add.busy} disabled={ids.length === 0} onClick={submit}>Add {ids.length} selected {ids.length === 1 ? "question" : "questions"}</Button>
    </Modal>
  );
}

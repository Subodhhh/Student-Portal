import { useMemo, useState } from "react";
import { MathText } from "./MathText";
import { Alert, Button, Card, ConfirmDialog, EmptyState, Field, Modal, Pagination, SelectField, Spinner, StatusBadge, Tabs, TextAreaField } from "./ui";
import { TypeBadge } from "./questionBank";
import { useAction, useApi } from "../hooks/useApi";
import {
  correctRow, imageSrc, importAnyway, resolveTaxonomyBatch, rowsPath, taxonomyIssuesPath, taxonomyNodesPath, type BatchItem, type ImageColumn, type ImportJob, type ImportRow,
  type RowData, type TaxonomyIssue, type TaxonomyNode,
} from "../services/bulkImports";
import type { Page } from "../services/api";

const OPTIONS = ["a", "b", "c", "d"] as const;
const MSQ_OPTIONS = ["a", "b", "c", "d", "e", "f", "g", "h"] as const;
/** A Question Type value as the server reads it (bulk_validation.row_type): MSQ / NAT and their usual spellings, otherwise MCQ. */
const typeOfWord = (word: string) => {
  const w = (word ?? "").trim().toUpperCase().replace(/[\s-]+/g, "_");
  return ["MSQ", "MCQ_MULTIPLE", "MCQ_MULTI", "MULTIPLE_CORRECT"].includes(w) ? "MCQ_MULTI"
    : ["NAT", "NUMERICAL", "NUMERIC", "INTEGER"].includes(w) ? "NUMERICAL" : "MCQ_SINGLE";
};
const TOLERANCE_LABEL: Record<string, string> = { EXACT: "exactly", PLUS_MINUS: "±", "PLUS-MINUS": "±", RANGE: "range" };
const FORMAT_LABEL = { TEXT: "Text", IMAGE: "Picture", TEXT_WITH_IMAGE: "Text and picture" };
const LEVEL_LABEL = { CHAPTER: "Chapter", TOPIC: "Topic", SUBTOPIC: "Subtopic" };

/** One picture of the preview, from the authenticated API (the session cookie authorises it; the bucket stays private). */
function Picture({ image, alt }: { image?: { sha256: string; url: string }; alt: string }) {
  if (!image) return null;
  return <img className="import-thumb" src={imageSrc(image.url)} alt={alt} loading="lazy" />;
}

/** The questions of an import, page by page, filtered by status. Never more than one page is in the browser. */
export function ImportPreview({ job, onRowChanged }: { job: ImportJob; onRowChanged: () => void }) {
  const [status, setStatus] = useState("");
  const [pageNo, setPageNo] = useState(1);
  const [editing, setEditing] = useState<ImportRow | null>(null);
  // the job's status and counts are part of the key: a revalidation or import refreshes the page shown
  const rows = useApi<Page<ImportRow>>(`${rowsPath(job.job_id, status, pageNo)}&v=${job.status}-${job.valid_rows}-${job.invalid_rows}-${job.imported_rows}`);
  const editable = job.status === "PREVIEW";
  const tabs = editable
    ? [{ id: "", label: `All (${job.total_rows})` }, { id: "INVALID", label: `Need correcting (${job.invalid_rows})` },
      { id: "DUPLICATE", label: `Duplicates (${job.duplicate_rows})` }, { id: "VALID", label: `Ready (${job.valid_rows})` }]
    : [{ id: "", label: "All" }, { id: "IMPORTED", label: `Imported (${job.imported_rows})` }, { id: "INVALID", label: "Not imported: invalid" },
      { id: "DUPLICATE", label: "Duplicates" }, { id: "FAILED", label: `Failed (${job.failed_rows})` }];
  return (
    <Card>
      <h2>Preview</h2>
      <Tabs tabs={tabs} active={status} onChange={(id) => { setStatus(id); setPageNo(1); }} />
      {rows.error && <Alert kind="error">{rows.error}</Alert>}
      {rows.loading && !rows.data ? <Spinner label="Loading questions" /> : (rows.data?.items.length ?? 0) === 0 ? (
        <EmptyState title="No questions here" hint={status ? "No question has this status." : "The file had no questions."} />
      ) : (
        <ol className="import-rows">
          {rows.data!.items.map((row) => <RowCard key={row.row_no} row={row} onEdit={editable && row.status !== "IMPORTED" ? () => setEditing(row) : undefined}
            jobId={editable ? job.job_id : undefined} onChanged={() => { rows.reload(); onRowChanged(); }} />)}
        </ol>
      )}
      {rows.data && <Pagination page={pageNo} pageSize={rows.data.page_size} total={rows.data.total} onChange={setPageNo} />}
      {editing && <RowEditor jobId={job.job_id} row={editing} onClose={() => setEditing(null)}
        onSaved={() => { setEditing(null); rows.reload(); onRowChanged(); }} />}
    </Card>
  );
}

function RowCard({ row, onEdit, jobId, onChanged }: { row: ImportRow; onEdit?: () => void; jobId?: string; onChanged: () => void }) {
  const d = row.data;
  const type = row.question_type ?? "MCQ_SINGLE";
  const label = row.label ?? String(row.row_no);
  // the letter(s) as the server reads them ("A", "(A)", "Option A"; MSQ "A, C"); display only - the server decides validity
  const correct = type === "MCQ_MULTI" ? (d.correct_option ?? "").toUpperCase().split(/[\s,;]+/).filter(Boolean)
    : [/^\(?\s*(?:option\s*)?([a-d])\s*\)?$/i.exec((d.correct_option ?? "").trim())?.[1].toUpperCase() ?? ""].filter(Boolean);
  const options = type === "MCQ_MULTI" ? MSQ_OPTIONS.filter((x, i) => i < 2 || d[`option_${x}_text` as keyof RowData] || row.images[`option_${x}_image` as ImageColumn]) : OPTIONS;
  const problem = row.status === "INVALID" || row.status === "FAILED";
  const taxonomy = row.errors.some((e) => e.code === "TAXONOMY_UNMATCHED");
  const conflict = row.status === "INVALID" && row.errors.length > 0 && row.errors.every((e) => e.code === "KEY_CONFLICT");
  const [asking, setAsking] = useState(false);
  const anyway = useAction();
  return (
    <li className={`import-row${problem ? " problem" : ""}${row.status === "DUPLICATE" ? " duplicate" : ""}`} aria-label={`Row ${label}`}>
      <div className="row between">
        <span className="small"><strong>Row {label}</strong> <TypeBadge type={type} /> <StatusBadge status={row.status} />
          {taxonomy && <span className="badge warn">Chapter/topic to resolve</span>}
          {row.import_anyway && <span className="badge info">Import anyway: a separate question</span>}</span>
        <span className="row nowrap">
          {conflict && jobId && <Button variant="secondary" small onClick={() => setAsking(true)}>Import anyway</Button>}
          {onEdit && <Button variant="secondary" small onClick={onEdit}>Correct</Button>}
        </span>
      </div>
      {d.question_text ? <MathText text={d.question_text} as="p" /> : !row.images.question_image && <p className="muted">(no question text)</p>}
      <Picture image={row.images.question_image} alt={`Row ${label}: question picture`} />
      {type === "NUMERICAL" ? (
        <p className="small">Answer: <strong>{d.correct_option || "(empty)"}</strong>{d.unit ? ` ${d.unit}` : ""}
          {" · "}{TOLERANCE_LABEL[(d.tolerance_type ?? "").toUpperCase()] ?? d.tolerance_type ?? "no tolerance type"}
          {d.tolerance ? ` ${d.tolerance}` : ""}{d.minimum || d.maximum ? ` ${d.minimum || "?"} to ${d.maximum || "?"}` : ""}
          {" · "}{d.answer_format || "no answer format"}{d.decimal_places ? `, ${d.decimal_places} decimal places` : ""}</p>
      ) : (
      <ol type="A" className="import-options">
        {options.map((x) => {
          const image = row.images[`option_${x}_image` as ImageColumn];
          const text = d[`option_${x}_text` as keyof RowData];
          return (
            <li key={x} className={correct.includes(x.toUpperCase()) ? "correct" : undefined}>
              {text ? <MathText text={text} /> : !image && <span className="muted">(empty)</span>}
              <Picture image={image} alt={`Row ${label}: option ${x.toUpperCase()} picture`} />
              {correct.includes(x.toUpperCase()) && <span className="small"> ✓ correct</span>}
            </li>
          );
        })}
      </ol>
      )}
      <p className="small muted">
        {[d.chapter || "no chapter", d.topic, d.subtopic].filter(Boolean).join(" › ")} · {d.difficulty || "no difficulty"}
        {" · "}{d.question_type || "no type"}
        {" · "}{FORMAT_LABEL[row.content_format]}{type !== "NUMERICAL" && !correct.length && " · no correct option"}
      </p>
      {row.errors.length > 0 && (
        <ul className={`small ${problem ? "error-list" : "muted"}`}>
          {row.errors.map((e, i) => <li key={i}>{e.field ? <strong>{e.field.replace(/_/g, " ")}: </strong> : null}{e.message}</li>)}
        </ul>
      )}
      {asking && jobId && (
        <ConfirmDialog title={`Import row ${label} anyway?`} confirmLabel="Import as a separate question" busy={anyway.busy}
          message="This row is added as a NEW question beside the existing one, which keeps its answer key unchanged. Your decision is recorded."
          onCancel={() => setAsking(false)} onConfirm={() => void anyway.run(async () => { await importAnyway(jobId, row.row_no); setAsking(false); onChanged(); })}>
          {anyway.error && <Alert kind="error">{anyway.error}</Alert>}
        </ConfirmDialog>
      )}
    </li>
  );
}

/** Correct a row's text. Only the fields the server accepts are offered; pictures are changed by uploading the file again. */
function RowEditor({ jobId, row, onClose, onSaved }: { jobId: string; row: ImportRow; onClose: () => void; onSaved: () => void }) {
  const [values, setValues] = useState<RowData>(row.data);
  const save = useAction();
  const set = (k: keyof RowData) => (e: { target: { value: string } }) => setValues((v) => ({ ...v, [k]: e.target.value }));
  const changed = (Object.keys(values) as (keyof RowData)[]).filter((k) => values[k] !== row.data[k]);
  const submit = () => save.run(async () => {
    await correctRow(jobId, row.row_no, Object.fromEntries(changed.map((k) => [k, values[k]])));
    onSaved();
  });
  const type = typeOfWord(values.question_type);          // the fields follow the type being typed (as the server reads it)
  const text = (k: keyof RowData, label: string, hint?: string) => <Field key={k} label={label} value={values[k] ?? ""} onChange={set(k)} hint={hint} />;
  return (
    <Modal title={`Correct row ${row.label ?? row.row_no}`} onClose={onClose}>
      {row.errors.length > 0 && <Alert kind="warn"><ul className="plain">{row.errors.map((e, i) => <li key={i}>{e.message}</li>)}</ul></Alert>}
      <div className="grid cols-3">
        <Field label="Chapter" value={values.chapter} onChange={set("chapter")} />
        <Field label="Topic" value={values.topic} onChange={set("topic")} />
        <Field label="Subtopic" value={values.subtopic} onChange={set("subtopic")} />
        <SelectField label="Difficulty" value={values.difficulty} onChange={set("difficulty")}>
          {!["Easy", "Medium", "Hard", "EASY", "MEDIUM", "HARD"].includes(values.difficulty) && <option value={values.difficulty}>{values.difficulty || "Choose…"}</option>}
          <option value="Easy">Easy</option><option value="Medium">Medium</option><option value="Hard">Hard</option>
        </SelectField>
        <Field label="Question type" value={values.question_type} onChange={set("question_type")} hint="MCQ, MSQ or NAT" />
        <Field label="Correct answer" value={values.correct_option} onChange={set("correct_option")}
          hint={type === "MCQ_MULTI" ? "Every correct letter, e.g. A, C" : type === "NUMERICAL" ? "A number, digits only, e.g. 9.8" : "A, B, C or D"} />
        {type === "NUMERICAL" && <>
          {text("tolerance_type", "Tolerance type", "Exact, Plus-minus or Range")}
          {text("tolerance", "Tolerance", "For Plus-minus")}
          {text("minimum", "Minimum", "For Range")}
          {text("maximum", "Maximum", "For Range")}
          {text("answer_format", "Answer format", "Integer or Decimal")}
          {text("decimal_places", "Decimal places", "0 to 6")}
          {text("unit", "Unit", "Optional, display only")}</>}
      </div>
      <TextAreaField label="Question text" value={values.question_text} onChange={set("question_text")} />
      {type !== "NUMERICAL" && (
        <div className="grid cols-2">
          {(type === "MCQ_MULTI" ? MSQ_OPTIONS : OPTIONS).map((x) => (
            <Field key={x} label={`Option ${x.toUpperCase()} text`} value={values[`option_${x}_text` as keyof RowData] ?? ""} onChange={set(`option_${x}_text` as keyof RowData)}
              hint={row.images[`option_${x}_image` as ImageColumn] ? "This option is a picture; leave the text empty." : undefined} />
          ))}
        </div>
      )}
      {save.error && <Alert kind="error">{save.error}</Alert>}
      <div className="modal-actions">
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button onClick={() => void submit()} busy={save.busy} disabled={changed.length === 0}>Save and check again</Button>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ chapter / topic / subtopic names that match nothing

/** A name the server could not apply, kept (by the page) over the check that follows so that it can be shown on its row again. */
export type Failure = { key: string; code?: string; message: string };
type Choice = { mode: "MAP" | "CREATE"; nodeId: string; remember: boolean };

/** Unmatched chapters, topics and subtopics, each topic under its chapter, resolved TOGETHER: choose a record (or "create new") for as
 * many names as you like, then apply them all with one click and the file is checked once. The likeliest record is already chosen but
 * nothing is applied until you click. A topic can only be chosen among the records of the chapter chosen above it; under a chapter
 * that is being created, its topics are created too. Names the server refuses stay on screen with the reason; the rest are applied.
 * Whoever manages the import chooses the record for this import; "Remember this spelling" makes it an alias (administrators of the
 * list) or asks them to (everyone else). A platform import uses the platform list. */
export function TaxonomyIssues({ job, failures, onResolved }: { job: ImportJob; failures: Failure[]; onResolved: (failures: Failure[]) => void }) {
  const issues = useApi<TaxonomyIssue[]>(job.invalid_rows > 0 ? `${taxonomyIssuesPath(job.job_id)}?v=${job.invalid_rows}` : null);
  const nodes = useApi<TaxonomyNode[]>((issues.data?.length ?? 0) > 0 ? taxonomyNodesPath(job.provider_id, job.subject_id) : null);
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const apply = useAction();
  const all = issues.data ?? [];
  const manager = all.some((i) => i.may_manage);
  // The records to choose from: the list the page loaded plus every record the server suggested (it found them at exactly the place
  // the name is used), so a suggestion is never lost when the list lacks it.
  const pool = useMemo(() => {
    const out = new Map((nodes.data ?? []).map((n) => [n.node_id, n]));
    for (const i of all) for (const s of i.suggestions) {
      if (!out.has(s.node_id)) out.set(s.node_id, { node_id: s.node_id, parent_id: s.parent_id ?? null, level: i.level, name: s.name, status: "ACTIVE" });
    }
    return [...out.values()];
  }, [all, nodes.data]);
  const nodeOf = (id: string | null | undefined) => pool.find((n) => n.node_id === id);
  const byKey = useMemo(() => new Map(all.map((i) => [i.key, i])), [all]);

  /** What each issue will do when applied: null when nothing is chosen yet (or its chapter is not). Parents come first. */
  const plan = useMemo(() => {
    const out = new Map<string, { item: BatchItem; node?: string } | null>();
    const level = { CHAPTER: 0, TOPIC: 1, SUBTOPIC: 2 };
    const retried = new Set(failures.filter((f) => f.code === "SIMILAR_NAME").map((f) => f.key));
    for (const issue of [...all].sort((a, b) => level[a.level] - level[b.level])) {
      const parent = issue.parent_key ? out.get(issue.parent_key) ?? null : undefined;
      const c = choices[issue.key] ?? { mode: "MAP" as const, nodeId: issue.preselect ?? "", remember: false };
      const base = { level: issue.level, value: issue.value, parent_id: issue.parent_id, parent_key: issue.parent_key };
      const create: BatchItem = { ...base, action: "CREATE", allow_similar: retried.has(issue.key) };
      if (parent === null) { out.set(issue.key, null); continue; }                         // its chapter is not chosen: wait
      if (parent && parent.item.action === "CREATE") { out.set(issue.key, issue.may_manage ? { item: create } : null); continue; }
      const parentNode = parent?.node;                                                      // the record chosen above (a MAP)
      const fits = (id: string) => { const n = nodeOf(id); return !!n && n.level === issue.level && n.status === "ACTIVE"
        && (parentNode ? n.parent_id === parentNode : (n.parent_id ?? null) === (issue.parent_id ?? null)); };
      if (c.mode === "CREATE") out.set(issue.key, issue.may_manage ? { item: create } : null);
      else if (c.nodeId && fits(c.nodeId)) out.set(issue.key, { item: { ...base, action: "MAP", node_id: c.nodeId, remember: c.remember }, node: c.nodeId });
      else out.set(issue.key, null);
    }
    return out;
  }, [all, choices, failures, pool]);                                                        // eslint-disable-line react-hooks/exhaustive-deps

  if (!issues.data?.length) return issues.error ? <Alert kind="error">{issues.error}</Alert> : null;
  const items = [...plan.values()].filter((x): x is { item: BatchItem; node?: string } => !!x).map((x) => x.item);
  const set = (key: string, change: Partial<Choice>) => setChoices((cur) => {
    const issue = byKey.get(key)!;
    const was: Choice = cur[key] ?? { mode: "MAP", nodeId: issue.preselect ?? "", remember: false };
    return { ...cur, [key]: { ...was, ...change } };
  });
  const createRest = () => setChoices((cur) => Object.fromEntries(all.map((i) => [i.key, plan.get(i.key)?.item.action === "MAP"
    ? cur[i.key] ?? { mode: "MAP", nodeId: i.preselect ?? "", remember: false } : { mode: "CREATE", nodeId: "", remember: false }])));
  const submit = () => apply.run(async () => {
    const answer = await resolveTaxonomyBatch(job.job_id, items);
    onResolved(answer.results.filter((r) => !r.ok).map((r) => ({ key: r.key, code: r.code, message: r.message ?? "This could not be applied." })));
  });
  const roots = all.filter((i) => !i.parent_key);
  const childrenOf = (key: string) => (key ? all.filter((i) => i.parent_key === key) : []);       // an answer without keys has no tree
  const row = (issue: TaxonomyIssue, depth: number): React.ReactNode => (
    <li key={issue.key} style={{ marginLeft: depth * 24 }}>
      <IssueRow issue={issue} nodes={pool} manager={!!issue.may_manage} choice={choices[issue.key]}
        planned={plan.get(issue.key) ?? null} parent={issue.parent_key ? byKey.get(issue.parent_key) : undefined}
        parentPlan={issue.parent_key ? plan.get(issue.parent_key) ?? null : undefined}
        parentName={nodeOf(issue.parent_id)?.name} failure={failures.find((f) => f.key === issue.key)} onChange={(c) => set(issue.key, c)} />
      {childrenOf(issue.key).length > 0 && <ul className="import-issues">{childrenOf(issue.key).map((c) => row(c, depth + 1))}</ul>}
    </li>
  );
  return (
    <Card>
      <h2>Chapters, topics and subtopics to resolve</h2>
      <p className="muted small">These names match nothing set up for this subject. Each topic is shown under its chapter. The likeliest record is
        already chosen, but nothing is changed until you apply.{manager ? "" : " Only an administrator can add new chapters or topics; you can also correct the rows instead."}</p>
      {nodes.error && <Alert kind="error">{nodes.error}</Alert>}
      <div className="row wrap">
        <strong>{items.length} of {all.length} chosen</strong>
        {manager && <Button variant="secondary" small onClick={createRest}>Create the rest as new</Button>}
        <Button disabled={items.length === 0} busy={apply.busy} onClick={() => void submit()}>
          {items.length === 0 ? "Resolve and check again" : `Resolve ${items.length} and check again`}</Button>
      </div>
      {apply.error && <Alert kind="error">{apply.error}</Alert>}
      <ul className="import-issues">{roots.map((i) => row(i, 0))}</ul>
    </Card>
  );
}

function IssueRow({ issue, nodes, manager, choice, planned, parent, parentPlan, parentName, failure, onChange }: {
  issue: TaxonomyIssue; nodes: TaxonomyNode[]; manager: boolean; choice?: Choice; planned: { item: BatchItem; node?: string } | null;
  parent?: TaxonomyIssue; parentPlan?: { item: BatchItem; node?: string } | null; parentName?: string; failure?: Failure;
  onChange: (change: Partial<Choice>) => void;
}) {
  const level = LEVEL_LABEL[issue.level];
  const c = choice ?? { mode: "MAP" as const, nodeId: issue.preselect ?? "", remember: false };
  const waiting = parent !== undefined && parentPlan === null;                              // its chapter is not chosen yet
  const withNew = parentPlan?.item.action === "CREATE";                                     // its chapter is being created
  const parentNode = parentPlan?.node;
  // records at exactly the place the value is used: the only ones the server accepts
  const candidates = nodes.filter((n) => n.level === issue.level && n.status === "ACTIVE"
    && (parent ? !!parentNode && n.parent_id === parentNode : (n.parent_id ?? null) === (issue.parent_id ?? null)));
  const band = new Map(issue.suggestions.map((s) => [s.node_id, s.band]));
  const ordered = [...issue.suggestions.map((s) => candidates.find((n) => n.node_id === s.node_id)).filter((n): n is TaxonomyNode => !!n),
    ...candidates.filter((n) => !band.has(n.node_id)).sort((a, b) => a.name.localeCompare(b.name))];
  const suggested = ordered.find((n) => n.node_id === issue.preselect);
  return (
    <>
      <p><strong>{level} “{issue.value}”</strong>{parentName && <span className="muted"> under “{parentName}”</span>}
        <span className="muted small"> · {issue.rows} row(s), e.g. row {issue.example_rows.join(", ")}</span></p>
      {suggested && c.mode === "MAP" && <p className="small">Did you mean “{suggested.name}”?</p>}
      {(issue.elsewhere ?? []).map((e) => (
        <p key={e.node_id} className="small muted">“{e.name}” is a {level.toLowerCase()} of “{e.parent_name}”{parentName ? `, not of “${parentName}”` : ""}.</p>
      ))}
      {waiting && <p className="small muted">Choose the {LEVEL_LABEL[parent!.level].toLowerCase()} “{parent!.value}” above first.</p>}
      {withNew && <p className="small muted">Will be created as a new {level.toLowerCase()} with “{parent!.value}”.</p>}
      {!waiting && !withNew && (
        <div className="row wrap">
          <SelectField label={`Existing ${level.toLowerCase()}`} value={c.mode === "CREATE" ? "" : c.nodeId} disabled={c.mode === "CREATE"}
            onChange={(e) => onChange({ mode: "MAP", nodeId: e.target.value })}>
            <option value="">Choose…</option>
            {ordered.map((n) => <option key={n.node_id} value={n.node_id}>{n.name}
              {band.get(n.node_id) === "HIGH" ? " (very likely)" : band.get(n.node_id) ? " (possible)" : ""}</option>)}
          </SelectField>
          {manager && <label className="row checkbox-field"><input type="checkbox" checked={c.mode === "CREATE"}
            onChange={(e) => onChange({ mode: e.target.checked ? "CREATE" : "MAP" })} /> Create “{issue.value}” as a new {level.toLowerCase()}</label>}
          {c.mode === "MAP" && <label className="row checkbox-field"><input type="checkbox" checked={c.remember}
            onChange={(e) => onChange({ remember: e.target.checked })} /> Remember this spelling</label>}
        </div>
      )}
      {c.mode === "MAP" && c.remember && !waiting && !withNew && <p className="small muted">{manager ? `“${issue.value}” will be recognised from now on.`
        : "An administrator will be asked to approve this spelling; your choice applies to this import now."}</p>}
      {!planned && !waiting && <p className="small muted">Nothing chosen yet: this stays unresolved.</p>}
      {failure && <Alert kind="warn">{failure.message}{failure.code === "SIMILAR_NAME" ? " Apply again to create it anyway." : ""}</Alert>}
    </>
  );
}

/* The editor of ONE question of a paper read by the paper reader.
   Staff can change the type, the text, the options, the answer and the solution, then save and confirm.
   The server decides what is valid: a question with a problem cannot be confirmed, so this form only shows the server's message. */
import { useState } from "react";
import { api } from "../services/api";
import { formPart, readPath, readSolution, type DraftData, type DraftOption, type DraftQuestion, type PictureVersion } from "../services/paperReads";
import { MathText } from "./MathText";
import { CropButton, Picture, PictureUpload } from "./PaperReadParts";
import { PaperReadSolution } from "./PaperReadSolution";
import { Alert, Badge, Button, Card, Field, TextAreaField } from "./ui";

const LETTERS = "ABCDEFGH";
const MAX_MSQ_OPTIONS = 8;           // the server accepts 2 to 8 options for an MSQ (and exactly 4 for an MCQ)
const MIN_MSQ_OPTIONS = 2;

/** `n` empty options labelled A, B, C ... */
const blankOptions = (n: number): DraftOption[] => Array.from({ length: n }, (_, i) => ({ label: LETTERS[i], text: "", image: null }));

type Props = {
  jobId: string;
  q: DraftQuestion;                                   // the question as the server has it
  count: number;                                      // how many questions the paper has (to disable "move down" on the last one)
  busy: boolean;                                      // true while any request is running
  run: (work: () => Promise<unknown>) => void;        // runs a request, then reloads the page data
  onConfirmed?: () => void;                           // called after the server confirmed this question (the page then shows the next one)
};

export function PaperReadEditor({ jobId, q, count, busy, run, onConfirmed }: Props) {
  const base = `${readPath(jobId)}/questions/${q.number}`;
  const [d, setD] = useState<DraftData>(q.data);      // the form: a copy of the question that staff are editing
  const [acknowledged, setAcknowledged] = useState(false);

  // True when the form differs from what the server has: there is something to save.
  const changed = formPart(d) !== formPart(q.data);
  const change = (patch: Partial<DraftData>) => setD((now) => ({ ...now, ...patch }));

  // ----- talking to the server -----
  const saveData = (data: DraftData) => api(base, { method: "PUT", body: { type: data.type, stem: data.stem, options: data.options, answer: data.answer, nat: data.nat ?? null, solution: data.solution, use_picture: data.use_picture ?? null, picture_version: data.picture_version ?? null, solution_image: data.solution_image ?? null, use_solution_picture: data.use_solution_picture ?? null } });
  const save = () => saveData(d);
  const confirm = async () => {
    if (changed) await save();                         // never confirm something the server has not seen
    await api(`${base}/confirm`, { method: "POST", body: { acknowledge_flags: acknowledged } });
    onConfirmed?.();                                   // only reached when the server accepted it: a refused question stays on screen
  };
  const move = (to: number) => run(() => api(`${base}/move`, { method: "POST", body: { to } }));

  // A picture uploaded by staff is saved with the question at once: the server shows a picture only after a question uses it.
  const applyUploaded = (next: DraftData) => { setD(next); run(() => saveData(next)); };

  // ----- changing the form -----
  const changeType = (type: DraftData["type"]) =>
    change({ type, answer: null, options: type === "NAT" ? [] : d.options.length ? d.options : blankOptions(4) });   // a NAT has no options
  // Removes one option; the ones after it move up and the labels run A, B, C ... again. An answer follows its option by label, and is dropped
  // when it pointed at the removed option or at a label that was printed twice (nothing says which one was meant).
  const removeOption = (index: number) => {
    const relabel = (list: DraftOption[]) => list.filter((_, k) => k !== index).map((o, k) => ({ ...o, label: LETTERS[k] }));
    const mapped = (label: string) => {
      const at = d.options.flatMap((o, k) => (o.label === label ? [k] : []));
      return at.length === 1 && at[0] !== index ? LETTERS[at[0] > index ? at[0] - 1 : at[0]] : null;
    };
    const answer = Array.isArray(d.answer) ? d.answer.map(mapped).filter((a): a is string => a !== null).sort()
      : typeof d.answer === "string" ? mapped(d.answer) : d.answer;
    const next = { ...d, options: relabel(d.options), answer, picture_version: version ? { ...version, options: relabel(version.options) } : d.picture_version };
    if (picture) applyUploaded(next); else setD(next);
  };
  const changeOption = (index: number, patch: Partial<DraftOption>) => change({ options: d.options.map((o, i) => (i === index ? { ...o, ...patch } : o)) });

  // The question is shown as the reader found it, in the printed order: each piece of text in its own box, each picture where it was.
  const changePart = (index: number, value: string) => change({ stem: d.stem.map((p, i) => (i === index ? { ...p, value } : p)) });
  // The Question Bank keeps the text first and ONE picture after it. Any other order is only kept by a picture of the whole question.
  const orderIsKept = d.stem.filter((p) => p.type === "image").length <= 1 && !d.stem.slice(0, -1).some((p) => p.type === "image");
  const version = d.picture_version ?? null;
  const picture = Boolean(d.use_picture && version);             // the question is shown as its pictures
  const showAsPicture = (on: boolean) => change({ use_picture: on, options: on && d.type !== "NAT" && d.options.length === 0 ? blankOptions(4) : d.options });
  // In picture mode the picture of the question and a picture (or the text) for each option come from the picture version.
  const changeVersion = (patch: Partial<PictureVersion>) => { if (version) applyUploaded({ ...d, picture_version: { ...version, ...patch } }); };
  const pagesOfQuestion = d.pages ?? [];
  const shownOptions = picture && version ? version.options : d.options;

  // The answer has a different shape for each type: MCQ "B", MSQ ["A","C"], NAT {value, tolerance}.
  const msqAnswer = Array.isArray(d.answer) ? d.answer : [];
  const natAnswer = (d.answer && typeof d.answer === "object" && !Array.isArray(d.answer) ? d.answer : {}) as { value?: string; tolerance?: { kind: string; amount?: string } };
  const lastOption = d.options[d.options.length - 1];

  const doubts = q.flags.length + (q.problem && !changed ? 1 : 0);
  const typeButton = (value: "MCQ" | "MSQ" | "NAT", label: string) => (
    <button type="button" role="radio" aria-checked={d.type === value} className={`pr-seg${d.type === value ? " on" : ""}`} title={label}
      onClick={() => changeType(value)}>{value}</button>
  );
  return (
    <Card>
      {/* ===== Header: which question, and the things done to the whole question ===== */}
      <div className="row between">
        <h3>Question {q.number} {q.confirmed ? <Badge tone="ok">Confirmed</Badge> : <Badge tone="danger">To resolve</Badge>}</h3>
        <span className="pr-tools">
          <Button small variant="secondary" aria-label="Move up" title="Move this question up" disabled={busy || q.number === 1} onClick={() => move(q.number - 1)}>↑</Button>
          <Button small variant="secondary" aria-label="Move down" title="Move this question down" disabled={busy || q.number === count} onClick={() => move(q.number + 1)}>↓</Button>
          <Button small variant="danger" disabled={busy} onClick={() => run(() => api(base, { method: "DELETE" }))}>Delete</Button>
        </span>
      </div>

      {/* What the reader is unsure about, and what the server refuses to confirm: all in one place */}
      {doubts > 0 && (
        <Alert kind="warn">
          <strong>{doubts === 1 ? "1 thing to check" : `${doubts} things to check`}</strong>
          <ul className="plain">
            {q.flags.map((flag) => <li key={flag}>{flag}</li>)}
            {q.problem && !changed && <li>{q.problem}</li>}
          </ul>
        </Alert>
      )}

      {/* ===== 1. QUESTION: type, text and pictures. Ends where the Options block begins. ===== */}
      <section className="pr-block pr-block-question" aria-label="Question">
        <header className="pr-block-head">
          <span className="pr-step">1</span><h4>Question</h4>
          <span className="pr-sp" />
          <div role="radiogroup" aria-label="Question type" className="pr-segs">
            {typeButton("MCQ", "One correct option")}{typeButton("MSQ", "One or more correct options")}{typeButton("NAT", "The answer is a number")}
          </div>
        </header>
        <div className="pr-block-body">
          {picture && version ? (
            <>
              <Alert kind="info">Shown as pictures{d.picture_reason ? `, because ${d.picture_reason}` : ""}. Choose the correct answer by letter below.</Alert>
              <Picture jobId={jobId} id={version.stem[0].value} label="Picture of the question" />
              <div className="pr-actions-row">
                <CropButton jobId={jobId} pages={pagesOfQuestion} label="Cut the picture of the question from the page" disabled={busy}
                  onCut={(id) => changeVersion({ stem: [{ type: "image", value: id }] })} />
                <Button small variant="secondary" onClick={() => showAsPicture(false)}>Use the text reading instead</Button>
              </div>
            </>
          ) : (
            <>
              {d.stem.map((part, i) => part.type === "text" ? (
                <div key={i}>
                  <TextAreaField label={d.stem.findIndex((p) => p.type === "text") === i ? "Question text (write equations between \\( and \\))" : "More question text"}
                    value={part.value} onChange={(e) => changePart(i, e.target.value)} rows={3} />
                  <div className="small muted"><MathText as="div" text={part.value} /></div>
                </div>
              ) : (
                <figure key={i}>
                  <Picture jobId={jobId} id={part.value} label="Question picture" />
                  <Button small variant="secondary" onClick={() => change({ stem: d.stem.filter((_, k) => k !== i) })}>Remove this picture</Button>
                </figure>
              ))}
              {!orderIsKept && <Alert kind="warn">In the finished question the text comes first and one picture after it. To keep the exact order printed in the paper, use the pictures of the question.</Alert>}
              <div className="pr-actions-row">
                <PictureUpload jobId={jobId} label="Add a picture to the question" disabled={busy} onUploaded={(id) => applyUploaded({ ...d, stem: [...d.stem, { type: "image", value: id }] })} />
                {version && <Button small variant="secondary" onClick={() => showAsPicture(true)}>Use the pictures of the question</Button>}
              </div>
            </>
          )}
        </div>
      </section>

      {/* ===== 2. OPTIONS (MCQ, MSQ) or ANSWER (NAT). Everything about the options stays inside this block. ===== */}
      {d.type !== "NAT" && shownOptions.length > 0 && (
        <section className="pr-block pr-block-options" aria-label="Options">
          <header className="pr-block-head">
            <span className="pr-step">2</span><h4>Options</h4><span className="small muted">tick the correct {d.type === "MSQ" ? "ones" : "one"}</span>
            <span className="pr-sp" />
            {d.type === "MSQ" && (
              <span className="pr-tools">
                <Button small variant="secondary" disabled={d.options.length >= MAX_MSQ_OPTIONS}
                  onClick={() => change({ options: [...d.options, ...blankOptions(d.options.length + 1).slice(-1)] })}>+ Option</Button>
                <Button small variant="secondary" disabled={d.options.length <= MIN_MSQ_OPTIONS}
                  onClick={() => change({ options: d.options.slice(0, -1), answer: msqAnswer.filter((a) => a !== lastOption.label) })}>− Option</Button>
              </span>
            )}
          </header>
          <div className="pr-block-body">
            {shownOptions.map((o, i) => (
              <div key={i} className="pr-option">
                {d.type === "MSQ" ? (
                  <input type="checkbox" aria-label={`Option ${o.label} is correct`} checked={msqAnswer.includes(o.label)}
                    onChange={(e) => change({ answer: e.target.checked ? [...msqAnswer, o.label].sort() : msqAnswer.filter((a) => a !== o.label) })} />
                ) : (
                  <input type="radio" name={`correct-${q.number}`} aria-label={`Option ${o.label} is correct`} checked={d.answer === o.label} onChange={() => change({ answer: o.label })} />
                )}
                <strong className="pr-letter">{o.label}</strong>
                {picture && version ? <div className="pr-grow">
                  {o.image ? <Picture jobId={jobId} id={o.image} label={`Option ${o.label} picture`} /> : <MathText text={o.text} />}{" "}
                  <CropButton jobId={jobId} pages={pagesOfQuestion} label={`Cut the picture of option ${o.label} from the page`} disabled={busy}
                    onCut={(id) => changeVersion({ options: version.options.map((x, k) => (k === i ? { ...x, text: "", image: id } : x)) })} />
                  {o.image && <Button small variant="secondary" onClick={() => changeVersion({ options: version.options.map((x, k) => (k === i ? { ...x, text: d.options[i]?.text ?? x.label, image: null } : x)) })}>Show as text</Button>}
                </div> : <div className="pr-grow">
                  <input type="text" aria-label={`Option ${o.label}`} value={o.text} onChange={(e) => changeOption(i, { text: e.target.value })} />
                  <small className="muted"><MathText text={o.text} /></small>
                  {o.image && (
                    <div>
                      <Picture jobId={jobId} id={o.image} label={`Option ${o.label} picture`} />{" "}
                      <Button small variant="secondary" onClick={() => changeOption(i, { image: null })}>Remove this picture</Button>
                    </div>
                  )}
                  <PictureUpload jobId={jobId} label={`${o.image ? "Replace" : "Add"} the picture of option ${o.label}`} disabled={busy}
                    onUploaded={(id) => applyUploaded({ ...d, options: d.options.map((x, k) => (k === i ? { ...x, image: id } : x)) })} />
                </div>}
                <Button small variant="secondary" disabled={busy || (d.type === "MSQ" && d.options.length <= MIN_MSQ_OPTIONS)}
                  aria-label={`Remove option ${o.label}`} title="Remove this option" onClick={() => removeOption(i)}>✕</Button>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* NAT: the correct number, and how far off a student may be */}
      {d.type === "NAT" && (
        <section className="pr-block pr-block-options" aria-label="Answer">
          <header className="pr-block-head"><span className="pr-step">2</span><h4>Answer</h4><span className="small muted">a number</span></header>
          <div className="pr-block-body row" style={{ gap: "1rem", flexWrap: "wrap" }}>
            <Field label="Correct answer" value={natAnswer.value ?? ""} onChange={(e) => change({ answer: { ...natAnswer, value: e.target.value } })} />
            <Field label="Allowed error (±, optional)" value={natAnswer.tolerance?.amount ?? ""}
              onChange={(e) => change({ answer: { ...natAnswer, tolerance: e.target.value ? { kind: "ABS", amount: e.target.value } : { kind: "EXACT" } } })} />
            <Field label="Unit (optional)" value={d.nat?.unit ?? ""} onChange={(e) => change({ nat: { ...(d.nat ?? {}), format: "DECIMAL", unit: e.target.value || null } })} />
          </div>
        </section>
      )}

      {/* ===== 3. SOLUTION ===== */}
      <PaperReadSolution jobId={jobId} number={q.number} d={d} read={q.data} busy={busy} change={change} saveNow={applyUploaded}
        askToRead={() => run(async () => { if (changed) await save(); await readSolution(jobId, q.number); })} />

      {/* ===== Save / confirm: one bar for the whole question ===== */}
      {q.flags.length > 0 && !q.confirmed && (
        <label><input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} /> I have checked the doubts above</label>
      )}
      <div className="pr-actions">
        <Button variant="secondary" busy={busy} disabled={!changed} onClick={() => run(save)}>Save</Button>
        <Button busy={busy} disabled={(q.confirmed && !changed) || (q.flags.length > 0 && !acknowledged)} onClick={() => run(confirm)}>
          {changed ? "Save and confirm" : "Confirm"}
        </Button>
      </div>
    </Card>
  );
}

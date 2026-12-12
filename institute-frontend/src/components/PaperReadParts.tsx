/* Small parts of the paper review page: the column of question numbers, the picture of the page, and a stored picture.
   They only show things; the page (pages/PaperReadReviewPage.tsx) decides what happens when something is clicked. */
import { useRef, useState, type MouseEvent } from "react";
import { useAction } from "../hooks/useApi";
import { API_URL, api } from "../services/api";
import { readPath, type DraftQuestion } from "../services/paperReads";
import { Alert, Button, Card, Modal } from "./ui";

/** The state of a question, shown by the colour of its number button (and a symbol, so it can be read without seeing colours):
 *  ok     = confirmed ("✓")
 *  bad    = not confirmed, and the reader has doubts or the server found a problem ("!")
 *  review = not confirmed, but nothing doubtful: look at it once and confirm it */
function stateOf(x: DraftQuestion): "ok" | "bad" | "review" {
  if (x.confirmed) return "ok";
  return x.flags.length > 0 || x.problem ? "bad" : "review";
}
const STATE_WORDS = { ok: "confirmed", bad: "has doubts to resolve", review: "review and confirm" };
const STATE_SYMBOL = { ok: " ✓", bad: " !", review: "" };

/** The row of question numbers, shown under the progress bar. */
export function QuestionNav({ items, current, onPick, onAdd, busy }: {
  items: DraftQuestion[]; current: number; onPick: (number: number) => void; onAdd: () => void; busy: boolean;
}) {
  return (
    <nav aria-label="Questions" className="pr-nav">
      <div className="pr-nav-list">
        {items.map((x) => {
          const state = stateOf(x);
          return (
            <button key={x.number} type="button" onClick={() => onPick(x.number)}
              className={`pr-num is-${state} ${x.number === current ? "is-current" : ""}`}
              aria-current={x.number === current ? "true" : undefined}
              aria-label={`Question ${x.number}, ${STATE_WORDS[state]}`}>
              {x.number}{STATE_SYMBOL[state]}
            </button>
          );
        })}
        <Button small variant="secondary" disabled={busy} onClick={onAdd}>+ Add question</Button>
      </div>
      <div className="pr-legend">
        <span><i className="pr-dot is-ok" /> Green: confirmed</span>
        <span><i className="pr-dot is-review" /> Yellow: no doubts, open it once and confirm</span>
        <span><i className="pr-dot is-bad" /> Red: the reader has doubts, resolve it</span>
      </div>
    </nav>
  );
}

/** The page (or pages) of the paper that the current question was read from, so staff can compare. */
export function PagePreview({ jobId, pages }: { jobId: string; pages: number[] }) {
  const [at, setAt] = useState(0);                                    // which of the question's pages is shown
  if (pages.length === 0) return <Card><p className="muted small">This question has no page.</p></Card>;
  const page = pages[Math.min(at, pages.length - 1)];
  return (
    <Card className="pr-preview">
      <div className="row between">
        <strong>Page {page} of the paper</strong>
        {pages.length > 1 && (                                         // a question that runs over two pages gets a button per page
          <span>{pages.map((p, i) => <Button key={p} small variant={i === at ? "primary" : "secondary"} onClick={() => setAt(i)}>{p}</Button>)}</span>
        )}
      </div>
      <img src={`${API_URL}${readPath(jobId)}/pages/${page}`} alt={`Page ${page} of the paper`} />
    </Card>
  );
}

/** A picture the reader cut out of the paper (a diagram, or the picture of an option). */
export function Picture({ jobId, id, label }: { jobId: string; id: string; label: string }) {
  return <img className="pr-picture" src={`${API_URL}${readPath(jobId)}/pictures/${id}`} alt={label} />;
}

/** A button that lets staff choose an image file (a diagram the reader missed or cut badly, a screenshot ...).
 *  The file goes to the server, which checks it and keeps it for this paper; `onUploaded` then receives the id of the stored picture.
 *  The server decides what is a valid image: this button only sends the file and shows the server's answer. */
export function PictureUpload({ jobId, label, onUploaded, disabled }: { jobId: string; label: string; onUploaded: (pictureId: string) => void; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null);                     // the real file chooser, hidden behind the button
  const upload = useAction();                                       // keeps the "busy" state and the error message of the request
  const send = (file: File) => upload.run(async () => {
    const form = new FormData();
    form.append("file", file);
    const stored = await api<{ picture_id: string }>(`${readPath(jobId)}/pictures`, { method: "POST", form });
    onUploaded(stored.picture_id);
  });
  return (
    <span>
      <input ref={input} type="file" hidden aria-label={label} accept="image/png,image/jpeg,image/gif,image/webp"
        onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) send(file); }} />
      <Button small variant="secondary" busy={upload.busy} disabled={disabled} onClick={() => input.current?.click()}>{label}</Button>
      {upload.error && <Alert kind="error">{upload.error}</Alert>}
    </span>
  );
}

type Rectangle = { left: number; top: number; right: number; bottom: number };      // fractions of the page: 0 = left/top edge, 1 = right/bottom edge

/** The crop tool: staff draw a rectangle on a page of the paper; the server cuts that part out as a new picture.
 *  `onCut` receives the id of the new picture. The rectangle is kept as fractions of the page, so it does not matter how big the page is shown. */
export function CropButton({ jobId, pages, label, onCut, disabled }: { jobId: string; pages: number[]; label: string; onCut: (pictureId: string) => void; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);                                      // which of the offered pages is shown
  const [start, setStart] = useState<{ x: number; y: number } | null>(null);     // where the mouse went down (fractions), while dragging
  const [box, setBox] = useState<Rectangle | null>(null);
  const cut = useAction();
  const page = pages[Math.min(at, pages.length - 1)];
  // The mouse place as fractions of the picture, kept inside the page.
  const place = (e: MouseEvent<HTMLElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const f = (v: number, size: number) => (size > 0 ? Math.min(1, Math.max(0, v / size)) : 0);
    return { x: f(e.clientX - r.left, r.width), y: f(e.clientY - r.top, r.height) };
  };
  const drag = (e: MouseEvent<HTMLElement>) => {
    if (!start) return;
    const now = place(e);
    setBox({ left: Math.min(start.x, now.x), top: Math.min(start.y, now.y), right: Math.max(start.x, now.x), bottom: Math.max(start.y, now.y) });
  };
  const send = () => box && cut.run(async () => {
    const made = await api<{ picture_id: string }>(`${readPath(jobId)}/crops`, { method: "POST", body: { page, ...box } });
    setOpen(false);
    setBox(null);
    onCut(made.picture_id);
  });
  return (
    <span>
      <Button small variant="secondary" disabled={disabled || pages.length === 0} onClick={() => setOpen(true)}>{label}</Button>
      {open && (
        <Modal title={label} onClose={() => setOpen(false)}>
          <p className="small muted">Press on the page where the picture starts, drag to where it ends, then choose "Use this cut".</p>
          {pages.length > 1 && <span>{pages.map((p, i) => <Button key={p} small variant={i === at ? "primary" : "secondary"} onClick={() => { setAt(i); setBox(null); }}>Page {p}</Button>)}</span>}
          <div className="pr-crop" onMouseDown={(e) => { e.preventDefault(); setStart(place(e)); setBox(null); }} onMouseMove={drag} onMouseUp={() => setStart(null)}>
            <img src={`${API_URL}${readPath(jobId)}/pages/${page}`} alt={`Page ${page} to cut from`} draggable={false} />
            {box && <div className="pr-crop-box" data-testid="crop-box" style={{ left: `${box.left * 100}%`, top: `${box.top * 100}%`, width: `${(box.right - box.left) * 100}%`, height: `${(box.bottom - box.top) * 100}%` }} />}
          </div>
          {cut.error && <Alert kind="error">{cut.error}</Alert>}
          <Button busy={cut.busy} disabled={!box} onClick={send}>Use this cut</Button>
        </Modal>
      )}
    </span>
  );
}

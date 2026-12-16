/* The solution of one question on the review page. It may be a picture (cut from the solutions file) or text; students see ONE of them,
   and staff choose which. "Read as text" asks the reader for the picture's words; they are only used when staff press "Use this text". */
import type { DraftData } from "../services/paperReads";
import { MathText } from "./MathText";
import { CropButton, Picture } from "./PaperReadParts";
import { Alert, Button, TextAreaField } from "./ui";

type Props = {
  jobId: string;
  number: number;
  d: DraftData;                                       // the form, as staff are editing it
  read: DraftData;                                    // the server's copy: the reader writes its result there
  busy: boolean;
  change: (patch: Partial<DraftData>) => void;
  saveNow: (next: DraftData) => void;                 // change the form and save it at once (a new picture)
  askToRead: () => void;
};

export function PaperReadSolution({ jobId, number, d, read, busy, change, saveNow, askToRead }: Props) {
  const image = d.solution_image ?? null;
  const asPicture = Boolean(image && d.use_solution_picture);
  const pages = d.solution_pages?.length ? d.solution_pages : d.pages ?? [];
  const cut = (id: string) => saveNow({ ...d, solution_image: id, use_solution_picture: true });
  return (
    <section className="pr-block pr-block-solution" aria-label="Solution">
      <header className="pr-block-head">
        <span className="pr-step">3</span><h4>Solution</h4><span className="small muted">shown to students after the test</span>
        <span className="pr-sp" />
        {image && (
          <div role="radiogroup" aria-label="Students see" className="small">
            Students see:{" "}
            <label><input type="radio" name={`solution-${number}`} checked={asPicture} onChange={() => change({ use_solution_picture: true })} /> the picture</label>{" "}
            <label><input type="radio" name={`solution-${number}`} checked={!asPicture} onChange={() => change({ use_solution_picture: false })} /> the text</label>
          </div>
        )}
      </header>
      <div className="pr-block-body">
      {asPicture && image ? (
        <>
          <Picture jobId={jobId} id={image} label="Solution picture" />
          <Button small variant="secondary" disabled={busy || read.solution_read === "waiting"} onClick={askToRead}>Read as text</Button>
        </>
      ) : (
        <>
          <TextAreaField label="Solution text" value={d.solution ?? ""} onChange={(e) => change({ solution: e.target.value || null })} rows={3} />
          <div className="small muted"><MathText as="div" text={d.solution ?? ""} /></div>
        </>
      )}
      <div className="pr-actions-row"><CropButton jobId={jobId} pages={pages} label="Cut the solution from the page" disabled={busy} onCut={cut} /></div>
      {read.solution_read === "waiting" && <Alert kind="info">Waiting for the reader. It starts when no paper is being read.</Alert>}
      {read.solution_read === "failed" && <Alert kind="warn">The picture could not be read. Keep the picture, or type the text.</Alert>}
      {read.solution_read === "done" && read.solution_reading && (
        <Alert kind="info">
          <div>Text read from the picture (check it against the picture):</div>
          <MathText as="div" text={read.solution_reading} />
          <Button small variant="secondary" onClick={() => change({ solution: read.solution_reading, use_solution_picture: false })}>Use this text</Button>
        </Alert>
      )}
      </div>
    </section>
  );
}

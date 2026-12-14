# Answers and solutions at paper upload: design

Status: **approved and built on 2026-12-13; deployed to the dev environment the same day.**

As built, beyond the design below:
- A fourth choice on the upload screen, "Question paper only", keeps the old upload.
- Students get a solution picture only after the test has closed, and only if they submitted it.
- Deploy order: Student migration `i1_explanation_picture` and Student services first, then Institute migration `0022_answers_and_solutions` and Institute services (an older Student test service refuses an exam that carries a solution picture).

## Why

Staff type the correct answer and the solution for every question on the review page. Their files already contain both, so the system should fill them in and staff only check them.

## What was decided (owner)

- Formats: PDF, Word, Excel, CSV. Mostly typed or scanned.
- Upload asks which layout first, then shows the matching slots:

| Layout | Slots |
|---|---|
| One file with questions, answers and solutions | Paper |
| Two files | Question paper, Answers and solutions |
| Three files | Question paper, Answer key, Solutions |

- All files are uploaded together. Nothing can be added later.
- A solution has a text version and a picture version, like questions and options.
- Solution text is read **on demand** (a button per question), not up front.
- Staff still confirm every question.
- Solution pictures may need a database change and a change to the student result page. Accepted.
- Uploads are mostly one subject per paper.

## Proposals the owner has not confirmed

- Three files: the question paper is required, plus at least one of the other two.
- Answer key and solution disagree: the answer is left blank and flagged.
- A question number that appears twice (numbering restarts per section): those answers are left blank and flagged.

## Sample files (13 sets)

Typed PDFs: question paper, one-page answer key ("1. C 2. B", numbers for NAT), solutions in two columns ("Q.n", text, equations, diagrams, "Correct Answer: X"). Keys run 1..N with no gaps and agree with the solutions in all 13. There is **no** sample with answers inside the paper, none scanned, none in Word, Excel or CSV.

## Approaches for the solution text

1. Read all solutions with the reader during upload: reuses the current flow, but adds up to a few hours per paper on the development laptop.
2. **Picture first, text on demand (chosen):** the review page is ready much sooner. Needs a small request queue.
3. Copy the text out of the PDF: rejected, equations come out broken.

## How it works

### Upload
`POST /paper-reads` takes a layout and up to two more files. Each gets the same checks as the paper (type, content signature, size, page limit). Files are stored under the job and removed with it.

### Answer key (no OCR when typed)
Extends the parser in `services/extraction.py` (today: CSV or text, one line per question, letters only) to also read: several answers per line, NAT numbers, MSQ letter lists, `.xlsx`, `.docx` and typed PDF text. CSV/Excel columns: `question, answer, solution`. A scanned key is read by the reader.

### Matching
By the **printed** question number, never by position. Today the draft stores only the position, so the reader must also keep the printed number. Unmatched answers are reported in the paper notes.

### Solution picture
Typed PDF: find "Q.n" in the solutions file and cut from there to the next number, following columns and pages, stacked into one picture. Word: the same, on the LibreOffice PDF copy. CSV/Excel: text only. A picture over the image size limit is flagged, not shrunk until unreadable.

**Scanned solutions file:** there is no way to find where each solution starts without reading the pages, so such a file is read in full during upload. It is slower, and its text is then already there.

### One file with everything
Under each question, a marker ("Correct Answer", "Ans", "Solution") ends the question and starts the solution, which runs to the next question number. The question and option pictures must stop at the marker.

### Review page
- Answer pre-filled.
- Solution shown as its picture by default, with the crop tool. The solutions pages are stored after the question pages (page numbers continue), so the current crop endpoint works unchanged.
- **Read as text:** asks the worker to read that one solution. The page shows "waiting", then the text with a **Use this text** button. It never overwrites what staff typed.
- Staff choose which version students see: text or picture.
- The request waits if the worker is busy reading a paper.

### Saving and showing it
- Question version gets one new column for the solution picture (Institute migration), and the Student test service gets the matching one (Student migration).
- The picture travels to students the same way question pictures do, and appears **only in the result review**, never during a test.
- Every place that handles the solution text must handle the picture too: create paper, copy questions, add existing question, paper revisions, new question version.

### Safety rules (each needs a test)
- A solution picture is hidden from anyone whose answers are withheld, including through `/question-images/{id}`.
- The picture cleanup must count the new column, or it would delete pictures in use.
- A wrong answer is worse than none: any doubtful match stays blank and flagged.

### Request queue
A job flag says "some solutions are waiting"; each question keeps its state (waiting, done, failed) in its draft data, so reorder and delete keep it. The worker picks these up when no paper is waiting.

## Build order (each step usable and tested on its own)

1. Upload layouts and typed answer keys: answers pre-filled.
2. Solution pictures, end to end, including the student result page (both migrations).
3. Read as text.
4. One-file layout.
5. Scanned and Word files.

## Not included
Adding files after upload; the downloadable answer-key PDF showing solution pictures.

## Needs the owner's OK when the time comes
Migrations on the Neon databases, image rebuilds, commits.

## Risks
- The one-file layout and scanned files are built from a description, with no real sample.
- A cut solution may include a stray heading or lose a figure that sits in the other column; the crop tool is the fix.

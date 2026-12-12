# Paper OCR upload: plan (research stage, nothing implemented)

Status: PLAN ONLY, drafted 2026-12-09. No code, migration or deployment has been done. Owner approval is needed before each phase.

## Goal

Staff upload a question paper (PDF or Word, up to 100 pages or 2 GB, two-column papers included). PaddleOCR-VL extracts questions, options, diagrams and equations (LaTeX). Staff review and edit everything in a preview, confirm every question, and the paper is stored with its own questions. Question types: MCQ, MSQ, NAT only.

## Decisions already made by the owner

- A paper owns its questions (new table). Questions do NOT go to the Question Bank. Staff can copy questions from stored papers into a new paper.
- Built on the Import Processing tab. The existing CSV / Word / text-PDF upload stays unchanged.
- Answers and solutions may be inside the paper or in a separate Word/PDF file; solutions are extracted and shown to students after the test.
- Marks are entered per question type when the test is created. Questions are grouped by type only (MCQ, MSQ, NAT).
- Preview: original page beside each question, flags for abnormalities, full editing. Staff must confirm EVERY question (flagged or not). A paper with unresolved flags cannot be used in a test.
- Options may have both text and a picture (student service and screen change).
- Papers stay on the owner's own infrastructure. The hosted PaddleOCR API is not used. Development runs on the laptop GPU/CPU (GTX 1650 4 GB, slow); production hosting is decided later.
- Target: more than 90% of questions need no edits, measured on the owner's sample papers (to be supplied: two-column, scans, with answers and solutions).

## What research found (2026-12-09, read-only)

Reusable:
- Job / lease / worker pattern (`institute-common/.../models/bulk_import.py`, `inst_paper/bulk_import_worker.py`, `services/bulk_import.py`).
- Object store (`institute_common/objectstore.py`), StoredFile, sweepers, `paper.upload` permission and audit.
- Student side already renders KaTeX, shows pictures in stems and options, and supports MSQ and NAT end to end.
- The older Import Processing flow already blocks import while flags are open (`recognitionReview.tsx`, `recognitionModel.ts`).

Missing or blocking:
1. A Paper links only to Question Bank rows today (`PaperVersionQuestion -> QuestionVersion -> bank_questions`, `institute_common/models/papers.py`). Paper-owned questions need a new table and changes to `exam_generation.py`, `outbox.py` (`build_payload`) and the paper copy-on-write revise logic.
2. Student MCQ rule: an option must have exactly one of text or picture (`student-test-service/app/routes/internal.py`). Must be relaxed, plus the student frontend.
3. Solutions are not in the exam payload or student models; needs a new field through paper, payload, student storage and the review screen.
4. No OCR or GPU worker exists (OCR removed 2026-11-16: accuracy and operational burden). No CUDA image, no model setup, lease default 300 s is too short.
5. No page-image viewer, diagram cropper, equation editor, or per-question confirmation in the frontend. No PDF page rasteriser in the backend.
6. Current paper upload limits: 2 MB / 25 MB package / 500 questions; bulk import streams up to 2 GiB. No limit on page images per paper.

Test results (Papers A and B, outside the app, files in `~/ocr-test`): PaddleOCR-VL and GLM-OCR both read every question and option; MinerU dropped content. PaddleOCR-VL issues seen: option order (Q15, Q39), option pictures not tied to labels (Q21), misaligned options (Q25), axis text duplicated from inside diagrams (Q5). These come from block ordering and assembly, so the plan fixes them in code, not by retraining. Layout must use threshold 0.3; GLM-OCR needs bfloat16 on the laptop GPU.

## Phases

### Phase 0: Prove accuracy (no app code)
Standalone reader: PaddleOCR-VL (layout threshold 0.3) plus post-processing: sort options by label/position, drop text inside diagram boxes, match option pictures to labels by position, guess question type from instructions and options, read answer/solution files and match them to questions. Run on the sample papers. Go/no-go: more than 90% of questions need no edits. Stop here if not met.

### Phase 1: Data and delivery
New paper-owned question tables (tested on a disposable database first; no migration on a shared database without approval). Exam generator and payload read them. Student service accepts text plus picture options. Solutions field added end to end. Route to copy questions between papers.

### Phase 2: Background job
New job type reusing the bulk import job pattern. Word read natively without OCR. PDF pages rasterised. Separate OCR worker service behind a swappable reader interface. Streaming upload up to 2 GB, 100 pages, progress states, retention and clean-up of page images.

### Phase 3: Preview in Import Processing
Page image beside each question; flags (question-number gaps, missing options, unmatched pictures, missing answers, equations that do not render, mismatch with the PDF's own text, model unsure); edit text, options, equations, answer, type; add, delete, reorder, split, merge; crop or replace diagrams; confirm each question and confirm all; paper unusable while any flag is open.

### Phase 4: Use in tests
Marks per type when creating the test; end-to-end tests across both portals.

### Phase 5: Production hosting and speed (later)
Choose GPU hosting on the owner's infrastructure; benchmark minutes per paper.

## Assumptions to confirm
- Equation editing starts as a plain LaTeX box with live KaTeX preview; a visual editor (for example MathLive) only if staff need it.
- Page images expire after the paper is confirmed.
- Existing CSV / Word upload is left alone.

## Risks
- The 90% target is unproven until Phase 0.
- The change spans the paper, exam and student services together.
- Migrations on the shared Neon database need explicit approval.
- Laptop GPU runs are slow (about 80 minutes per paper in tests); use short papers while developing.

## Not yet checked
- Exact size of the student-side change; phase durations; production GPU cost.
- Two-column papers, scans and 2 GB files have not been tested.
- The older math-safety checks on uploaded text were not traced.


## Status (2026-12-09)
- Phase 0 done. Phase 1 (data + delivery) and Phase 2 (background job, real reader, Word reader, worker image) are built; the end-to-end OCR run on one real page worked.
- Phase 3 built, backend and screen: "Read a paper (PDF or Word)" in Import Processing; page image beside each question; edit type, text, options, answer, solution; add, delete, move; confirm one (flagged ones need "I checked the doubts") or all unflagged; the paper can be created only when every question is confirmed (all or nothing; questions are paper-only).
- Not built yet in Phase 3: split / merge questions, crop or replace a diagram, a visual equation editor, separate answer-key / solutions file. Marks per type belong to Phase 4.
- Not run anywhere real: migrations 0020, 0021 (Postgres) and the Student h1; the reader's Docker image.

## Question flow and "picture of the whole question" (2026-12-12)

The Question Bank keeps ONE stem text followed by at most ONE stem picture. A paper whose question has text, a drawing, then more text
(or two drawings) therefore cannot be stored in the order it is printed. Decision (owner): the reader also cuts a **picture of the whole
question including its options** (`data.whole_picture`) and, when the text reading cannot be trusted, uses it from the start
(`data.use_picture`, with the reason in `data.picture_reason`). Staff can switch any question between the text reading and the picture
in the review editor. A picture question is stored as: stem = the picture, options = their letters only.

Cases that switch automatically: a drawing between pieces of text, more than one drawing, text that differs from the PDF's own text,
text read where the PDF holds only part of it as text (a chemical structure inside a sentence), and a reading that was cut off.
Text read where the PDF holds no text at all (a reaction scheme pasted as an image) becomes an ordinary picture block instead.
Two-column pages with a full-width title are ordered in bands (columns.py). Word papers get the same picture, cut from the PDF copy
that LibreOffice makes for the review page (word_preview.py); single-column Word layouts only.

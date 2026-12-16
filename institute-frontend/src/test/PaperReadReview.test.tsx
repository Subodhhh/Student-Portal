import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderApp } from "./renderApp";
import { me, page, stubApi } from "./stubApi";

const PROVIDER = { provider_id: "p1", name: "Alpha", status: "ACTIVE", email: "a@x.io" };
const BRANCH = { branch_id: "b1", provider_id: "p1", name: "Main", city: null, status: "ACTIVE" };
const PHY = { subject_id: "phy", code: "PHYSICS", name: "Physics", status: "ACTIVE" };
const common = { "/api/v1/notifications/unread-count": { unread_count: 0 }, "/api/v1/providers": page([PROVIDER]), "/api/v1/providers/p1/branches": page([BRANCH]),
  "/api/v1/subjects": page([PHY]), "/api/v1/providers/p1/subjects": [PHY], "/api/v1/uploads": page([]), "/api/v1/review-drafts": { items: [] } };
const PA = me("PROVIDER_ADMIN", ["question.read", "question.manage", "paper.read", "paper.create", "paper.upload"]);
const JOB = { job_id: "j1", status: "REVIEW", file_name: "mock.pdf", file_format: "PDF", subject_id: "phy", branch_id: null, page_count: 2, pages_done: 2,
  question_count: 2, flagged_count: 1, confirmed_count: 0, paper_flags: ["Question numbers missing: 3"], paper_id: null, last_error: null, created_at: "2026-12-09T10:00:00Z" };
const MCQ = { type: "MCQ", stem: [{ type: "text", value: "What is \\(2+2\\)?" }], options: ["3", "4", "5", "6"].map((t, i) => ({ label: "ABCD"[i], text: t, image: null })),
  answer: null, solution: null, pages: [1] };
const NAT = { type: "NAT", stem: [{ type: "text", value: "Find g." }], options: [], answer: null, solution: null, pages: [2] };
const QUESTIONS = page([
  { number: 1, data: MCQ, flags: [], confirmed: false, problem: "The correct option must be A, B, C or D." },
  { number: 2, data: NAT, flags: ["Question type not stated; guessed NAT"], confirmed: false, problem: "Enter a number." }]);
afterEach(() => vi.unstubAllGlobals());

describe("Paper reads", () => {
  it("opens the review on its own page from the Review button", async () => {
    stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB, "/api/v1/paper-reads/j1/questions": QUESTIONS });
    renderApp("/papers?tab=imports");
    const review = await screen.findByRole("link", { name: "Review" });
    expect(review.getAttribute("href")).toBe("/papers/reads/j1");
    fireEvent.click(review);
    expect(await screen.findByText("Question 1")).toBeTruthy();              // the editor is on the new page, not inside the tab
  });

  it("lets staff add a picture to the question and replace an option picture, saving it with the question", async () => {
    const calls = stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB, "/api/v1/paper-reads/j1/questions": QUESTIONS,
      "POST /api/v1/paper-reads/j1/pictures": { picture_id: "a".repeat(64) }, "PUT /api/v1/paper-reads/j1/questions/1": { number: 1 } });
    renderApp("/papers/reads/j1");
    await screen.findByText("Question 1");
    fireEvent.change(screen.getByLabelText("Add a picture to the question"), { target: { files: [new File(["x"], "diagram.png", { type: "image/png" })] } });
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.path.endsWith("/questions/1"))).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect((put.body as { stem: { type: string; value: string }[] }).stem).toContainEqual({ type: "image", value: "a".repeat(64) });   // the picture is in the saved question
    expect(screen.getByLabelText("Add the picture of option A")).toBeTruthy();                        // each option has its own button
  });

  it("shows a question in the printed order and offers the pictures of the question", async () => {
    const WHOLE = "c".repeat(64);
    const OPTION = "e".repeat(64);
    const version = { stem: [{ type: "image", value: WHOLE }], options: [{ label: "A", text: "", image: OPTION }, { label: "B", text: "two", image: null }] };
    const mixed = { ...MCQ, stem: [{ type: "text", value: "First text" }, { type: "image", value: "d".repeat(64) }, { type: "text", value: "Table after the diagram" }],
      picture_version: version, picture_reason: "a picture is printed in the middle of the question text", use_picture: false };
    const calls = stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB,
      "/api/v1/paper-reads/j1/questions": page([{ number: 1, data: mixed, flags: [], confirmed: false, problem: null }]), "PUT /api/v1/paper-reads/j1/questions/1": { number: 1 } });
    renderApp("/papers/reads/j1");
    const first = await screen.findByLabelText(/Question text/);
    const second = screen.getByLabelText("More question text");
    const picture = screen.getByAltText("Question picture");
    expect(first.compareDocumentPosition(picture) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();       // text, then the diagram ...
    expect(picture.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();      // ... then the text after it
    expect(screen.getByText(/the text comes first and one picture after it/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Use the pictures of the question" }));
    expect(await screen.findByAltText("Picture of the question")).toBeTruthy();
    expect(screen.getByText(/because a picture is printed in the middle/)).toBeTruthy();
    expect(screen.getByAltText("Option A picture")).toBeTruthy();                                       // an option the reading could not confirm is a picture ...
    expect(screen.getByRole("button", { name: "Show as text" })).toBeTruthy();                           // ... that staff can turn back into text
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect((calls.find((c) => c.method === "PUT")!.body as { use_picture: boolean }).use_picture).toBe(true);
  });

  it("lets staff cut the picture of the question from the page with the crop tool", async () => {
    const version = { stem: [{ type: "image", value: "c".repeat(64) }], options: [] };
    const data = { ...MCQ, pages: [1], picture_version: version, use_picture: true, picture_reason: "x" };
    const calls = stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB,
      "/api/v1/paper-reads/j1/questions": page([{ number: 1, data, flags: [], confirmed: false, problem: null }]),
      "POST /api/v1/paper-reads/j1/crops": { picture_id: "f".repeat(64) }, "PUT /api/v1/paper-reads/j1/questions/1": { number: 1 } });
    renderApp("/papers/reads/j1");
    fireEvent.click(await screen.findByRole("button", { name: "Cut the picture of the question from the page" }));
    const area = (await screen.findByAltText("Page 1 to cut from")).parentElement as HTMLElement;
    area.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100, right: 200, bottom: 100, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.mouseDown(area, { clientX: 20, clientY: 10 });
    fireEvent.mouseMove(area, { clientX: 100, clientY: 50 });
    fireEvent.mouseUp(area);
    fireEvent.click(screen.getByRole("button", { name: "Use this cut" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/crops"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/crops"))!.body).toEqual({ page: 1, left: 0.1, top: 0.1, right: 0.5, bottom: 0.5 });
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));                      // the new picture is saved with the question at once
  });

  it("adds finished questions from the bank to the paper, or a blank one, from the Add question dialog", async () => {
    const version = (id: string, stem: string, type = "MCQ_SINGLE") => ({ question_version_id: id, question_id: `q-${id}`, version_no: 1, stem, option_a: "", option_b: "", option_c: "", option_d: "",
      correct_option: "A", explanation: null, topic: null, marks_positive: null, marks_negative: null, question_type: type });
    const bankItem = (v: ReturnType<typeof version>) => ({ question_id: v.question_id, latest: v });
    const calls = stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB, "/api/v1/paper-reads/j1/questions": QUESTIONS,
      "/api/v1/questions": page([bankItem(version("v1", "Find g.", "NUMERICAL")), bankItem(version("v2", "Define work."))]),
      "POST /api/v1/paper-reads/j1/add-existing": { added: 1, first_number: 3, skipped: [] }, "POST /api/v1/paper-reads/j1/questions": { number: 3 } });
    renderApp("/papers/reads/j1");
    fireEvent.click(await screen.findByRole("button", { name: "+ Add question" }));
    expect(await screen.findByText("Define work.")).toBeTruthy();
    expect(screen.getAllByText("may already be in this paper")).toHaveLength(1);                         // "Find g." is question 2 of the draft
    expect(screen.getByRole("tab", { name: "Platform questions" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Other papers" })).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Select: Define work."));
    fireEvent.click(screen.getByRole("button", { name: "Add 1 selected question" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/add-existing"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/add-existing"))!.body).toEqual({ question_version_ids: ["v2"] });
    await waitFor(() => expect(screen.queryByText("Define work.")).toBeNull());                           // nothing skipped: the dialog closes
    fireEvent.click(screen.getByRole("button", { name: "+ Add question" }));
    fireEvent.click(await screen.findByRole("button", { name: "Write a new question" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/j1/questions"))).toBe(true));
  });

  it("colours the list of numbers: green confirmed, yellow to review and confirm, red with doubts", async () => {
    const mixed = page([{ number: 1, data: MCQ, flags: [], confirmed: true, problem: null }, { number: 2, data: NAT, flags: [], confirmed: false, problem: null },
      { number: 3, data: MCQ, flags: ["The reader is unsure"], confirmed: false, problem: null }]);
    stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB, "/api/v1/paper-reads/j1/questions": mixed });
    renderApp("/papers/reads/j1");
    expect((await screen.findByRole("button", { name: "Question 1, confirmed" })).className).toContain("is-ok");
    expect(screen.getByRole("button", { name: "Question 2, review and confirm" }).className).toContain("is-review");
    expect(screen.getByRole("button", { name: "Question 3, has doubts to resolve" }).className).toContain("is-bad");
    expect(screen.getByText(/Yellow: no doubts/)).toBeTruthy();                                    // the legend is in plain words
  });

  it("lists uploads, shows reading progress and uploads a paper for the chosen subject", async () => {
    const calls = stubApi({ ...common, "/api/v1/auth/me": PA,
      "/api/v1/paper-reads": page([{ ...JOB, job_id: "j2", status: "READING", pages_done: 3, page_count: 10 }]),
      "POST /api/v1/paper-reads": { ...JOB, status: "UPLOADED" } });
    renderApp("/papers?tab=imports");
    expect(await screen.findByText(/page 3 of 10/)).toBeTruthy();
    fireEvent.change(await screen.findByLabelText("Subject for the paper"), { target: { value: "phy" } });
    fireEvent.change(screen.getByLabelText("What are you uploading?"), { target: { value: "PAPER" } });
    fireEvent.change(screen.getByLabelText("Paper file"), { target: { files: [new File(["%PDF-"], "mock.pdf")] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload and read" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/paper-reads")).toBe(true));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toEqual({ file: "mock.pdf", subject_id: "phy", target: "BRANCH", branch_id: "b1", layout: "PAPER" });
  });

  it("asks what is being uploaded first and shows one file box for each file of that layout", async () => {
    stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([]) });
    renderApp("/papers?tab=imports");
    const what = await screen.findByLabelText("What are you uploading?");
    const boxes = () => ["Paper file", "Answer key file", "Solutions file", "Answers and solutions file"].filter((label) => screen.queryByLabelText(label));
    expect(boxes()).toEqual([]);
    for (const [layout, expected] of [["ONE", ["Paper file"]], ["TWO", ["Paper file", "Answers and solutions file"]],
      ["THREE", ["Paper file", "Answer key file", "Solutions file"]]] as const) {
      fireEvent.change(what, { target: { value: layout } });
      expect(boxes()).toEqual(expected);
    }
  });

  it("offers the solution picture, reads it as text on request, and uses that text only when told", async () => {
    const data = { ...MCQ, solution_image: "c".repeat(64), use_solution_picture: true, solution_pages: [2], solution_read: "done", solution_reading: "Two and two is four." };
    const calls = stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB,
      "/api/v1/paper-reads/j1/questions": page([{ number: 1, data, flags: [], confirmed: false, problem: null }]), "PUT /api/v1/paper-reads/j1/questions/1": { number: 1 },
      "POST /api/v1/paper-reads/j1/questions/1/read-solution": { number: 1 } });
    renderApp("/papers/reads/j1");
    expect(await screen.findByAltText("Solution picture")).toBeTruthy();
    expect(screen.queryByLabelText("Solution text")).toBeNull();                       // the picture is what students see
    fireEvent.click(screen.getByRole("button", { name: "Read as text" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/read-solution"))).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Use this text" }));
    expect((screen.getByLabelText("Solution text") as HTMLTextAreaElement).value).toBe("Two and two is four.");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")!.body).toMatchObject({ solution: "Two and two is four.", use_solution_picture: false });
  });

  it("reviews a question beside its page: fix the answer, confirm it, and the paper waits for the rest", async () => {
    const calls = stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB,
      "/api/v1/paper-reads/j1/questions": QUESTIONS,
      "PUT /api/v1/paper-reads/j1/questions/1": { number: 1 }, "POST /api/v1/paper-reads/j1/questions/1/confirm": { number: 1 } });
    renderApp("/papers/reads/j1");
    expect(await screen.findByText("Question 1")).toBeTruthy();
    expect(screen.getByAltText("Page 1 of the paper").getAttribute("src")).toContain("/api/v1/paper-reads/j1/pages/1");
    expect(document.querySelector(".katex")).toBeTruthy();                                        // the equation is typeset
    expect(screen.getByText(/Question numbers missing: 3/)).toBeTruthy();                         // doubts about the whole paper are shown
    expect((screen.getByRole("button", { name: /Resolve 2 more/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("Option B is correct"));
    fireEvent.click(screen.getByRole("button", { name: "Save and confirm" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/questions/1/confirm"))).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect((put.body as { answer: string }).answer).toBe("B");
    expect(calls.find((c) => c.path.endsWith("/confirm"))!.body).toEqual({ acknowledge_flags: false });
    expect(await screen.findByRole("heading", { name: /^Question 2/ })).toBeTruthy();            // after confirming, the next question opens
  });

  it("removes an option: the ones after it move up, the labels run A, B, C again, and the answer follows its option", async () => {
    const msq = { ...MCQ, type: "MSQ", answer: ["B", "D"] };
    stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB,
      "/api/v1/paper-reads/j1/questions": page([{ number: 1, data: msq, flags: [], confirmed: false, problem: null }]),
      "PUT /api/v1/paper-reads/j1/questions/1": { number: 1 } });
    renderApp("/papers/reads/j1");
    fireEvent.click(await screen.findByRole("button", { name: "Remove option B" }));
    expect((screen.getByLabelText("Option A") as HTMLInputElement).value).toBe("3");
    expect((screen.getByLabelText("Option B") as HTMLInputElement).value).toBe("5");            // C moved up to B
    expect((screen.getByLabelText("Option C") as HTMLInputElement).value).toBe("6");            // D moved up to C
    expect(screen.queryByLabelText("Option D")).toBeNull();
    expect((screen.getByLabelText("Option C is correct") as HTMLInputElement).checked).toBe(true);    // D was correct: now C
    expect((screen.getByLabelText("Option B is correct") as HTMLInputElement).checked).toBe(false);   // B was removed with its tick
  });

  it("asks staff to tick that they checked a flagged question before it can be confirmed", async () => {
    stubApi({ ...common, "/api/v1/auth/me": PA, "/api/v1/paper-reads": page([JOB]), "/api/v1/paper-reads/j1": JOB, "/api/v1/paper-reads/j1/questions": QUESTIONS });
    renderApp("/papers/reads/j1");
    fireEvent.click(await screen.findByRole("button", { name: /^Question 2,/ }));
    expect(await screen.findByText("Question type not stated; guessed NAT")).toBeTruthy();
    const confirm = screen.getByRole("button", { name: "Confirm" }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText(/I have checked the doubts/));
    expect(confirm.disabled).toBe(false);
  });
});

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import TestAttemptPage from "../student/TestAttemptPage";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const q = (id: string, subject: string) => ({
  question_id: id, question_order: 1, subject, question_text: `${subject} question ${id}`, question_type: "MCQ",
  option_a: "a", option_b: "b", option_c: "c", option_d: "d", marks: 4, negative_marks: 1, image_reference: null });

const globalTest = {
  test_id: "t1", name: "NEET UG - 01(testing)", description: null, duration_minutes: 180, total_questions: 2, total_marks: 8,
  start_at: null, end_at: null, status: "ACTIVE", global_occurrence_id: "occ-1",
  provider: { provider_id: "p", name: "Anchor Academy" }, branch: { branch_id: "b", name: "Anchor Branch", city: null, state: null },
  sections: [
    { position: 3, subject: "Biology", status: "NO_SUBMISSION", message: "Your institute has not submitted a Biology paper for this test.", question_count: 0 },
    { position: 1, subject: "Physics", status: "PAPER", message: null, question_count: 1 },
    { position: 2, subject: "Chemistry", status: "PAPER", message: null, question_count: 1 },
  ],
  questions: [q("q2", "Physics"), q("q1", "Chemistry")],   // the server's per-student order
};

const state = (warnings: number, extra: Record<string, unknown> = {}) => ({
  attempt_id: "a1", status: "IN_PROGRESS", warnings, threshold: 3, submit_reason: null, review_status: null, review: null, ...extra });

type Call = { url: string; method: string; body: unknown };

function renderAttempt(events: (n: number) => unknown = (n) => state(n)) {
  const expires = new Date(Date.now() + 3600_000).toISOString();
  const calls: Call[] = [];
  let reported = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.endsWith("/tests/t1/start")) return json(200, globalTest);
    if (url.endsWith("/profile")) return json(200, { first_name: "A", last_name: "B" });
    if (url.endsWith("/attempts/start")) return json(200, { attempt_id: "a1", test_id: "t1", started_at: expires, expires_at: expires, status: "IN_PROGRESS" });
    if (url.endsWith("/attempts/a1/answers")) return json(200, []);
    if (url.endsWith("/attempts/a1/integrity")) return json(200, state(0));
    if (url.endsWith("/attempts/a1/integrity-events")) return json(200, events(++reported));
    if (url.endsWith("/attempts/a1/review")) return json(200, { status: "OPEN", student_message: "x", decision_reason: null });
    return json(200, {});
  }));
  render(<MemoryRouter initialEntries={["/tests/t1/attempt"]}><Routes><Route path="/tests/:testId/attempt" element={<TestAttemptPage />} /></Routes></MemoryRouter>);
  return calls;
}

async function begin() {
  fireEvent.click(await screen.findByRole("button", { name: "I Understand, Start Exam" }));
  await screen.findByText("NEET UG - 01(testing)");
}

function hide() {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
  document.dispatchEvent(new Event("visibilitychange"));
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
}

afterEach(() => vi.unstubAllGlobals());

describe("Global Test attempt", () => {
  it("shows every configured subject as a tab in order, the canonical title, and why a subject has no paper", async () => {
    renderAttempt();
    await begin();
    expect(screen.getByText("Global Test")).toBeTruthy();
    expect(screen.queryByText("Anchor Academy")).toBeNull();
    const tabs = screen.getAllByRole("button").map((b) => b.textContent).filter((t) => ["All Sections", "Physics", "Chemistry", "Biology"].includes(t ?? ""));
    expect(tabs).toEqual(["All Sections", "Physics", "Chemistry", "Biology"]);
    expect(screen.getByText("Physics question q2")).toBeTruthy();         // the server's order: first question first
    fireEvent.click(screen.getByRole("button", { name: "Biology" }));
    expect(screen.getByText("Your institute has not submitted a Biology paper for this test.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Chemistry" }));
    expect(screen.getByText("Chemistry question q1")).toBeTruthy();
  });
});

describe("Question header and moving between subjects", () => {
  it("numbers questions across subjects and shows the type and marks next to the number", async () => {
    renderAttempt();
    await begin();
    fireEvent.click(screen.getByRole("button", { name: "Physics" }));
    expect(screen.getByText("Question 1 of 2 | MCQ")).toBeTruthy();
    expect(screen.getByText("+4 / -1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Chemistry" }));
    expect(screen.getByText("Question 2 of 2 | MCQ")).toBeTruthy();          // Chemistry continues after Physics, it does not restart at 1
  });

  it("Save & Next on the last question of a subject opens the first question of the next subject, and Previous comes back", async () => {
    renderAttempt();
    await begin();
    fireEvent.click(screen.getByRole("button", { name: "Physics" }));
    fireEvent.click(screen.getByRole("button", { name: "Save & Next" }));
    expect(screen.getByText("Chemistry question q1")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Chemistry" }).className).toContain("active");   // the tab followed the question
    expect((screen.getByRole("button", { name: "Save & Next" }) as HTMLButtonElement).disabled).toBe(true);   // last question of the test
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(screen.getByText("Physics question q2")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Physics" }).className).toContain("active");
  });
});

describe("Mathematical and chemical notation", () => {
  it("typesets the question and its options exactly as approved in the institute preview", async () => {
    const math = { ...q("q2", "Physics"), question_text: "Evaluate \\(\\int_{0}^{\\pi} \\sin x\\,dx\\) for \\(\\mathrm{SO_{4}^{2-}}\\).",
      option_a: "\\(0\\)", option_b: "\\(1\\)", option_c: "\\(2\\)", option_d: "\\(\\pi\\)" };
    globalTest.questions.splice(0, 1, math);
    try {
      renderAttempt();
      await begin();
      const heading = await screen.findByRole("heading", { level: 2, name: /Evaluate/ });
      expect(heading.querySelectorAll(".katex").length).toBe(2);
      expect(heading.textContent).not.toContain("\\int");                        // typeset, not LaTeX source
      expect(document.querySelectorAll(".test-attempt-options .katex").length).toBe(4);
      const radios = screen.getAllByRole("radio") as HTMLInputElement[];
      expect(radios.map((r) => r.value).slice(0, 4)).toEqual(["A", "B", "C", "D"]);   // an option is identified by its letter, as stored
    } finally {
      globalTest.questions.splice(0, 1, q("q2", "Physics"));
    }
  });
});

describe("Attempt before questions", () => {
  it("starts (or resumes) the attempt before loading the questions", async () => {
    const calls = renderAttempt();
    await begin();
    const urls = calls.map((c) => c.url);
    expect(urls.findIndex((u) => u.endsWith("/attempts/start"))).toBeLessThan(urls.findIndex((u) => u.endsWith("/tests/t1/start")));
  });

  it("sends the student back to choose papers and loads no questions when a choice is missing", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      calls.push(url);
      if (url.endsWith("/attempts/start")) return json(409, { detail: { code: "SELECTION_REQUIRED", subjects: ["Physics", "Chemistry"] } });
      return json(200, {});
    }));
    render(<MemoryRouter initialEntries={["/tests/t1/attempt"]}><Routes><Route path="/tests/:testId/attempt" element={<TestAttemptPage />} />
      <Route path="/tests/:testId" element={<p>details page</p>} /></Routes></MemoryRouter>);
    fireEvent.click(await screen.findByRole("button", { name: "I Understand, Start Exam" }));
    expect(await screen.findByText(/before starting: Physics, Chemistry/)).toBeTruthy();
    expect(calls.some((u) => u.endsWith("/tests/t1/start"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Choose Papers" }));
    expect(await screen.findByText("details page")).toBeTruthy();
  });

  function stubStart(start: () => Response, extra: (url: string) => Response | null = () => null) {
    const calls: Call[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? "GET", body: null });
      const special = extra(url);
      if (special) return special;
      if (url.endsWith("/attempts/start")) return start();
      if (url.endsWith("/tests/t1/start")) return json(200, globalTest);
      return json(200, {});
    }));
    render(<MemoryRouter initialEntries={["/tests/t1/attempt"]}><Routes><Route path="/tests/:testId/attempt" element={<TestAttemptPage />} /></Routes></MemoryRouter>);
    return calls;
  }

  it("loads no questions when the attempt cannot be started", async () => {
    const calls = stubStart(() => json(503, { detail: "Paper selection is temporarily unavailable" }),
      (url) => (url.endsWith("/attempts/test/t1") ? json(404, { detail: "Not found" }) : null));
    fireEvent.click(await screen.findByRole("button", { name: "I Understand, Start Exam" }));
    expect(await screen.findByText("Unable to Load Test")).toBeTruthy();
    expect(calls.some((c) => c.url.endsWith("/tests/t1/start"))).toBe(false);
  });

  it("loads no questions when the attempt cannot be started and the lookup says has_attempt: false", async () => {
    const calls = stubStart(() => json(503, { detail: "Paper selection is temporarily unavailable" }),
      (url) => (url.endsWith("/attempts/test/t1") ? json(200, { has_attempt: false }) : null));
    fireEvent.click(await screen.findByRole("button", { name: "I Understand, Start Exam" }));
    expect(await screen.findByText("Unable to Load Test")).toBeTruthy();
    expect(calls.some((c) => c.url.endsWith("/tests/t1/start"))).toBe(false);
  });

  it("shows an already submitted attempt as submitted and never starts it again", async () => {
    const calls = stubStart(() => json(400, { detail: "You have already attempted this test" }), (url) => {
      if (url.endsWith("/attempts/test/t1")) return json(200, { attempt_id: "a1", test_id: "t1", status: "SUBMITTED", expires_at: new Date().toISOString() });
      if (url.endsWith("/attempts/a1/integrity")) return json(200, state(0, { status: "SUBMITTED" }));
      return null;
    });
    fireEvent.click(await screen.findByRole("button", { name: "I Understand, Start Exam" }));
    expect(await screen.findByText("Test Submitted")).toBeTruthy();
    expect(screen.queryByText("Unable to Load Test")).toBeNull();
    expect(calls.filter((c) => c.url.endsWith("/attempts/start"))).toHaveLength(1);
    expect(calls.some((c) => c.url.endsWith("/attempts/a1/answers"))).toBe(false);
  });

  it("resumes a running attempt after a reload with its saved answers", async () => {
    const expires = new Date(Date.now() + 3600_000).toISOString();
    const calls = stubStart(() => json(200, { attempt_id: "a1", test_id: "t1", started_at: expires, expires_at: expires, status: "IN_PROGRESS" }),
      (url) => (url.endsWith("/attempts/a1/answers") ? json(200, [{ question_id: "q2", selected_answer: "B" }]) : null));
    await begin();
    const urls = calls.map((c) => c.url);
    expect(urls.filter((u) => u.endsWith("/attempts/start"))).toHaveLength(1);                     // the same attempt is returned, never a second
    expect(urls.findIndex((u) => u.endsWith("/tests/t1/start"))).toBeGreaterThan(urls.findIndex((u) => u.endsWith("/attempts/start")));
    expect(urls.findIndex((u) => u.endsWith("/attempts/a1/answers"))).toBeGreaterThan(urls.findIndex((u) => u.endsWith("/tests/t1/start")));
    await waitFor(() => expect((document.querySelector('input[name="question-q2"][value="B"]') as HTMLInputElement)?.checked).toBe(true));
  });

  it("loads an ordinary test (no papers) the same way", async () => {
    const ordinary = { ...globalTest, global_occurrence_id: null, sections: null, name: "Weekly Test" };
    const expires = new Date(Date.now() + 3600_000).toISOString();
    const calls = stubStart(() => json(200, { attempt_id: "a1", test_id: "t1", started_at: expires, expires_at: expires, status: "IN_PROGRESS" }),
      (url) => (url.endsWith("/tests/t1/start") ? json(200, ordinary) : url.endsWith("/attempts/a1/answers") ? json(200, []) : null));
    fireEvent.click(await screen.findByRole("button", { name: "I Understand, Start Exam" }));
    expect(await screen.findByText("Weekly Test")).toBeTruthy();
    expect(screen.getByText("Physics question q2")).toBeTruthy();
    expect(calls.some((c) => c.url.includes("/papers") || c.url.includes("/selection"))).toBe(false);
  });
});

describe("Exam integrity", () => {
  it("explains the rules first and starts nothing (no attempt, no timer) until the student accepts them", async () => {
    const calls = renderAttempt();
    expect(await screen.findByText("Exam Integrity Agreement")).toBeTruthy();
    expect(calls.some((c) => c.url.endsWith("/attempts/start"))).toBe(false);
    await begin();
    expect(calls.filter((c) => c.url.endsWith("/attempts/start"))).toHaveLength(1);
  });

  it("reports leaving the test and shows the server's warning count", async () => {
    const calls = renderAttempt();
    await begin();
    expect(await screen.findByText(/Warnings: 0 \/ 3/)).toBeTruthy();
    await act(async () => hide());
    expect(await screen.findByText(/Warnings: 1 \/ 3/)).toBeTruthy();
    const sent = calls.filter((c) => c.url.endsWith("/integrity-events"));
    expect(sent).toHaveLength(1);
    expect(sent[0].body).toMatchObject({ kind: "TAB_HIDDEN" });
    expect((sent[0].body as { client_event_id: string }).client_event_id).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("never counts the page's own submit dialog or a reload as leaving", async () => {
    const calls = renderAttempt();
    await begin();
    vi.spyOn(window, "confirm").mockImplementation(() => {
      window.dispatchEvent(new Event("blur"));                          // the native dialog takes focus from the window
      return false;
    });
    fireEvent.click(screen.getByRole("button", { name: /Submit Test/ }));
    window.dispatchEvent(new Event("beforeunload"));                    // a reload
    await act(async () => hide());
    expect(calls.filter((c) => c.url.endsWith("/integrity-events"))).toHaveLength(0);
  });

  it("shows the automatic submission, its reason, and lets the student ask the institute for a review", async () => {
    const calls = renderAttempt(() => state(3, { status: "AUTO_SUBMITTED", submit_reason: "WARNING_THRESHOLD", review_status: "UNDER_REVIEW", auto_submitted: true }));
    await begin();
    await act(async () => hide());
    expect(await screen.findByText("Test submitted automatically")).toBeTruthy();
    expect(screen.getByText(/because 3 warnings were recorded/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/tell your institute what happened/), { target: { value: "A system update prompt took focus." } });
    fireEvent.click(screen.getByRole("button", { name: "Request a review" }));
    await waitFor(() => expect(screen.getByText(/Review requested/)).toBeTruthy());
    expect(calls.find((c) => c.url.endsWith("/attempts/a1/review"))?.body).toEqual({ message: "A system update prompt took focus." });
  });
});

describe("Pictures in questions and options", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("shows the question picture and picture options, and a picture option keeps its own letter", async () => {
    const pictured = { ...q("q2", "Physics"), question_text: "", question_image: "c".repeat(64),
      option_a: "", option_a_image: "a".repeat(64), option_b: "", option_b_image: "b".repeat(64) };
    globalTest.questions.splice(0, 1, pictured);
    try {
      const calls = renderAttempt();
      await begin();
      const question = await screen.findByAltText("Question picture");
      expect((question as HTMLImageElement).src).toMatch(new RegExp(`/tests/t1/images/${"c".repeat(64)}$`));
      expect((screen.getByAltText("Option B picture") as HTMLImageElement).src).toMatch(/\/tests\/t1\/images\/b{64}$/);
      const radios = screen.getAllByRole("radio") as HTMLInputElement[];
      expect(radios.map((r) => r.value).slice(0, 4)).toEqual(["A", "B", "C", "D"]);          // nothing dropped or shifted
      fireEvent.click(radios[1]);
      await waitFor(() => expect(calls.some((c) => c.url.endsWith("/attempts/a1/answers") && c.method !== "GET"
        && JSON.stringify(c.body).includes('"selected_answer":"B"'))).toBe(true));
    } finally {
      globalTest.questions.splice(0, 1, q("q2", "Physics"));
    }
  });
});

describe("MSQ and NAT questions", () => {
  const msq = { ...q("q2", "Physics"), question_type: "MCQ_MULTI", option_a: null, option_b: null, option_c: null, option_d: null,
    content: { options: [{ id: "A", text: "Force" }, { id: "B", text: "Mass" }, { id: "C", text: "Velocity" }] } };
  const nat = { ...q("q1", "Chemistry"), question_type: "NUMERICAL", option_a: null, option_b: null, option_c: null, option_d: null,
    content: { format: "DECIMAL", decimals: 2, unit: "m/s²" } };
  const saved = (calls: Call[]) => calls.filter((c) => c.url.endsWith("/attempts/a1/answers") && c.method === "POST").map((c) => (c.body as { selected_answer: string | null }).selected_answer);

  it("ticks several MSQ options and saves them as one answer; a NAT number is checked before it is saved", async () => {
    (globalTest.questions as unknown[]).splice(0, 2, msq, nat);       // typed questions have no option_a-d
    try {
      const calls = renderAttempt();
      await begin();
      expect(screen.getByText(/One or more options are correct/)).toBeTruthy();
      const boxes = screen.getAllByRole("checkbox") as HTMLInputElement[];
      expect(boxes.map((b) => b.value)).toEqual(["A", "B", "C"]);
      fireEvent.click(boxes[0]);
      await waitFor(() => expect(saved(calls)).toEqual(["A"]));
      fireEvent.click(screen.getAllByRole("checkbox")[2]);
      await waitFor(() => expect(saved(calls)).toEqual(["A", "AC"]));          // the chosen letters, sorted

      fireEvent.click(screen.getByRole("button", { name: "Chemistry" }));
      const box = await screen.findByLabelText(/Your answer/);
      expect(screen.getByText("m/s²")).toBeTruthy();
      fireEvent.change(box, { target: { value: "1e3" } });
      fireEvent.blur(box);
      expect((await screen.findByRole("alert")).textContent).toMatch(/digits/);
      expect(saved(calls)).toEqual(["A", "AC"]);                               // an invalid number is never sent
      fireEvent.change(box, { target: { value: "9.8" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await waitFor(() => expect(saved(calls)).toEqual(["A", "AC", "9.8"]));
    } finally {
      globalTest.questions.splice(0, 2, q("q2", "Physics"), q("q1", "Chemistry"));
    }
  });
});

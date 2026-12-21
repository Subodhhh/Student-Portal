import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { renderApp } from "./renderApp";
import { me, stubApi } from "./stubApi";

const PERMS = ["paper.read", "question.read", "paper.create", "paper.approve", "paper.publish"];
const version = (status: string) => ({ paper_version_id: "pv1", paper_id: "pp", version_no: 1, status, question_count: 1, total_marks: "4.00", created_at: "2026-10-01T00:00:00Z" });
const q = { question_version_id: "qv", version_no: 1, stem: "What is g?", option_a: "9.8", option_b: "1", option_c: "2", option_d: "3", correct_option: null,
  marks_positive: "4", marks_negative: "1", explanation: null, topic: null, answers_hidden: true };
const detail = (scope: string, status: string) => ({ paper_id: "pp", scope, subject_id: "phy", title: "Daily paper", latest_version: version(status), questions: [q], history: [] });

function open(who: ReturnType<typeof me>, scope: string, status: string) {
  stubApi({ "/api/v1/auth/me": who, "/api/v1/notifications/unread-count": { unread_count: 0 }, "/api/v1/paper-versions/pv1": detail(scope, status),
    "/api/v1/papers/pp/versions": [version(status)] });
  renderApp("/papers/pv1");
}
const buttons = () => screen.queryAllByRole("button").map((b) => b.textContent);
afterEach(() => vi.unstubAllGlobals());

describe("paper actions follow who may change the paper", () => {
  it.each([["VALIDATED", "Approve"], ["APPROVED", "Publish"], ["PUBLISHED", "Withdraw"]])("hides %s actions on platform papers from provider staff", async (status, action) => {
    for (const role of ["PROVIDER_ADMIN", "BRANCH_ADMIN", "TEACHER"]) {
      open(me(role, PERMS), "GLOBAL", status);
      expect(await screen.findByText(/What is g\?/)).toBeTruthy();
      expect(buttons()).not.toContain(action);
      expect(buttons()).not.toContain("Correct");
      expect(buttons()).not.toContain("Reject draft");
      expect(buttons()).not.toContain("Override status");
      document.body.innerHTML = "";
      vi.unstubAllGlobals();
    }
  });

  it("shows the question picture and option pictures of a paper question", async () => {
    const pic = { ...q, stem_image_id: "img-stem", option_b_image_id: "img-b" };
    stubApi({ "/api/v1/auth/me": me("TEACHER", PERMS), "/api/v1/notifications/unread-count": { unread_count: 0 },
      "/api/v1/paper-versions/pv1": { ...detail("PROVIDER", "VALIDATED"), questions: [pic] }, "/api/v1/papers/pp/versions": [version("VALIDATED")] });
    renderApp("/papers/pv1");
    expect(await screen.findByAltText("Question picture")).toBeTruthy();
    expect(screen.getByAltText("Option B picture")).toBeTruthy();
  });

  it("explains withheld Global Test answers", async () => {
    open(me("TEACHER", PERMS), "GLOBAL", "PUBLISHED");
    expect(await screen.findByText(/hidden until your students' review window opens/)).toBeTruthy();
  });

  it("shows platform paper actions to platform administrators", async () => {
    open(me("SUPER_ADMIN", [...PERMS, "paper.override_status"]), "GLOBAL", "VALIDATED");
    expect(await screen.findByText(/What is g\?/)).toBeTruthy();
    expect(buttons()).toEqual(expect.arrayContaining(["Approve", "Approve & publish", "Reject draft", "Correct", "Override status"]));
  });

  it("keeps provider paper actions for provider staff with the permissions", async () => {
    open(me("PROVIDER_ADMIN", PERMS), "PROVIDER", "APPROVED");
    expect(await screen.findByText(/What is g\?/)).toBeTruthy();
    expect(buttons()).toEqual(expect.arrayContaining(["Publish", "Withdraw", "Correct"]));
    expect(buttons()).not.toContain("Override status");
  });

  it("hides actions the user has no permission for, even on provider papers", async () => {
    open(me("TEACHER", ["paper.read", "question.read"]), "PROVIDER", "VALIDATED");
    expect(await screen.findByText(/What is g\?/)).toBeTruthy();
    for (const action of ["Approve", "Reject draft", "Correct"]) expect(buttons()).not.toContain(action);
  });

  it("offers Override only with the permission, and never on platform papers to provider staff", async () => {
    open(me("PROVIDER_ADMIN", [...PERMS, "paper.override_status"]), "PROVIDER", "APPROVED");
    expect(await screen.findByText(/What is g\?/)).toBeTruthy();
    expect(buttons()).toContain("Override status");
    document.body.innerHTML = "";
    open(me("PROVIDER_ADMIN", [...PERMS, "paper.override_status"]), "GLOBAL", "APPROVED");
    expect(await screen.findByText(/What is g\?/)).toBeTruthy();
    expect(buttons()).not.toContain("Override status");
  });

  it("explains that a published paper is changed through a new version when Override is pressed", async () => {
    open(me("SUPER_ADMIN", [...PERMS, "paper.override_status"]), "PROVIDER", "PUBLISHED");
    fireEvent.click(await screen.findByRole("button", { name: "Override status" }));
    expect(await screen.findByText(/never changed in place/)).toBeTruthy();
    expect(screen.queryByLabelText(/New status/)).toBeNull();
  });

  it("shows a one-line hint for the status", async () => {
    open(me("TEACHER", PERMS), "PROVIDER", "APPROVED");
    expect(await screen.findByText(/Approved: checked and locked/)).toBeTruthy();
  });
});

describe("questions without marks", () => {
  const unmarked = { ...q, marks_positive: null, marks_negative: null, answers_hidden: false, correct_option: "A" };
  const two = [unmarked, { ...unmarked, question_version_id: "qv2", stem: "What is h?" }];
  const openDraft = (questions: unknown[], status = "VALIDATED", extra: Record<string, unknown> = {}) => {
    const calls = stubApi({ "/api/v1/auth/me": me("TEACHER", PERMS), "/api/v1/notifications/unread-count": { unread_count: 0 },
      "/api/v1/paper-versions/pv1": { ...detail("PROVIDER", status), questions }, "/api/v1/papers/pp/versions": [version(status)], ...extra });
    renderApp("/papers/pv1");
    return calls;
  };

  it("blocks Approve and Approve & publish and shows the red link under each unmarked question", async () => {
    openDraft(two);
    expect(await screen.findAllByText(/Marks are not assigned to this question/)).toHaveLength(2);
    expect(screen.getByText(/2 questions have no marks\. Assign marks before you can approve/)).toBeTruthy();
    for (const name of ["Approve", "Approve & publish"]) expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("opens the question prefilled with the marks to fill and saves one new version for all unmarked questions", async () => {
    const calls = openDraft(two, "VALIDATED", { "POST /api/v1/paper-versions/pv1/revisions": { paper_version_id: "pv2" } });
    fireEvent.click((await screen.findAllByRole("button", { name: /Assign marks/ }))[0]);
    expect(await screen.findByText("Assign marks to question 1")).toBeTruthy();
    expect((screen.getByLabelText("Question") as HTMLTextAreaElement).value).toBe("What is g?");        // everything else is prefilled
    expect((screen.getByLabelText("Marks") as HTMLInputElement).value).toBe("");
    const save = screen.getByRole("button", { name: "Save as new version" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);                                                                     // marks are required here
    fireEvent.change(screen.getByLabelText("Marks"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("Negative marks"), { target: { value: "1" } });
    fireEvent.click(screen.getByLabelText(/Apply the same marks to the other 1 unmarked question/));
    fireEvent.click(save);
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/revisions"))).toBe(true));
    const sent = calls.find((c) => c.path.endsWith("/revisions"))!.body as { edits: Record<string, unknown>[]; reason: string };
    expect(sent.edits).toEqual([{ position: 1, marks_positive: "4", marks_negative: "1" }, { position: 2, marks_positive: "4", marks_negative: "1" }]);
    expect(sent.reason).toBe("Marks assigned to question 1");
  });

  it("sets the marks of an MSQ question without any negative marks or text fields", async () => {
    const msq = { ...unmarked, question_type: "MCQ_MULTI", correct_option: null, content: { options: [{ id: "A", text: "x" }, { id: "B", text: "y" }] }, answer_key: { correct: ["A"] } };
    const calls = openDraft([msq], "APPROVED", { "POST /api/v1/paper-versions/pv1/revisions": { paper_version_id: "pv2" } });
    fireEvent.click(await screen.findByRole("button", { name: /Assign marks/ }));
    expect(await screen.findByText(/never loses marks/)).toBeTruthy();
    expect(screen.queryByLabelText("Negative marks")).toBeNull();
    expect(screen.queryByLabelText("Question")).toBeNull();
    fireEvent.change(screen.getByLabelText("Marks"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save as new version" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/revisions"))).toBe(true));
    expect((calls.find((c) => c.path.endsWith("/revisions"))!.body as { edits: unknown[] }).edits).toEqual([{ position: 1, marks_positive: "4" }]);
  });

  it("lets a marked question's marks be edited on an approved paper", async () => {
    openDraft([{ ...q, answers_hidden: false }], "APPROVED");
    fireEvent.click(await screen.findByRole("button", { name: "Edit marks" }));
    expect(await screen.findByText("Edit marks of question 1")).toBeTruthy();
    expect((screen.getByLabelText("Marks") as HTMLInputElement).value).toBe("4");
  });

  it("approves and publishes in one step", async () => {
    const calls = openDraft([{ ...q, answers_hidden: false }], "VALIDATED", { "POST /api/v1/paper-versions/pv1/approve-publish": version("PUBLISHED") });
    fireEvent.click(await screen.findByRole("button", { name: "Approve & publish" }));
    fireEvent.click(await screen.findByRole("button", { name: /^Approve and publish|Confirm|Yes|OK/i }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/approve-publish"))).toBe(true));
  });
});

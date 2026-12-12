/** Papers uploaded as PDF/Word and read by the paper reader: the job, and the draft questions staff review (paper service /paper-reads). */
export type ReadJob = {
  job_id: string; status: "UPLOADED" | "READING" | "REVIEW" | "DONE" | "FAILED" | "CANCELLED"; file_name: string; file_format: string;
  subject_id: string; branch_id: string | null; page_count: number; pages_done: number; question_count: number; flagged_count: number;
  confirmed_count: number; paper_flags: string[] | null; paper_id: string | null; last_error: string | null; created_at: string;
};

export type DraftOption = { label: string; text: string; image: string | null };
export type StemPart = { type: "text" | "image"; value: string };
export type PictureVersion = { stem: StemPart[]; options: DraftOption[] };
export type NatKey = { value?: string; tolerance?: { kind: string; amount?: string } };
export type DraftData = {
  type: "MCQ" | "MSQ" | "NAT" | null; stem: StemPart[]; options: DraftOption[]; answer: string | string[] | NatKey | null;
  nat?: { format?: string; decimals?: number; unit?: string | null } | null; solution: string | null; pages?: number[];
  // the same question as pictures (a picture of the question, and a picture or the text for each option): staff may use it instead of the reading
  picture_version?: PictureVersion | null; picture_reason?: string | null; use_picture?: boolean;
};
export type DraftQuestion = { number: number; data: DraftData; flags: string[]; confirmed: boolean; problem: string | null };

export const readPath = (id: string) => `/api/v1/paper-reads/${id}`;
export const isBusy = (j: ReadJob) => j.status === "UPLOADED" || j.status === "READING";

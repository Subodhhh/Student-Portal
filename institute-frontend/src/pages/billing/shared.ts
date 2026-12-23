/** Small things the billing screens share. */
export type Inv = {
  invoice_id: string; invoice_number: string; provider_id: string; amount: string; due_on: string; status: string;
  paid: string; refunded: string; balance: string; academic_year: string | null; quantity: number | null; unit_price: string | null;
};
export type InvDetail = Inv & {
  payments: { payment_id: string; amount: string; method: string; reference: string; at: string }[];
  adjustments: { kind: string; amount: string; reason: string; at: string }[];
};
/** A fresh key per click, so a retried request records a payment once. */
export const idempotencyKey = () => crypto.randomUUID();

/** "2026-2027" for a date in April 2026 to March 2027 (the year picker's default). */
export function currentYear(today = new Date()): string {
  const start = today.getMonth() >= 3 ? today.getFullYear() : today.getFullYear() - 1;
  return `${start}-${start + 1}`;
}
export const yearChoices = (): string[] => {
  const start = Number(currentYear().slice(0, 4));
  return [start - 2, start - 1, start, start + 1].map((y) => `${y}-${y + 1}`);
};

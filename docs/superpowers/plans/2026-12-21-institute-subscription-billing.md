# Institute Subscription Billing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bill each institute per distinct student per academic year (rate set per institute), with online payment through Razorpay, a year-end renewal request flow, a pause of new tests for unrenewed students, an approval-based refund flow, GST invoices, and a per-student payment record.

**Architecture:** The operations service owns all billing tables and gains a worker that builds a student ledger and draft invoices from the enrollments table (read-only). Renewals create enrollments through a new internal API of the enrollment service (ops may not write enrollments). The exam service gains one filter in `resolve_audience`. Razorpay is reached through a gateway interface with a fake for tests; the signed webhook, never the browser redirect, marks money received.

**Tech Stack:** FastAPI + SQLAlchemy + Alembic (per-service chain), Redis rate limits, reportlab (already in `institute-common/requirements.txt`) for PDFs, React + Vite + vitest, Razorpay Orders API and Checkout, `docker-compose.yml` worker pattern.

**Spec:** This document, section "Decisions". The decisions are also saved in the owner's project memory (`billing-subscription-decisions`).

## Decisions (the spec)

| Topic | Decision |
|---|---|
| Rate | Per institute, set by **Super Admin only**, frozen on the subscription (example INR 800.00 per student per academic year). **Exclusive of GST.** |
| Billable student | Distinct `student_id` with at least one enrollment at that institute whose academic profile year is that year. Transfers count once. A student at two institutes is billed by each. Once billed, always billed. No proration. |
| Academic year | Label `YYYY-YYYY+1`. Year end is a per-institute setting, default 31 March. |
| Invoice | Draft built by the worker; **issued** by Super Admin or Platform Admin. `amount` stays the grand total payable (taxable + GST) so payment and balance code is unchanged. Due 15 days after issue. No automatic late fee. |
| GST | Issuer legal entity **not decided**: issuing is blocked until the issuer profile, the institute's billing profile and the GST rate setting are complete. Tax rate is never hard-coded. Same state code gives CGST + SGST, different gives IGST. Invoice number format `INV-2627-00001` (financial year Apr-Mar, at most 16 characters, consecutive, allocated at issue) pending accountant confirmation. |
| Reminders | 3 days before due, on the due date, 7 and 15 days after. |
| Renewal | Institute Admin **submits a request** (ticks students). **Super Admin and Platform Admin confirm** or adjust. Branch Admin read-only. Submitting changes nothing. Confirming creates next-year enrollments (batch memberships copied), ledger rows and a draft invoice. No time limit on renewal. |
| Pause | After `year_end + grace` (default 90 days) a student with no non-lapsed ACTIVE enrollment is left out of newly generated tests, **including students listed by hand**. Nothing is deactivated. Confirming the renewal lifts it (not payment). Exempt flag per institute (Super Admin only). Enrollments with no academic profile are never paused. |
| Add to existing test | The **institute** (Provider/Branch Admin) may add a renewed student to an already generated test. Not Super/Platform Admin. Default window: until the exam window closes (**pending owner confirmation**). |
| Roles | Super Admin: everything, all-institutes overview. Platform Admin: per institute, issue invoices, record payments, request refunds, confirm renewals, no rate setting, no refund approval. Institute Admin: own institute, read, pay online, submit renewals. Branch Admin: read-only, institute-level invoices, per-student rows of own branch only. Teacher/Student: none. |
| Refund | Platform Admin requests, Super Admin approves (changed 2026-12-23: a Super Admin may approve their own request). Online payments refunded through Razorpay; offline or older than 6 months refunded manually with a recorded reference. |
| Online payment | Razorpay (test mode first). Server computes the amount. Webhook (HMAC-SHA256 over the raw body, event-id dedupe) is the source of truth. Offline recording stays. |

## Global Constraints

- Never commit, push or deploy unless the owner asks. **Every "stop for review" step replaces the usual commit step.** Never add Co-Authored-By or attribution lines.
- Run migrations only against a disposable database first (see `deploy/db/README.md`); never against shared databases without approval.
- Each service writes only the tables it owns (`institute_common/ownership.py`): new billing tables go in the `operations` set; enrollments are written only by the enrollment service.
- Never read or write the `student` schema or Student services' databases; the Student portal shows nothing about fees.
- Never print or commit secrets. Parse env files in Python, never `source` them. Razorpay keys come from environment only; a `rzp_live_` key is refused unless `PAYMENTS_LIVE=true`.
- Keep timestamps, IP audit fields, soft-delete and audit-log conventions. Money is `Decimal`, 2 places, `ROUND_HALF_UP`; Razorpay amounts are integer paise.
- Preserve API compatibility unless a task says otherwise; existing tests that encode old behaviour are updated in the task that changes it.
- Backend tests: `cd institute-backend/institute-integration-tests && pytest tests/<file> -q`. Frontend: `cd institute-frontend && npx vitest run <file>`, then `npm run lint` and `npx tsc -b`.
- After modifying code run `graphify update .`.

## Task rhythm (applies to every task)

1. Write the listed tests. 2. Run them, expect FAIL. 3. Implement the listed interfaces. 4. Run them, expect PASS, plus the neighbouring existing suite named in the task. 5. **Stop for review. Do not commit.**

## Review Focus

1. **Institute Admin edits their own pause settings.** They hold `settings.provider`, so the existing provider-settings endpoint would let them set `billing.pause_exempt` or a huge grace. Must return 403 (Task 3).
2. **Webhook anomalies:** the same event twice or concurrently, `order.paid` and `payment.captured` for one payment, captured before authorized, amount or currency different from the attempt, unknown order, invalid JSON with a bad signature. Exactly one payment record, never a state regression (Task 13).
3. **Double billing:** two workers or two clicks must not bill a student twice or create two drafts (Tasks 5, 8).
4. **Legacy enrollments with no academic profile:** not billed, not paused, listed as "incomplete" (Tasks 5, 10).
5. **Money edge cases:** two open online attempts on one invoice, an invoice that changes (credit, refund) between order and capture, over-payment, refund totals exceeding net paid (Tasks 12, 13, 14).

## File Structure

Create:
- `institute-backend/institute-common/institute_common/core/academic_year.py` - year label, year end, class promotion helpers (shared by ops and exam).
- `institute-backend/institute-common/institute_common/core/payments.py` - gateway protocol, Razorpay client, fake, signature check.
- `institute-backend/institute-common/institute_common/clients/enrollment_client.py` - ops to enrollment internal calls (same get/set pattern as `student_client.py`).
- `institute-backend/institute-operations-service/alembic/versions/0002_subscription_billing.py`, `0003_online_payments.py`.
- `institute-backend/institute-operations-service/inst_operations/services/` - `tax.py`, `student_billing.py`, `invoice_pdf.py`, `reminders.py`, `payments.py`, `reconcile.py`.
- `institute-backend/institute-operations-service/inst_operations/routes/` - `invoicing.py`, `renewals.py`, `payments.py`, `webhooks.py`, `refunds.py`, `student_fees.py`.
- `institute-backend/institute-operations-service/inst_operations/worker.py`.
- `institute-backend/institute-enrollment-service/inst_enrollment/services/renewals.py` (its route goes into the existing `routes/internal.py`).
- `institute-backend/institute-exam-service/inst_exam/services/renewal_pause.py`.
- `institute-frontend/src/pages/billing/` (+ `.test.tsx` beside each), `institute-frontend/src/services/razorpay.ts`.
- `scripts/sign_razorpay_webhook.py`, `docs/billing/RAZORPAY_SANDBOX.md`.

Modify: `institute_common/core/roles.py`, `core/email.py`, `models/ops.py`, `ownership.py`, `config.py`, `inst_operations/routes/ops.py`, `inst_exam/services/exam_generation.py`, `docker-compose.yml`, `deploy/tunnel/edge.conf.template`, `institute-frontend/src/auth/nav.ts`, `src/pages/OpsPages.tsx`, `src/pages/DashboardPage.tsx`, `scripts/check-no-secrets.sh`, docs listed in Task 21.

---

## Phase 1 - Foundations (no money moves)

### Task 1: Permissions and billing read scope

**Files:** Modify `core/roles.py`, `inst_operations/routes/ops.py` (the three `billing.read` checks and `_invoice`), `institute-integration-tests/tests/test_security_extra.py` (permission lists). Test: `tests/test_billing_access.py`.

**Interfaces:**
- Produces: permissions `billing.pay`, `billing.refund_request`, `billing.renewal_request`, `billing.renewal_confirm`, `billing.overview`; `may_read_billing(p: Principal, provider_id: UUID) -> bool` (true for a global role holding `billing.read`, or any PROVIDER_ADMIN/BRANCH_ADMIN assignment in that provider holding it).
- Grants: SUPER_ADMIN all. ADMIN: `billing.read`, `billing.routine`, `billing.refund_request`, `billing.renewal_confirm` (not `billing.overview`, `billing.refund`, `billing.adjust`). PROVIDER_ADMIN: `billing.read`, `billing.pay`, `billing.renewal_request`. BRANCH_ADMIN: `billing.read` only.

- [ ] Tests: `test_branch_admin_reads_own_institute_billing_not_others`, `test_branch_admin_cannot_pay_record_or_issue` (403), `test_provider_admin_read_scope_unchanged`, `test_platform_admin_records_payment_but_cannot_refund_or_adjust`, `test_teacher_has_no_billing_access`.
- [ ] Implement; the existing `can()` denies a Branch Admin when no `branch_id` is passed, so `may_read_billing` must not go through `can()` for branch assignments.
- [ ] Run `tests/test_billing_access.py tests/test_ops.py tests/test_security_extra.py`.

### Task 2: Schema for subscriptions, ledger, profiles, renewals (migration 0002)

**Files:** Modify `models/ops.py`, `ownership.py`; Create `alembic/versions/0002_subscription_billing.py`. Test: `tests/test_billing_schema.py`.

**Interfaces (produced):**
- `subscription_plans.pricing_model` ('FLAT' default, 'PER_STUDENT_YEAR'); `provider_subscriptions.academic_year String(9)` and `unit_price Numeric(12,2)` (nullable for old flat rows).
- `billing_issuer_profile` (single row): legal_name, gstin, address, state_code, sac_code, bank_account_name, bank_account_number, bank_ifsc, email, updated_by, updated_at.
- `provider_billing_profiles` (PK provider_id): legal_name, gstin (nullable), billing_address, state_code, invoice_email (nullable), updated_by, updated_at.
- `student_billing_records` (record_id, provider_id, student_id String(20), academic_year, subscription_id, first_enrolled_at, invoice_id nullable, created_at; **unique (provider_id, student_id, academic_year)**).
- `invoices` new columns: academic_year, quantity, unit_price, taxable_amount, tax_rate, cgst_amount, sgst_amount, igst_amount, issued_at, supplier_snapshot JSON, recipient_snapshot JSON; status check gains `'DRAFT'`; a draft's `invoice_number` is `DRAFT-<8 hex>` and is replaced at issue.
- `renewal_requests` (request_id, provider_id, from_year, to_year, status PENDING|CONFIRMED|REJECTED, requested_by, decided_by, decided_at, note, invoice_id) and `renewal_request_items` (item_id, request_id, student_id, from_class, to_class, status).
- All new tables added to the `operations` set in `ownership.py`.

- [ ] Tests: `test_ledger_unique_per_student_provider_year`, `test_draft_status_accepted_and_old_statuses_still_valid`, `test_new_tables_are_owned_by_operations`, `test_migration_is_additive` (existing invoice rows survive; run on a disposable database).
- [ ] Implement the migration additive and guarded like `institute-enrollment-service/alembic/versions/0004_enrollment_academics.py`; forward-only.
- [ ] Disposable-database run: create a throwaway database, `alembic upgrade head` for the operations service, verify, drop it.

### Task 3: Academic-year helpers and billing settings guard

**Files:** Create `core/academic_year.py`; Modify `inst_operations/routes/ops.py` (`SETTING_KEYS`, `_put_setting`, `put_provider_settings`). Tests: `tests/test_academic_year.py`, `tests/test_billing_settings.py`.

**Interfaces (produced):**
- `year_end_date(label: str, mm_dd: str = "03-31") -> date` ("2026-2027" gives 2027-03-31), `next_year(label: str) -> str`, `pause_date(label: str, mm_dd: str, grace_days: int) -> date`, `next_class(code: str) -> tuple[str, bool]` returning (target class, default ticked): 6TH..10TH to next ticked, 11TH to 12TH ticked, 12TH to DROPPER unticked, DROPPER to DROPPER unticked, OTHER to OTHER unticked.
- Settings keys: `billing.academic_year_end` ("MM-DD", a real date), `billing.pause_grace_days` (int 0..730, default 90), `billing.pause_exempt` (bool, reason required), `billing.gst_rate` (platform scope, decimal string, no default).
- Who may write: year end by Super or Platform Admin; grace, exempt and GST rate by Super Admin only. Provider and Branch Admins get 403 even though they hold `settings.provider`.

- [ ] Tests: `test_year_end_for_label`, `test_leap_day_year_end_29_feb_rejected_or_clamped_documented`, `test_next_class_defaults`, `test_pause_date_adds_grace`, `test_provider_admin_cannot_set_billing_keys` (403, audit DENIED), `test_super_admin_sets_exempt_with_reason_audited`, `test_year_end_rejects_02_30` (422), `test_defaults_when_unset`.
- [ ] Implement; read defaults through one function `get_billing_settings(db, provider_id) -> BillingSettings` (dataclass) reused by Tasks 9 and 10.

---

## Phase 2 - Pricing and invoicing

### Task 4: Per-institute subscription with frozen rate

**Files:** Modify `inst_operations/routes/ops.py` (`assign_subscription`, `get_subscription`). Test: `tests/test_billing_subscription.py`.

**Interfaces:** `POST /providers/{id}/subscription` body gains `academic_year` and `unit_price` (defaults to the plan's price); **Super Admin only** (Platform Admin gets 403). Assigning ends an older ACTIVE subscription **of the same academic year only**, so next year's subscription can exist while this year's is active. `GET` returns `academic_year`, `unit_price`.

- [ ] Tests: `test_rate_is_frozen_when_plan_price_changes`, `test_platform_admin_cannot_set_rate`, `test_next_year_subscription_does_not_end_current_year`, `test_rate_varies_per_institute`.
- [ ] Run with `tests/test_ops.py::test_plans_and_subscription` (update it: it currently uses ADMIN to assign).

### Task 5: Student ledger, tax and draft-invoice worker

**Files:** Create `services/tax.py`, `services/student_billing.py`, `worker.py`; Modify `docker-compose.yml` (service `institute-operations-worker`, copy the `institute-exam-worker` block: `while true; python -m inst_operations.worker run-once; sleep 300`). Test: `tests/test_student_billing.py`.

**Interfaces:**
- `compute_tax(taxable: Decimal, rate_percent: Decimal, supplier_state: str, recipient_state: str) -> TaxBreakup` (cgst, sgst, igst, total_tax). Same state: CGST and SGST each `rate/2` of taxable, rounded separately; different: IGST.
- `sync_ledger(db, subscription) -> LedgerResult(added: int, incomplete_enrollments: int)`; `draft_invoice(db, subscription, *, today: date) -> Invoice | None` (None when nothing unbilled); `run_once(db) -> dict`.
- Reads enrollments and academic profiles read-only; takes a row lock on the subscription so concurrent runs serialize.

- [ ] Tests: `test_distinct_students_counted_once_across_branches_and_transfer`, `test_student_in_two_institutes_billed_by_each`, `test_second_run_adds_only_new_students` (400 then 50 at 800.00 gives taxable 320000.00 then 40000.00), `test_enrollment_without_profile_reported_not_billed`, `test_inactive_enrollment_in_year_still_billed_once`, `test_two_concurrent_runs_create_one_draft`, `test_no_draft_when_nothing_unbilled`, `test_tax_same_state_splits_cgst_sgst` (rate passed in by the test, 800.00 at 18 gives 72.00 + 72.00), `test_tax_other_state_igst_144_00`, `test_tax_rounds_half_up`.
- [ ] Implement; the draft `amount` is taxable plus tax; without the `billing.gst_rate` setting the draft is still created with zero tax and flagged, but issuing is blocked (Task 6).

### Task 6: Issue invoices, profiles, PDF, email

**Files:** Create `routes/invoicing.py`, `services/invoice_pdf.py`; Modify `core/email.py` (`Mail` gains `attachments: tuple[tuple[str, bytes, str], ...] = ()`; every sender class in that file accepts it, confirm which exist at execution). Test: `tests/test_invoicing.py`.

**Interfaces:**
- `PUT/GET /billing/issuer-profile` (Super Admin), `PUT/GET /providers/{id}/billing-profile` (Super or Platform Admin), `POST /invoices/{id}/issue` (`billing.routine`), `DELETE /invoices/{id}` (DRAFT only), `GET /invoices/{id}/pdf` (`may_read_billing`).
- `render_invoice_pdf(view: dict) -> bytes`.
- Issue: 409 `BILLING_PROFILE_INCOMPLETE` listing missing fields (issuer profile, institute state and address, GST rate); allocates the number inside the same transaction; sets `issued_at`, `due_on = issue date + 15 days`, snapshots both profiles; emails the PDF to the institute's Provider Admins (and `invoice_email`) through `notify.deliver` with dedupe key `invoice-issued:<id>`.

- [ ] Tests: `test_issue_blocked_until_profiles_complete`, `test_numbers_consecutive_per_financial_year` (31 March stays in the old series, 1 April starts `2627` at 00001), `test_number_at_most_16_characters`, `test_snapshot_frozen_after_profile_edit`, `test_issued_invoice_cannot_be_deleted`, `test_due_date_is_15_days_after_issue`, `test_email_sent_once_with_pdf_attachment`, `test_pdf_scoped_by_may_read_billing`, `test_pdf_is_valid_pdf_bytes`.
- [ ] Flag in the final report: number format, tax fields and credit-note handling need the accountant's confirmation.

### Task 7: Payment reminders

**Files:** Create `services/reminders.py` (+ call from `worker.run_once`). Test: `tests/test_billing_reminders.py`.

**Interfaces:** `send_due_reminders(db, today: date) -> int` sends at offsets -3, 0, +7, +15 days from `due_on` for ISSUED and PARTIALLY_PAID invoices; dedupe key `inv-reminder:<invoice_id>:<offset>`; recipients are the institute's Provider Admins.

- [ ] Tests: `test_each_offset_sent_once`, `test_paid_invoice_gets_no_reminder`, `test_rerun_same_day_sends_zero`, `test_void_invoice_gets_no_reminder`.

---

## Phase 3 - Renewal

### Task 8: Renewal requests, queue, confirmation

**Files:** Create `inst_enrollment/services/renewals.py`, `institute_common/clients/enrollment_client.py`, `inst_operations/routes/renewals.py`; Modify `inst_enrollment/routes/internal.py`, `inst_operations/main.py` (register the new routers). Test: `tests/test_renewals.py`.

**Interfaces:**
- Enrollment service, service-key only: `POST /internal/v1/renewals` added to the existing `inst_enrollment/routes/internal.py` (prefix `/internal/v1`, protected by `require_internal_key`, never proxied by the gateway), with the logic in a new `inst_enrollment/services/renewals.py` function `renew_students(db, *, provider_id: UUID, to_year: str, actor: UUID, items: list[RenewItem]) -> dict[str, str]`. Body `{provider_id, to_year, actor_staff_id, items: [{student_id, class_level}]}`. It creates the new enrollment through the existing `create_enrollment`, copies the batch memberships and subject choices of the student's latest enrollment, marks the old enrollment INACTIVE with history event `RENEWED_OUT` (new one `RENEWED_IN`, same pattern as transfers), commits, then calls `request_sync()` (as the transfer approval does) so the Student database receives the new enrollments, and returns `{student_id: enrollment_id}`. Idempotent: a student who already has an ACTIVE enrollment for `to_year` is skipped.
- Ops: `GET /providers/{id}/renewals/candidates?academic_year=` (students whose latest enrollment year equals it and have none for the next year, with `to_class` and `default_selected` from `next_class`); `POST /providers/{id}/renewal-requests` (`billing.renewal_request`; a student may be in one PENDING request only); `GET /renewal-requests?status=&provider_id=` (staff queue; an Institute Admin sees their own); `POST /renewal-requests/{id}/confirm` (`billing.renewal_confirm`, optional adjustments `[{item_id, remove?, to_class?}]`); `POST /renewal-requests/{id}/reject` (note required).
- Confirm order: enrollment call, then ledger rows for `to_year`, then a DRAFT invoice for them (Task 5), then status CONFIRMED. If the enrollment call fails the request stays PENDING (502, safe to retry). 409 `NO_SUBSCRIPTION_FOR_YEAR` unless a subscription for `to_year` exists; only Super Admin may create it inline.

- [ ] Tests: `test_candidates_exclude_already_renewed`, `test_default_ticks_11th_yes_12th_no`, `test_provider_admin_submits_branch_admin_and_teacher_403`, `test_submit_changes_nothing` (no enrollment, no unpause, no invoice), `test_staff_confirm_creates_enrollments_ledger_and_draft`, `test_provider_admin_cannot_confirm`, `test_confirm_twice_creates_one_invoice`, `test_enrollment_service_failure_leaves_request_pending`, `test_batches_and_subjects_copied`, `test_old_enrollment_history_intact_and_inactive`, `test_student_in_two_pending_requests_rejected`.
- [ ] Add `test_renewal_triggers_reference_sync` (the sync is requested once after commit).
- [ ] Run with the enrollment suites (`tests/test_academics_enrollment.py`, `tests/test_subject_enrollment.py`).

### Task 9: Dashboard renewal banner data and reminders

**Files:** Modify `inst_operations/routes/ops.py` (`dashboard`), `services/reminders.py`. Test: `tests/test_renewal_dashboard.py`.

**Interfaces:** `/dashboard` for PROVIDER_ADMIN gains `renewal: {academic_year, next_year, year_end, days_to_year_end, pause_date, candidates, has_pending_request, paused_count}`, present from 60 days before year end and **with no end date**, only while `candidates > 0`. BRANCH_ADMIN gets the same limited to their branches, read-only. Global roles gain `renewal_requests_pending` and a list of the five institutes with most unrenewed students. `send_renewal_reminders(db, today) -> int` at 60, 30, 14, 7 days before year end and 30, 14, 7, 1 days before the pause date; dedupe key `renewal:<provider>:<year>:<offset>`.

- [ ] Tests: `test_absent_61_days_before`, `test_present_60_days_before`, `test_still_present_200_days_after_year_end`, `test_teacher_gets_no_renewal_block`, `test_global_role_sees_queue_count`, `test_each_reminder_offset_once`.

---

## Phase 4 - Pause and add-to-test

### Task 10: Pause rule in test audiences

**Files:** Create `inst_exam/services/renewal_pause.py`; Modify `inst_exam/services/exam_generation.py` (`resolve_audience`, all four branches including STUDENTS; the Global Test path in `global_layout.py` goes through it). Test: `tests/test_renewal_pause.py`.

**Interfaces:** `paused_student_ids(db, provider_id: UUID, student_ids: Collection[str], *, today: date | None = None) -> set[str]`. A student is paused iff the institute is not exempt and every ACTIVE enrollment that has a profile satisfies `today > pause_date(year, year_end, grace)`; a student with no profiled ACTIVE enrollment is not paused. One batched query for any number of students. `resolve_audience` removes paused ids and increments `report["excluded_not_renewed"]` when `report` is given.

- [ ] Tests: `test_not_paused_on_pause_date`, `test_paused_day_after`, `test_listed_students_also_paused`, `test_confirmed_renewal_unpauses_next_generation`, `test_exempt_institute_never_paused`, `test_enrollment_without_profile_not_paused`, `test_global_test_audience_excludes_paused`, `test_preview_and_generation_agree`, `test_already_generated_exam_unchanged`, `test_report_counts_not_renewed`, `test_query_count_independent_of_audience_size`.
- [ ] Run the existing audience and class-level suites (`tests/test_class_level.py` and the exam generation tests).

### Task 11: Add a student to an existing test

**Files:** Modify `inst_exam/routes/exams.py`, `inst_exam/services/assignment_sync.py` or the outbox (decided by the spike). Test: `tests/test_exam_add_student.py`.

- [ ] **Spike first (read-only):** read how generation creates `StudentExamAssignment` and the outbox rows, and how the Student test service accepts an assignment for a test that is already open. If it cannot accept a late assignment, stop and report before writing code.
- Interface: `POST /exams/{exam_id}/assignments` body `{student_id, reason}`, permission `exam.generate` scoped to the exam's branch (Provider/Branch Admin; not Teacher, Super or Platform Admin by default permissions). Rules: exam not cancelled; `now < exam end_at` (**default pending confirmation**); active enrollment at the exam's institute; not paused (Task 10); not already assigned (409 `ALREADY_ASSIGNED`); class and subject filters not applied; audit with reason; delivery through the existing outbox.
- [ ] Tests: `test_branch_admin_adds_renewed_student`, `test_paused_student_refused`, `test_after_window_closed_refused`, `test_duplicate_409`, `test_other_branch_403`, `test_teacher_403`, `test_assignment_delivered_through_outbox`.

---

## Phase 5 - Online payment and refunds

### Task 12: Payment schema (migration 0003) and gateway layer

**Files:** Modify `models/ops.py`, `ownership.py`, `config.py`; Create `alembic/versions/0003_online_payments.py`, `core/payments.py`. Test: `tests/test_payment_gateway.py`.

**Interfaces:**
- Tables: `payment_attempts` (attempt_id, invoice_id, gateway, gateway_order_id unique, amount, currency, status CREATED|PAID|FAILED|EXPIRED, created_by, created_at, updated_at; **partial unique index on invoice_id where status = 'CREATED'**), `payment_events` (event_id String primary key = Razorpay `x-razorpay-event-id`, event_type, received_at, outcome), `refund_requests` (request_id, invoice_id, payment_id nullable, amount, reason, mode ONLINE|MANUAL, status PENDING|APPROVED|REJECTED|PROCESSING|PROCESSED|FAILED, requested_by, decided_by, decided_at, decision_note, gateway_refund_id, manual_reference, created_at); `payment_records` gains `attempt_id`, `gateway_payment_id` (unique, nullable).
- `PaymentGateway` protocol: `create_order(amount: Decimal, receipt: str, notes: dict) -> GatewayOrder`, `fetch_order_payments(order_id: str) -> list[GatewayPayment]`, `refund(payment_id: str, amount: Decimal, idempotency_key: str) -> GatewayRefund`; `RazorpayGateway`, `FakeGateway`, `get_gateway()/set_gateway()` (same pattern as `get_sender`), `to_paise(amount: Decimal) -> int`, `verify_webhook_signature(raw: bytes, header: str | None, secret: str) -> bool` (`hmac.compare_digest`, false when header or secret missing).
- Config: `razorpay_key_id`, `razorpay_key_secret`, `razorpay_webhook_secret`, `payments_live`; online payment is disabled (503 `ONLINE_PAYMENT_DISABLED`) when unset; a `rzp_live_` key without `payments_live` raises at startup.

- [ ] Tests: `test_signature_valid`, `test_signature_wrong_secret`, `test_signature_missing_header`, `test_one_byte_change_fails`, `test_reserialised_json_fails`, `test_to_paise_exact` (944.00 gives 94400, 0.01 gives 1, 799.995 rejected as more than 2 places), `test_live_key_refused_without_flag`, `test_one_open_attempt_per_invoice_enforced_by_db`.
- [ ] Disposable-database migration run as in Task 2.

### Task 13: Pay now and the webhook

**Files:** Create `routes/payments.py`, `routes/webhooks.py`, `services/payments.py`, `services/reconcile.py`; Modify `inst_operations/routes/ops.py` (`record_payment` calls the shared core), `deploy/tunnel/edge.conf.template`, `deploy/tunnel/verify-edge.sh`. Test: `tests/test_online_payment.py`.

**Interfaces:**
- `apply_payment(db, inv: Invoice, *, amount: Decimal, method: str, reference: str, idempotency_key: str, actor: UUID | None, attempt: PaymentAttempt | None = None, gateway_payment_id: str | None = None, allow_overpay: bool = False) -> PaymentRecord` extracted from `record_payment`; the offline route behaves exactly as before.
- `POST /invoices/{id}/pay-online` (`billing.pay`, scoped; `Idempotency-Key` required; body forbids extra fields, so a client cannot send an amount) returns `{attempt_id, order_id, key_id, amount, currency}` for the **current balance**; a second click while an attempt is open returns the same attempt; rate limit 10 per 15 minutes per staff; ISSUED or PARTIALLY_PAID invoices with balance above zero only. `GET /invoices/{id}/payment-attempts`.
- `POST /api/v1/payments/razorpay/webhook`: no session, no CSRF, no origin check. Order: read the raw body (cap 64 KB, 413), verify the signature **before** parsing (400 `INVALID_SIGNATURE`, audited with IP), require `x-razorpay-event-id`, insert `payment_events` first (a duplicate returns 200 without work). Handled: `payment.captured` and `order.paid` (apply once via `gateway_payment_id`), `payment.failed`, `refund.processed`, `refund.failed` (Task 14); everything else 200. The attempt is found by order id and **amount and currency must equal the attempt**, otherwise outcome `MISMATCH`, audit DENIED, no payment. Over-payment is recorded with `allow_overpay=True` and flagged to Super Admin for refund. Never drop captured money.
- `reconcile_attempts(db, now) -> int` (worker): attempts CREATED for more than 30 minutes are checked with `fetch_order_payments` and applied through the same path; CREATED for more than 24 hours with no payment become EXPIRED.
- Edge: a dedicated `location = /institute/webhooks/razorpay` (POST only, 64 KB, rate-limited, no edge key; the signature is its authentication), optional `allow` block for Razorpay's published webhook IPs (fetch the current list from Razorpay's page at deploy time because their pages disagree). Run `scripts/gen_gateway_conf.py --check`.

- [ ] Tests (FakeGateway plus a signing helper): `test_amount_never_taken_from_client` (422), `test_branch_admin_403`, `test_other_institute_invoice_404`, `test_second_click_reuses_open_attempt`, `test_paid_invoice_409`, `test_disabled_without_keys_503`, `test_signed_capture_records_one_payment`, `test_forged_signature_400_no_payment`, `test_altered_body_400`, `test_same_event_id_twice_one_payment`, `test_concurrent_duplicate_webhooks_one_payment`, `test_captured_and_order_paid_one_payment`, `test_captured_before_authorized_ok`, `test_failed_then_captured_sequence`, `test_amount_mismatch_flagged_no_payment`, `test_unknown_order_200_no_payment`, `test_oversize_body_413`, `test_bad_json_with_bad_signature_is_400_not_500`, `test_webhook_needs_no_session_or_csrf`, `test_overpayment_recorded_and_flagged`, `test_reconcile_applies_missed_webhook`, `test_offline_record_payment_unchanged`.

### Task 14: Refund approval flow

**Files:** Create `routes/refunds.py`; Modify `ops.py` (`create_adjustment`: REFUND kind removed, CREDIT and WRITE_OFF stay Super Admin), `routes/webhooks.py`. Tests: `tests/test_refunds.py`, update `tests/test_ops.py::test_billing_flow_and_permission_split`.

**Interfaces:** `POST /invoices/{id}/refund-requests` (`billing.refund_request`; amount no more than net paid minus open requests; reason required), `GET /refund-requests`, `POST /refund-requests/{id}/approve` and `/reject` (`billing.refund`, Super Admin; **approver must differ from requester**, 403 `SELF_APPROVAL`), `POST /refund-requests/{id}/manual-complete` (Super Admin, reference required). Approve: an ONLINE payment no older than 180 days is refunded through `gateway.refund(..., idempotency_key=request_id)` (status PROCESSING, webhook `refund.processed` creates the `BillingAdjustment(kind='REFUND')` once and sets PROCESSED; `refund.failed` sets FAILED and notifies); anything else becomes MANUAL until `manual-complete`.

- [ ] Tests: `test_self_approval_blocked`, `test_platform_admin_cannot_approve`, `test_super_admin_approves_others_request`, `test_amount_above_net_paid_409`, `test_two_requests_together_above_net_paid_409`, `test_double_approve_one_gateway_call`, `test_processed_webhook_adjusts_balance_once`, `test_failed_webhook_leaves_invoice_unchanged`, `test_old_or_offline_payment_goes_manual`, `test_provider_and_branch_admin_403`.

---

## Phase 6 - Per-student record and UI

### Task 15: Per-student fee records

**Files:** Create `routes/student_fees.py`. Test: `tests/test_student_fees.py`.

**Interfaces:** `GET /providers/{id}/student-fees?academic_year=&branch_id=&status=&q=&page=&page_size=` rows `{student_id, name, class_level, branch_id, academic_year, fee, invoice_number, status: AWAITING_PAYMENT|PAID|NOT_INVOICED, paid_on, payment_method, payment_reference}`; `GET /students/{student_id}/fees`; `GET /students/{student_id}/fees/{academic_year}/receipt.pdf` (PAID only); `GET /providers/{id}/billing/incomplete-enrollments` (global roles and Provider Admin: enrollments with no academic profile, which are neither billed nor paused, so staff can fix them). Allocation: within an invoice students are ordered by `(first_enrolled_at, student_id)`; each student's gross is `amount / quantity` rounded to 2 places with the last student absorbing the remainder; a student is PAID only when the cumulative gross up to them is covered by the net paid. Scope: global roles and Provider Admin see all institute students (global roles any institute), Branch Admin only students with an ACTIVE enrollment in their branches (use `scope_branch_ids`), Teacher 403. Names via `get_student_client().get_many`, degrading to IDs when the Student service is down.

- [ ] Tests: `test_allocation_order_and_boundary` (3 students, paid 2 x gross: two PAID, one AWAITING), `test_rounding_remainder_on_last_student`, `test_branch_admin_sees_only_own_branch`, `test_other_institute_404`, `test_names_degrade_when_student_service_down`, `test_receipt_only_for_paid`, `test_credit_adjustment_reduces_paid_coverage`.

### Task 16: Frontend - billing shell, invoices, settings, student fees

**Files:** Create `institute-frontend/src/pages/billing/` with `BillingPage.tsx` (tab shell, replaces the one in `OpsPages.tsx`), `Overview.tsx` (Super Admin all-institutes table; needs `GET /billing/overview`, `billing.overview`, grouped queries, added to `routes/invoicing.py`), `Invoices.tsx`, `StudentFees.tsx`, `BillingSettings.tsx` (issuer profile, institute profile, rate, year end, grace, exempt); Modify `src/auth/nav.ts` (Billing for Branch Admin), `src/App.tsx`.

- [ ] Tests (vitest): `shows all-institutes tab only to Super Admin`, `branch admin sees no pay, issue or refund controls`, `institute selector hidden for institute admin`, `issue button disabled with missing-fields list`, `student fees table shows status and reference`, `pdf link present for issued invoice`.
- [ ] Run `npm run lint`, `npx tsc -b`, the new tests, and `src/components/AppShell.test.tsx` (nav list).

### Task 17: Frontend - renewals, banner, pause visibility, add-to-test

**Files:** Create `src/pages/billing/Renewals.tsx`; Modify `src/pages/DashboardPage.tsx` (banner: `Alert kind="warn"` "Do you want to continue your students for <next_year>?" with a link; shown while `renewal` is present), the test-creation preview (show "N not renewed - paused"), the test detail page (Add student button for Provider/Branch Admin, Task 11).

- [ ] Tests: `institute admin sees default ticks 11th yes 12th no`, `submit sends only ticked students`, `branch admin sees list read-only`, `staff queue confirm and reject`, `banner shows after year end with no end date`, `preview shows not-renewed count`, `add student button hidden for teacher`.

### Task 18: Frontend - pay online and refunds

**Files:** Create `src/services/razorpay.ts` (`openCheckout(order: {order_id, key_id, amount, currency}, onClosed: () => void)` loads `https://checkout.razorpay.com/v1/checkout.js` on demand), `src/pages/billing/PayOnline.tsx`, `Refunds.tsx`; Modify `institute-frontend/scripts/render-nginx-conf.mjs` (it fills the `__CSP__` placeholder in `institute-frontend/nginx.conf` at build time): allow `https://checkout.razorpay.com` for scripts and frames and `https://api.razorpay.com` for connections; keep every other directive unchanged and add a test beside the script if one exists.

- [ ] Tests: `pay now calls pay-online with idempotency key and no amount`, `after checkout shows confirming and polls payment status, never marks paid itself`, `pay button hidden for branch admin`, `refund request form shows for platform admin`, `approve disabled for the requester`, `super admin approves`.

---

## Phase 7 - Security, sandbox, docs

### Task 19: Security test suite and sandbox tooling

**Files:** Create `tests/test_payment_security.py`, `scripts/sign_razorpay_webhook.py` (reads the body from a file and the secret from an environment variable, prints only the signature), `docs/billing/RAZORPAY_SANDBOX.md`; Modify `scripts/check-no-secrets.sh` (patterns for `rzp_live_`, `rzp_test_` key shapes and webhook secrets), the env example files (placeholders only).

- [ ] Tests: `test_invoice_attempt_refund_idor_across_institutes` (404), `test_pay_online_rate_limited`, `test_logs_contain_no_secret_or_signature` (caplog), `test_pdf_and_fee_endpoints_scoped`, `test_webhook_secret_rotation_old_secret_still_verifies_retries` (config allows a second, previous secret), `test_secrets_check_flags_razorpay_keys`.
- [ ] Runbook content: test-mode keys, public tunnel to the webhook path only, webhook secret different from the key secret, events to subscribe, test instruments (`success@razorpay`, `failure@razorpay`, netbanking mock page, cards from Razorpay's test-card page), end-to-end walk-through, reconciliation check.
- [ ] Non-code gate before any live key: dependency audit (`pip-audit` already in CI), a web-app scan on a staging copy, an independent penetration test, key and webhook-secret rotation drill, monitoring alerts for failed signatures, `MISMATCH` events and over-payments.

### Task 20: Documentation and tracker

**Files:** Modify `docs/institute-portal/MICROSERVICES.md` (operations tables and routes, enrollment internal route, ops worker), `docs/institute-portal/README.md` (endpoint list), `docs/production-readiness/MASTER_TRACKER.md`.

- [ ] Final verification: all new test files, `tests/test_ops.py`, enrollment and exam suites, `npm run lint`, `npx tsc -b`, `npm test`, `scripts/gen_gateway_conf.py --check`; report exactly what passed, failed or was skipped. Run `graphify update .`.

---

## Deferred (not in this plan; decisions or accountant input needed first)

- Overdue enforcement (blocking new enrollments and new test scheduling after the due date plus grace). Recommended, not yet confirmed.
- GST credit notes for refunds, e-invoice reference numbers (only if turnover crosses the threshold your accountant names), late fee.
- Live Razorpay activation (KYC), Smart Collect bank-transfer collection for large invoices.
- Any fee display in the Student portal.

## Open items that affect tasks

| Item | Affects | Default used meanwhile |
|---|---|---|
| Issuing legal entity (GSTIN, address, service code, bank details) | Task 6 issue gate | Issue blocked until filled |
| GST rate, invoice number format, field list | Tasks 5, 6 | Rate setting required; format `INV-2627-00001` |
| Add-to-test window | Task 11 | Until the exam window closes |
| Platform Admin scope (per institute vs platform-wide) | Task 1 | Per institute, no overview |
| Overdue enforcement | Deferred | Reminders only |

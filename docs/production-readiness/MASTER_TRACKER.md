# Master tracker — both portals

Resume point for any session. Working repo: `~/Student-Portal-Review/Student-Portal` (the original `~/Student-Portal` is never touched).
Nothing is committed or pushed without explicit authorization. Secrets live only in git-ignored env files.

## Verified facts (2026-10-16)

* Neon (read-only inspection, credentials never printed):
  * `student-backend/student-authentication-service/.env` → Neon branch **subodh_dev** (20 Student tables only).
  * `deploy/institute/institute.env` → Neon branch **institute_portal_test** (77 tables: Institute tables plus a
    stale copy of the Student tables taken when the branch was created).
  * Same role/database name on both; server TimeZone = GMT.
* `subodh_dev` FKs: `tests.provider_id → providers`, `tests.branch_id → branches`, `enrollments.student_id → students`, … so any exam the
  Institute publishes needs its provider/branch to exist on the Student side.
* `institute_portal_test`: `enrollments.student_id → students` FK points at the stale copy → enrolling a newly created student fails.
* Student lookup 503 root causes: `STUDENT_SERVICE_API_KEY` empty in the Institute env (→ `UnconfiguredStudentClient`), and
  `INSTITUTE_SERVICE_API_KEYS` empty in the Student auth service (→ internal API answers 404).
* 313 files show a WSL mode change only; 21 files carry real pre-existing edits; 36 untracked paths (whole Institute Portal). Preserve all.

## Integration design (decided)

* Institute DB is the source of truth for providers, branches, batches, enrollments, enrollment_batches.
* Student side keeps a **read projection** of those rows in `subodh_dev`, written only through an authenticated
  Student-enrollment-service internal API (`/internal/v1/reference/*`) by an Institute reconciliation job (idempotent upserts,
  replace-set for batch membership). Existing Student queries (eligibility, My Institutes, results) keep working; FKs stay valid.
* Student identities stay in `subodh_dev` (auth service internal API). The Institute stores only `student_id`.
* Exams are delivered to the Student test service with explicit STUDENT audiences (eligibility computed by the Institute).

## Checklist

Status: [ ] todo · [~] in progress · [x] done (verified) · [!] blocked

### A. Configuration / infra
- [x] Service keys generated and wired (Institute⇄Student, Institute internal), env files git-ignored (`*.env`)
- [x] All Student services pointed at subodh_dev; all Institute services at institute_portal_test
- [x] docker-compose: build sections + healthchecks for Student services
### B. Data separation
- [x] Institute migration: drop `enrollments.student_id → students` FK (tested on disposable PG first)
- [x] Reference projection sync Institute → Student (7 unit + 3 PostgreSQL tests, live-verified)
### C. Student exam lifecycle
- [x] Attempt start enforces availability window; resume keeps full duration
- [x] Server-side expiry + automatic evaluation (no client dependency)
- [x] Answer review gating, ranking authorization
### D. Institute workflows (E2E on the live stack)
- [x] Lookup + enrollment end to end
- [x] Paper upload/extraction/preview/validation/approval: CSV, XLSX (embedded pictures), ZIP (CSV + pictures), DOCX (table or numbered), text PDF; no OCR (removed 2026-11-16)
- [x] Exam plans, generation, scheduling, publication, missing-paper notifications (teacher + provider admin notified, live)
- [x] Composite tests (A+B live-verified; A+B+C in suite; response deadline + EXPIRED state added)
- [x] Role-specific pages / permissions (Super Admin, Provider Admin, Teacher: API scoping in E2E, nav + pages in Chromium)
### E. Frontends
- [x] Student portal: real data (Performance page rewritten), provider filter, empty states, review gating UI
- [x] Institute portal: 48-page browser walkthrough clean; Super Admin scope selector fixed; enrollment Manage dialog added
### F. Tests
- [x] All suites run: Institute 274 (SQLite) / 277 (PostgreSQL 18), legacy monolith 207, Student services 88, OCR 4 (in image)
### G. Running deliverable
- [ ] Both portals up at :8081 / :8080, all services healthy, verified flows

## Log
* 2026-10-16: inspection complete; design above recorded.
* 2026-10-16: migrations applied (tested on disposable PG18 copies first): subodh_dev auth → 562cc1f6c4b7 (password reset table; broken
  UUID/VARCHAR migrations repaired), result → b2d4e1a9c7f3 (result_history); institute_portal_test enrollment → 0002 (student FK dropped).
* 2026-10-16: full stack up via docker compose; `scripts/e2e/platform_e2e.py STF000003 <pw>` → 66/66 (QA super admin STF000003 created
  for verification; password in the session scratchpad only).
* 2026-10-16: security fixes: student session could add itself to any test audience (now service-key only); ranking leaked other tests'
  leaderboards; profile email change needed no password; destructive password-reset test ran against the configured (Neon) DB.
* 2026-10-16: gateway resolves upstreams at request time (survives container recreation); Student images pinned + non-root.
* 2026-10-16: institute_portal_test exam chain → 0003_exam_composite_expiry (additive).
* 2026-11-06: platform improvements. Batch view/edit/deactivate/reactivate and bulk add of enrolled students; paper files only from APPROVED onwards
  (also `/uploads/{id}/file`), ZIP downloads removed; All Branches on the Papers list;
  18 query-justified indexes. Additive migrations applied to institute_portal_test and subodh_dev after a disposable PostgreSQL run. Decisions: Delete means INACTIVE, nothing
  is physically removed; the Stage 2 load-test databases were not touched.
* 2026-11-16: decision: OCR and picture/handwriting/formula/diagram recognition discontinued. Question and option pictures are stored and
  shown exactly as uploaded. Backup first (`~/backups/recognition-removal-20261116/`, restore-tested). Switched off by configuration only:
  paper service `OCR_ENGINE=""`, `RECOGNITION_RECOGNIZERS=[]`; `institute-recognition-worker` stopped (container, image, weights volume and
  rollback tags kept) and behind the compose profile `recognition`. No code, migration or database change; the recognition tables stay dormant.
* 2026-11-16: recognition code removed (OCR, picture recognisers, job queue, worker, photo papers; text notation engine kept). Rebuilt and
  recreated only institute-paper-service, institute-gateway and institute-portal-frontend (rollback tags `:pre-recognition-removal-20261116`);
  no migration, no Neon change. Verified: Institute suite 2,076 passed; disposable E2E XLSX pictures 28/28, ZIP pictures 27/27, pipeline 28/28;
  Global Test browser journey 20 + 12 + 53 checks.
* 2026-12-16: decision: production uses ONE PostgreSQL database with two schemas (`student`, `institute`) and four roles; development stays on the two Neon
  branches for now. Done and verified on disposable local PostgreSQL 16 only (no Neon, no RDS yet): 19 migration files take `DB_SCHEMA` (unset = `public`,
  unchanged); `deploy/db/bootstrap_two_schemas.sql` + `README.md`; all 13 chains from empty (31 + 97 tables); role isolation; Institute-to-Student sync
  over HTTP across the schemas; per-schema dump/restore. Open: repeat on a staging RDS behind its pooler, connection-pool sizing, load test, restore
  drill with recovery targets, Student services' own tests on this layout, compose/load-test-guard changes if wanted.
* 2026-12-16: dev stack switched from the two Neon branches to the local container `portal-db` (PostgreSQL 18, schemas student + institute, roles *_app). Data copied
  first (Student 2,667 rows / Institute 13,855 rows, all counts equal to Neon, re-checked identical just before the switch). Env backups: deploy/*/*.neon-backup.env
  (git-ignored). 17 services and the paper-reader worker recreated, all healthy, connections on portal-db only. Neon is no longer written; it holds the pre-switch copy.
* 2026-12-23: per-student subscription billing built (spec and plan in `docs/superpowers/`): yearly invoices with GST, Razorpay
  payments and Super-Admin-approved refunds (self-approval allowed since 2026-12-23, owner decision), renewals, test pause after grace, student fee records, reminders (30/15/7/3/1/0 days before
  due). Verified on the test database and frontend tests only: not deployed, migration `0002` not run on dev or production, no
  real Razorpay test-mode run yet. Institute admins can add a late-renewed student to a published test (deploy the Student
  test service BEFORE the Institute exam service). Open: issuer entity and GST details. Guide: `docs/billing/RAZORPAY_SANDBOX.md`.

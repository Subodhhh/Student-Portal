# One database, two schemas (production layout)

Both portals share ONE PostgreSQL database, separated by schema: `student` (Student services) and `institute` (Institute services).
Four roles, no access between the schemas (design and proof: the two-schema plan in the production-readiness notes).

| Role | Used by | May |
|---|---|---|
| `student_mig` | Student migrations | owns schema `student`, DDL there |
| `student_app` | Student services (runtime) | SELECT/INSERT/UPDATE/DELETE in `student`; no DDL |
| `institute_mig` | Institute migrations | owns schema `institute`, DDL there |
| `institute_app` | Institute services (runtime) | SELECT/INSERT/UPDATE/DELETE in `institute`; no DDL |

## Set up an empty database (once, as the admin / RDS master user)

1. `bootstrap_two_schemas.sql` (header has the command; it refuses a database that already has tables).
2. Migrations, in this order. `DB_SCHEMA` makes each chain live in its own schema; unset it only for a single-schema database.
   Student migrations read `DATABASE_URL`, so pass the **migration** role's URL for the run (the runtime URL cannot do DDL):

   ```bash
   # Student services' chains (authentication first)
   PYTHONPATH=. DB_SCHEMA=student DATABASE_URL=postgresql+psycopg://student_mig:...@HOST/DB \
     alembic upgrade head          # in student-authentication, -enrollment, -test, -attempt, -result, -notification

   # Institute side: the Student enrollment chain FIRST (it creates providers, branches, batches, enrollments in `institute`) ...
   PYTHONPATH=. DB_SCHEMA=institute DATABASE_URL=postgresql+psycopg://institute_mig:...@HOST/DB \
     alembic upgrade head          # in student-enrollment-service
   # ... then the seven Institute chains: identity, organization, academics, enrollment, paper, exam, operations
   PYTHONPATH=.:../institute-common DB_SCHEMA=institute DATABASE_URL=<institute_app URL> \
     MIGRATION_DATABASE_URL=postgresql+psycopg://institute_mig:...@HOST/DB \
     alembic upgrade head          # in each institute-*-service (the service images already set PYTHONPATH)
   ```
3. Runtime: `deploy/student/student.env` gets the `student_app` URL, `deploy/institute/institute.env` the `institute_app` URL
   (same host and database, different role). Services need no schema setting: the role's default `search_path` does it.

Pooler note: the schema comes from the role, not a connection option, so it also holds behind PgBouncer / RDS Proxy (verify once on the
real pooler). Pooled connections count toward each runtime role's connection limit.

## Backup and restore of one portal

`pg_dump -n student -Fc` (or `-n institute`) saves one portal; `drop schema student cascade` followed by `pg_restore --exit-on-error` into the
same database brings it back with its data and its grants (tested: the other schema is untouched, runtime roles work at once, tables created
later by the migration role are usable by the runtime role). A whole-database restore still rolls back BOTH portals. Only a schema recreated
by hand (not restored) loses its default privileges: then rerun the grant and default-privilege lines of the bootstrap.

## Local database in a container (development)

Container `portal-db` (PostgreSQL 18, the same major version as the Neon dev branches), data in the Docker volume `portal-db-data`,
port `127.0.0.1:5433`, database `portal`. Credentials: `deploy/db/portal-db.local.env` (git-ignored, mode 600).

```bash
# created once (the password comes from portal-db.local.env):
docker run -d --name portal-db --restart unless-stopped -p 127.0.0.1:5433:5432 -e POSTGRES_PASSWORD=<ADMIN_PW> -e POSTGRES_DB=portal \
  -v portal-db-data:/var/lib/postgresql --memory 1g --shm-size 256m postgres:18 -c max_connections=200
docker network connect --alias portal-db student-portal_student-portal-network portal-db     # so the compose services reach it as portal-db:5432
# then: bootstrap_two_schemas.sql, deploy/db/migrate_two_schemas.sh, and (once) copy_neon_to_local.py student institute
```

Data copied from Neon on 2026-12-16: Student 2,667 rows in 25 tables, Institute 13,855 rows in 67 tables, every count equal to Neon's, including the
Student ID counter. Not copied: 8 stale Student tables inside the Institute database (all empty). Files in the `institute-files` volume are untouched.

### Pointing the dev stack at it (DONE 2026-12-16: the dev stack now runs on this container; the Neon backups are the two `*.neon-backup.env` files)

1. Back up (the names must end in `.env`, which git ignores): `cp -p deploy/student/student.env deploy/student/student.neon-backup.env` and `cp -p deploy/institute/institute.env deploy/institute/institute.neon-backup.env`.
2. `deploy/student/student.env`: `DATABASE_URL=postgresql+psycopg://student_app:<STUDENT_APP_PASSWORD>@portal-db:5432/portal`
   `deploy/institute/institute.env`: `DATABASE_URL=postgresql+psycopg://institute_app:<INSTITUTE_APP_PASSWORD>@portal-db:5432/portal` and
   `MIGRATION_DATABASE_URL=postgresql+psycopg://institute_mig:<INSTITUTE_MIG_PASSWORD>@portal-db:5432/portal` (no `?sslmode=require`; local has no TLS).
3. `docker compose up -d --force-recreate` (all Student and Institute services read these files at start).
4. Check both portals and the Institute and Student logins. Rollback: copy the two `*.neon-backup.env` files back over `student.env` / `institute.env` and repeat step 3.

After the switch Neon no longer receives writes: the two copies diverge, so switch back only if you accept losing what was done locally.
Future migrations run through `deploy/db/migrate_two_schemas.sh`; Student migrations need the `student_mig` URL (the runtime role cannot do DDL).

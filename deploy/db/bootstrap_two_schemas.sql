-- One PostgreSQL database for both portals: schema `student` and schema `institute`, four roles, no access between the portals.
-- Run ONCE, on an EMPTY database, connected to that database as the admin user (RDS master user, or any role that may create roles).
-- Never run it on a database that already holds data. Passwords are passed on the command line, never stored here:
--
--   psql "$ADMIN_URL" -v ON_ERROR_STOP=1 \
--     -v student_mig_pw=... -v student_app_pw=... -v institute_mig_pw=... -v institute_app_pw=... \
--     [-v student_app_conn_limit=100 -v institute_app_conn_limit=100] \
--     -f deploy/db/bootstrap_two_schemas.sql
--
-- Roles: *_mig owns its schema and runs that portal's migrations (DDL). *_app is the runtime role of the services: SELECT/INSERT/UPDATE/DELETE
-- only, no DDL, no access to the other portal's schema. Each role's default search_path is its own schema (+ public for extensions), so the
-- services keep unqualified table names and it also holds behind a pooler. Run the migrations with DB_SCHEMA set (deploy/db/README.md).
-- Needs no true superuser: it works for the RDS master user (rds_superuser) as well.

\if :{?student_mig_pw} \else \echo 'set -v student_mig_pw=...'   \quit \endif
\if :{?student_app_pw} \else \echo 'set -v student_app_pw=...'   \quit \endif
\if :{?institute_mig_pw} \else \echo 'set -v institute_mig_pw=...' \quit \endif
\if :{?institute_app_pw} \else \echo 'set -v institute_app_pw=...' \quit \endif
\if :{?student_app_conn_limit} \else \set student_app_conn_limit 100 \endif
\if :{?institute_app_conn_limit} \else \set institute_app_conn_limit 100 \endif

-- Guard: refuse a database that already has tables outside the system schemas.
select (count(*) > 0) as existing_tables from pg_tables where schemaname not in ('pg_catalog', 'information_schema') \gset
\if :existing_tables
  \echo 'Refusing to run: this database is not empty.'
  \quit
\endif

-- Extension used by the question-bank text search (paper migration 0018). Stays in public; both runtime roles can use it.
create extension if not exists pg_trgm with schema public;
revoke create on schema public from public;

create role student_mig   login password :'student_mig_pw';
create role student_app   login password :'student_app_pw'   connection limit :student_app_conn_limit;
create role institute_mig login password :'institute_mig_pw';
create role institute_app login password :'institute_app_pw' connection limit :institute_app_conn_limit;

-- A non-superuser admin (RDS) must be a member of a role to create objects for it or set its default privileges.
grant student_mig, institute_mig to current_user;

create schema student   authorization student_mig;
create schema institute authorization institute_mig;

alter role student_mig   set search_path = student, public;
alter role student_app   set search_path = student, public;
alter role institute_mig set search_path = institute, public;
alter role institute_app set search_path = institute, public;

-- Schema usage and default privileges: tables and sequences created later by a migration role are usable by its runtime role at once.
grant usage on schema student   to student_app;
grant usage on schema institute to institute_app;
alter default privileges for role student_mig   in schema student   grant select, insert, update, delete on tables    to student_app;
alter default privileges for role student_mig   in schema student   grant usage, select                 on sequences to student_app;
alter default privileges for role institute_mig in schema institute grant select, insert, update, delete on tables    to institute_app;
alter default privileges for role institute_mig in schema institute grant usage, select                 on sequences to institute_app;

-- The Student enrollment chain (which also creates the Institute-owned providers, branches, batches and enrollments) expects a `students`
-- table in the same schema. The Institute side keeps only student ids, so this stub stays empty.
set role institute_mig;
create table institute.students (student_id varchar(20) primary key);
reset role;

\echo 'Bootstrap done: schemas student and institute, roles student_mig/student_app/institute_mig/institute_app.'

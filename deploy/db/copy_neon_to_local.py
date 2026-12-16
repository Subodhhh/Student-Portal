"""One-off: copy the data of the two Neon development databases into the local two-schema database (container portal-db).

    .venv/bin/python deploy/db/copy_neon_to_local.py student institute

Read-only on Neon (data-only pg_dump over the direct endpoint, URLs read from deploy/*/…env and never printed). The tables must already exist
(migrations run, deploy/db/README.md) and be EMPTY; the only pre-filled table, student_id_allocator, is replaced by Neon's counter. A load is one
transaction: any error loads nothing. Tables empty on Neon (and the stale Student copies inside the Institute database) are not copied.
Neon-only quirk: its schema dumps contain "pg_attver" column options a normal Postgres rejects, which is why only data is copied.
"""
import re, os, subprocess, sys, json, psycopg
import tempfile, shutil
R = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
S = os.path.dirname(os.path.abspath(__file__)); D = tempfile.mkdtemp(prefix="neon-copy-")   # dumps hold real student data: removed at the end
def kv(path):
    d = {}
    for l in open(path):
        m = re.match(r"\s*([A-Za-z_]+)\s*=\s*(.*)", l)
        if m: d[m.group(1)] = m.group(2).strip().strip('"\'')
    return d
def neon_url(path):
    u = kv(path)["DATABASE_URL"].replace("+psycopg2","").replace("+psycopg","").replace("+asyncpg","")
    return re.sub(r"(@[^/:?]+?)-pooler", r"\1", u, count=1)       # direct endpoint: pg_dump does not go through the pooler
def pg(db, sql):
    return subprocess.run(["docker","exec","portal-db","psql","-U","postgres","-d",db,"-v","ON_ERROR_STOP=1","-tAc",sql], check=True, capture_output=True, text=True).stdout.strip()
def tables(db, schema):
    return sorted(pg(db, f"select tablename from pg_tables where schemaname='{schema}' and tablename not like '%alembic_version'").split("\n"))
def counts(conn_or_db, schema, names, remote=None):
    out = {}
    for t in names:
        if remote is not None:
            with remote.cursor() as c: c.execute(f'select count(*) from public."{t}"'); out[t] = c.fetchone()[0]
        else: out[t] = int(pg(conn_or_db, f'select count(*) from {schema}."{t}"'))
    return out
report = {}
def retarget(sql, schema):
    """Rewrite 'public.' to the new schema in the statements of a data-only restore script, never inside COPY data blocks."""
    out, in_copy = [], False
    for line in sql.split("\n"):
        if in_copy:
            if line == "\\.": in_copy = False
            out.append(line); continue
        line = re.sub(r"\bpublic\.", f"{schema}.", line)
        if line.startswith("COPY ") and line.rstrip().endswith("FROM stdin;"): in_copy = True
        out.append(line)
    return "\n".join(out)
for name, envfile in (("student","deploy/student/student.env"), ("institute","deploy/institute/institute.env")):
    if name not in sys.argv[1:]: continue
    print(f"=== {name}")
    url = neon_url(f"{R}/{envfile}"); dump = f"{name}.dump"
    env = {**os.environ, "PGURL": url}
    target = tables("portal", name)
    with psycopg.connect(url, connect_timeout=20) as rc:
        rc.read_only = True
        neon_tables = sorted(r[0] for r in rc.execute("select tablename from pg_tables where schemaname='public' and tablename not like '%alembic_version'"))
        neon_counts = counts(None, "public", neon_tables, remote=rc)
        ncols = {(r[0], r[1]) for r in rc.execute("select table_name, column_name from information_schema.columns where table_schema='public'")}
    keep = [t for t in target if t in neon_tables and neon_counts[t] > 0]   # tables empty on Neon have nothing to copy (and may be stale copies)
    extra = [t for t in neon_tables if t not in target]; missing = [t for t in target if t not in keep]
    print(f"  Neon data tables {len(neon_tables)}; copying {len(keep)}; only on Neon (NOT copied): {len(extra)}; only in the new schema (stay empty, nothing on Neon): {len(missing)}")
    for t in extra: print(f"     skip {t} ({neon_counts[t]} rows)")
    lcols = {tuple(r.split("|")) for r in pg("portal", f"select table_name||'|'||column_name from information_schema.columns where table_schema='{name}'").split("\n")}
    bad = sorted(c for c in ncols - lcols if c[0] in keep)
    if bad: print("  COLUMNS ONLY ON NEON, aborting:", bad[:10]); sys.exit(1)
    args = [x for t in keep for x in ("-t", f"public.{t}")]
    subprocess.run(["docker","run","--rm","--user",f"{os.getuid()}:{os.getgid()}","-e","PGURL","-v",f"{D}:/dumps","postgres:18","sh","-c",
                    'pg_dump "$PGURL" -a -Fc --no-owner --no-acl --disable-triggers ' + " ".join(args) + f" -f /dumps/{dump}"], check=True, env=env)
    print(f"  dumped {os.path.getsize(f'{D}/{dump}')//1024} KB")
    subprocess.run(["docker","cp",f"{D}/{dump}",f"portal-db:/tmp/{dump}"], check=True)
    sql = subprocess.run(["docker","exec","portal-db","pg_restore","-a","--disable-triggers","--no-owner","-f","-",f"/tmp/{dump}"], check=True, capture_output=True, text=True).stdout
    sql = retarget(sql, name)
    pre = {t: n for t, n in counts("portal", name, target).items() if n}
    if name == "student" and pre.get("student_id_allocator") == 1: pg("portal", "truncate student.student_id_allocator"); pre.pop("student_id_allocator")
    if pre: print("  target not empty, aborting:", pre); sys.exit(1)
    r = subprocess.run(["docker","exec","-i","portal-db","psql","-U","postgres","-d","portal","-q","-v","ON_ERROR_STOP=1","--single-transaction"], input=sql, capture_output=True, text=True)
    if r.returncode: print("  LOAD FAILED (nothing was loaded):", r.stderr.strip()[:400]); sys.exit(1)
    local = counts("portal", name, target)
    diff = {t: (neon_counts.get(t), local[t]) for t in keep if neon_counts[t] != local[t]}
    print(f"  loaded {sum(local.values())} rows into {len(keep)} tables; Neon rows in the same tables {sum(neon_counts[t] for t in keep)}; mismatches: {diff or 'none'}")
    report[name] = {"rows": sum(local.values()), "mismatch": diff}
    subprocess.run(["docker","exec","portal-db","rm","-f",f"/tmp/{dump}"], check=True)
shutil.rmtree(D, ignore_errors=True)

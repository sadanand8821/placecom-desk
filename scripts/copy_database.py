"""Copies every table from one database to another.

  python scripts/copy_database.py                       SQLite file -> NEON_DATABASE_URL
  python scripts/copy_database.py --to sqlite:///data/placecom_mock.db --from-current --replace
                                                        current database -> mock copy
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import Integer, String, create_engine, func, inspect, select, text
from sqlalchemy.engine import make_url

# Importing these registers every table on the shared metadata.
from placecom import activity, db, rankings, signals, usage  # noqa: F401
from placecom.agents import company_discovery  # noqa: F401
from placecom.config import DATABASE_URL, _sqlalchemy_url

ap = argparse.ArgumentParser()
ap.add_argument("--from", dest="src", default=f"sqlite:///{ROOT}/data/placecom.db")
ap.add_argument("--from-current", action="store_true", help="copy from DATABASE_URL")
ap.add_argument("--to", dest="dst", default=os.environ.get("NEON_DATABASE_URL"))
ap.add_argument("--replace", action="store_true", help="wipe the target's rows first")
args = ap.parse_args()

src_url = _sqlalchemy_url(DATABASE_URL if args.from_current else args.src)
if not args.dst:
    sys.exit("No target. Add NEON_DATABASE_URL to .env, or pass --to.")
dst_url = _sqlalchemy_url(args.dst)
show = lambda u: make_url(u).render_as_string(hide_password=True)
print(f"From: {show(src_url)}\nTo:   {show(dst_url)}")

src = create_engine(src_url)
dst = create_engine(dst_url, pool_pre_ping=True)
tables = db.meta.sorted_tables
db.meta.create_all(dst)

with dst.connect() as conn:
    filled = {t.name: conn.execute(select(func.count()).select_from(t)).scalar() for t in tables}
if any(filled.values()) and not args.replace:
    busy = ", ".join(f"{k} ({v})" for k, v in filled.items() if v)
    sys.exit(f"The target already has data: {busy}. Pass --replace to overwrite it.")
if args.replace:
    with dst.begin() as conn:
        for t in reversed(tables):
            conn.execute(t.delete())

src_tables = set(inspect(src).get_table_names())
for t in tables:
    if t.name not in src_tables:
        print(f"  {t.name:<22} not in source, skipped")
        continue
    src_cols = {c["name"] for c in inspect(src).get_columns(t.name)}
    cols = [c for c in t.columns if c.name in src_cols]
    with src.connect() as conn:
        rows = [dict(r) for r in conn.execute(select(*cols)).mappings()]
    for col in cols:   # Postgres enforces lengths that SQLite ignored
        limit = getattr(col.type, "length", None)
        if isinstance(col.type, String) and limit:
            for r in rows:
                if isinstance(r[col.name], str) and len(r[col.name]) > limit:
                    r[col.name] = r[col.name][:limit]
    with dst.begin() as conn:
        for i in range(0, len(rows), 500):
            conn.execute(t.insert(), rows[i:i + 500])
    print(f"  {t.name:<22} {len(rows)} rows")

if dst.dialect.name == "postgresql":   # make new IDs continue after the copied ones
    with dst.begin() as conn:
        for t in tables:
            pk = list(t.primary_key.columns)
            if len(pk) == 1 and pk[0].autoincrement is not False and isinstance(pk[0].type, Integer):
                c = pk[0].name
                conn.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('\"{t.name}\"', '{c}'), "
                    f"COALESCE(MAX(\"{c}\"), 1), MAX(\"{c}\") IS NOT NULL) FROM \"{t.name}\""))

with src.connect() as a, dst.connect() as b:
    bad = []
    for t in tables:
        if t.name not in src_tables:
            continue
        n1 = a.execute(select(func.count()).select_from(t)).scalar()
        n2 = b.execute(select(func.count()).select_from(t)).scalar()
        if n1 != n2:
            bad.append(f"{t.name}: {n1} vs {n2}")
print("\nAll row counts match." if not bad else "\nMismatches: " + "; ".join(bad))

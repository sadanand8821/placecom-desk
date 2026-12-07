"""Reads the programme's alumni sheets into the alumni_roster table. No outside calls and no
credits: it only reads local files and writes to the database.

    RUN_MODE=mock python scripts/import_alumni_roster.py                  # every file in data/alumni
    RUN_MODE=mock python scripts/import_alumni_roster.py data/alumni/x.xlsx

Safe to run again. People already imported are left alone unless the sheet now says something
different (a corrected email, a newly mapped column); then that person is updated. Only the
fields that come from the sheet are touched.

Only name, roll number, batch, organisation, designation, email and phone are kept. Date of
birth, age, room numbers and addresses are never read into the database."""
import csv
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd
from sqlalchemy import inspect, select, update

from placecom import alumni_roster as roster
from placecom.db import engine

SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "alumni"
REVIEW = ROOT / "data" / "alumni_review.csv"
HEADER_SEARCH_ROWS = 30
LABELS = {"full_name": "name", "roll_no": "roll", "organisation_then": "organisation",
          "designation_then": "designation", "email": "email", "mobile": "mobile",
          "phone_other": "other phones"}

# Sheets with no header row: say which Excel column holds what. Without an entry here the
# script guesses name, email and mobile from the contents and leaves the rest empty.
NO_HEADER = {
    "NMP 19 (06-07)": {"roll_no": "B", "full_name": "C", "designation_then": "D",
                       "organisation_then": "E", "mobile": "H", "email": "I"},
}

# What the sheet decides. Everything else on a roster row is filled in later and is never
# overwritten by running this again.
SHEET_FIELDS = ["batch_years", "roll_no", "designation_then", "organisation_then", "email",
                "email_class", "email_other", "mobile", "phone_other", "source_file",
                "source_sheet", "source_row"]
LIMITS = {c.name: c.type.length for c in roster.alumni_roster.c
          if getattr(c.type, "length", None)}


def letter(j: int) -> str:
    """Column number to its Excel letter: 0 -> A, 26 -> AA."""
    s, j = "", j + 1
    while j:
        j, r = divmod(j - 1, 26)
        s = chr(65 + r) + s
    return s


def index(letters: str) -> int:
    """Excel letter to column number: A -> 0, AA -> 26."""
    n = 0
    for ch in letters.strip().upper():
        n = n * 26 + ord(ch) - 64
    return n - 1


def fit(person: dict) -> dict:
    """Cuts text to the column lengths, so what we compare is what the database holds."""
    return {k: (v[:LIMITS[k]] if isinstance(v, str) and k in LIMITS else v)
            for k, v in person.items()}


def field_for(header: str) -> str | None:
    """Which roster field a column heading means, if any."""
    h = re.sub(r"[^a-z0-9]+", " ", header.lower()).strip()
    words = h.split()
    if not words:
        return None
    if "mail" in h and "address" not in words and "mailing" not in words:
        return "email"
    if "mobile" in words or "cell" in words:
        return "mobile"
    if "roll" in words:
        return "roll_no"
    if h in ("com", "co", "org") or any(w.startswith(("organi", "company", "employer"))
                                        for w in words):
        return "organisation_then"
    if words[0].startswith("desig"):
        return "designation_then"
    if (words[0] == "name" or words[-1] == "name") and not set(words) & {
            "father", "fathers", "mother", "mothers", "spouse", "guardian"}:
        return "full_name"
    if any(w.startswith("tel") or w in ("phone", "ph", "landline") for w in words):
        return "phone_other"
    return None


def find_header(grid):
    """(row index, {field: column}) for the first row that names a name column and at least
    one of email, mobile or roll number."""
    for i, row in enumerate(grid[:HEADER_SEARCH_ROWS]):
        cols = {}
        for j, cell in enumerate(row):
            if len(cell) > 40 or "@" in cell:
                continue
            field = field_for(cell)
            if field == "phone_other":
                cols.setdefault(field, []).append(j)
            elif field and field not in cols:
                cols[field] = j
        if "full_name" in cols and {"email", "mobile", "roll_no"} & set(cols):
            return i, cols
    return None, None


def infer_columns(grid):
    """For a sheet with no header row: pick the name, email and mobile columns by what the
    cells look like. Returns None when that is not clear enough."""
    width = len(grid[0])
    scores = []
    for j in range(width):
        vals = [r[j] for r in grid if r[j]]
        emails = sum(bool(roster.emails_in(v)) for v in vals)
        mobiles = sum("@" not in v and bool(roster.phones_in(v)[0]) for v in vals)
        names = sum(bool(re.fullmatch(r"[A-Za-z.'\- ]{4,60}", v)) and len(v.split()) >= 2
                    for v in vals)
        if len(set(vals)) < 0.9 * len(vals):   # names are nearly all different
            names = 0
        scores.append((emails, mobiles, names))
    cols = {}
    for field, k in (("email", 0), ("mobile", 1), ("full_name", 2)):
        j = max(range(width), key=lambda c: scores[c][k])
        if scores[j][k] >= 0.3 * len(grid):
            cols[field] = j
    return cols if "full_name" in cols and ("email" in cols or "mobile" in cols) else None


def load(path: Path) -> dict:
    """{sheet name: rows of stripped strings} for one file."""
    if path.suffix.lower() == ".csv":
        frames = {path.stem: pd.read_csv(path, header=None, dtype=str, keep_default_na=False)}
    else:
        frames = pd.read_excel(path, sheet_name=None, header=None, dtype=str)
    return {name: [["" if pd.isna(v) else str(v).strip() for v in row]
                   for row in df.itertuples(index=False, name=None)]
            for name, df in frames.items()}


def stored() -> dict:
    """{person key: (roster_id, what the sheet fields hold now)} for everyone in the roster."""
    t = roster.alumni_roster
    if not inspect(engine).has_table(t.name):
        return {}
    with engine.connect() as conn:
        rows = conn.execute(select(t)).mappings().all()
    return {roster.key(r["programme"], r["batch"], r["full_name"]):
            (r["roster_id"], {f: r[f] for f in SHEET_FIELDS}) for r in rows}


def read_sheet(path: Path, sheet: str, grid):
    """(lines to print, people, rows for review) for one sheet."""
    programme, batch, years = roster.read_sheet_name(sheet)
    where = f"{path.name} / {sheet}"
    head, cols = find_header(grid)
    by_hand = NO_HEADER.get(sheet.strip())
    guessed = False
    if by_hand:
        head = -1
        cols = {f: ([index(c)] if f == "phone_other" else index(c))
                for f, c in by_hand.items()}
    elif cols is None:
        head, cols, guessed = -1, infer_columns(grid), True
    if not cols:
        return [f"{where}: no name and contact columns found. Sheet skipped."], [], []

    how = ("no header row, columns set in NO_HEADER" if by_hand
           else "no header row, columns guessed from their contents" if guessed
           else f"header on row {head + 1}")
    label = f"{programme} batch {batch}" + (f" ({years})" if years else "")
    lines = [f"{where}: {label}, {how}"]
    if not batch:
        lines.append("  No batch number in the sheet name, so these are saved as batch 0.")
    shown = []
    for field, text in LABELS.items():
        js = cols.get(field)
        if js is None:
            continue
        for j in (js if isinstance(js, list) else [js]):
            title = "" if head < 0 else f' "{" ".join(grid[head][j].split())}"'
            shown.append(f"{text} <- {letter(j)}{title}")
    lines.append("  " + " | ".join(shown))
    if guessed:
        lines.append("  Check those column letters in Excel, or set them in NO_HEADER.")

    def cell(row, field):
        j = cols.get(field)
        return re.sub(r"\.0$", "", row[j]) if j is not None and j < len(row) else ""

    people, review = [], []

    def flag(i, name, reason):
        review.append({"file": path.name, "sheet": sheet, "row": i, "name": name,
                       "reason": reason})

    for i, row in enumerate(grid[head + 1:], start=head + 2):   # i is the Excel row number
        if not any(row):
            continue
        name = " ".join(cell(row, "full_name").split())
        email_raw, mobile_raw = cell(row, "email"), cell(row, "mobile")
        tel_raw = [row[j] for j in cols.get("phone_other", []) if j < len(row) and row[j]]
        if not re.search(r"[A-Za-z]", name):
            if email_raw or mobile_raw:
                flag(i, "", "contact details but no name")
            continue
        if field_for(name) == "full_name":      # the heading repeated further down
            continue
        if not (email_raw or mobile_raw or tel_raw or cell(row, "roll_no")):
            flag(i, name, "name only: no roll number or contact details")
            continue

        email, cls, other = roster.read_emails(email_raw)
        if not email:                           # an address typed into a phone column
            slip = roster.emails_in(" ".join([mobile_raw, *tel_raw]))
            if slip:
                email, cls, other = roster.read_emails(" ".join(slip))
        if cls == "malformed":
            flag(i, name, "email could not be read")
        mobiles, rest = roster.phones_in(mobile_raw)
        extra = mobiles[1:] + [p for p in rest if "@" not in p] + tel_raw
        people.append({
            "programme": programme, "batch": batch, "batch_years": years,
            "roll_no": cell(row, "roll_no") or None, "full_name": name,
            "designation_then": cell(row, "designation_then") or None,
            "organisation_then": cell(row, "organisation_then") or None,
            "email": email, "email_class": cls, "email_other": other,
            "mobile": mobiles[0] if mobiles else None,
            "phone_other": " / ".join(extra) or None,
            "source_file": path.name, "source_sheet": sheet, "source_row": i,
        })
    return lines, people, review


if SRC.is_file():
    files = [SRC]
else:
    files = sorted(p for p in SRC.glob("*") if p.suffix.lower() in (".xlsx", ".xlsm", ".csv")
                   and not p.name.startswith("~$"))
if not files:
    sys.exit(f"No .xlsx or .csv files found at {SRC}.")

have = stored()
new, changed, review, seen, same = [], [], [], set(), 0

for path in files:
    for sheet, grid in load(path).items():
        if not grid:
            continue
        lines, people, notes = read_sheet(path, sheet, grid)
        review += notes
        counts = Counter()
        for p in people:
            p = fit(p)
            k = roster.key(p["programme"], p["batch"], p["full_name"])
            if k in seen:
                review.append({"file": path.name, "sheet": sheet, "row": p["source_row"],
                               "name": p["full_name"],
                               "reason": "same name twice in this batch: second one skipped"})
                continue
            seen.add(k)
            if k not in have:
                new.append(p)
                counts["new"] += 1
                continue
            roster_id, old = have[k]
            fresh = {f: p.get(f) for f in SHEET_FIELDS}
            if fresh == old:
                same += 1
                counts["unchanged"] += 1
            else:
                changed.append((roster_id, fresh))
                counts["to update"] += 1
        print("\n" + "\n".join(lines))
        if people:
            kinds = Counter(p["email_class"] for p in people)
            print(f"  {len(people)} people. Emails: "
                  + ", ".join(f"{n} {c}" for c, n in kinds.most_common()) + ".")
            print("  " + ", ".join(f"{n} {what}" for what, n in counts.items()) + ".")

backend = engine.url.get_backend_name()
local = backend == "sqlite"
target = (f"the local file {Path(engine.url.database).name}" if local
          else f"the shared {backend} database")
print(f"\n{len(new)} new people to add, {len(changed)} to update, {same} unchanged, "
      f"{len(review)} rows for review.")
print(f"This will write to {target}.")
if not local:
    print("That is not the local mock copy. To keep these emails and phone numbers on this "
          "machine, cancel and run again with RUN_MODE=mock in front.")


def write_review():
    if not review:
        return
    with open(REVIEW, "w", newline="") as f:
        w = csv.DictWriter(f, ["file", "sheet", "row", "name", "reason"])
        w.writeheader()
        w.writerows(review)
    print(f"Rows for review written to {REVIEW}.")


if not new and not changed:
    write_review()
    sys.exit("Nothing to add or update.")
if input("\nProceed? [y/N] ").strip().lower() != "y":
    sys.exit("Cancelled. Nothing written.")

added = roster.add_many(new)
if changed:
    t, now = roster.alumni_roster, datetime.now()
    with engine.begin() as conn:
        for roster_id, values in changed:
            conn.execute(update(t).where(t.c.roster_id == roster_id)
                         .values(**values, updated_at=now))
print(f"\nAdded {added}, updated {len(changed)}.")
write_review()

df = roster.summary()
if not df.empty:
    print("\nRoster by batch and kind of email:")
    print(df.to_string(index=False))
    usable = int(df["personal"].sum()) if "personal" in df else 0
    print(f"\n{usable} of {int(df['total'].sum())} have a personal address to try first.")
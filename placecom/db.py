import csv

from sqlalchemy import (BigInteger, Column, Date, DateTime, ForeignKey, Integer, MetaData, String,
                        Table, Text, UniqueConstraint, create_engine, insert, select)

from .config import DATABASE_URL

engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_recycle=300)
meta = MetaData()

companies = Table(
    "companies", meta,
    Column("company_id", Integer, primary_key=True, autoincrement=False),
    Column("name", String(200), nullable=False),
    Column("domain", String(200)),
    Column("grp", String(50)),
)

hiring_snapshots = Table(
    "hiring_snapshots", meta,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.company_id"), nullable=False),
    Column("role_family", String(50), nullable=False),
    Column("window_days", Integer, nullable=False),
    Column("postings", Integer, nullable=False),
    Column("checked_on", Date, nullable=False),
    UniqueConstraint("company_id", "role_family", "checked_on"),
)

alumni = Table(
    "alumni", meta,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.company_id"), nullable=False),
    Column("full_name", String(200), nullable=False),
    Column("headline", Text),
    Column("current_title", String(300)),
    Column("profile_url", String(400)),
    Column("path_type", String(30)),
    Column("source", String(50), nullable=False),
    Column("found_at", DateTime, nullable=False),
    UniqueConstraint("company_id", "full_name"),
)

job_listings = Table(
    "job_listings", meta,
    Column("job_id", BigInteger, primary_key=True, autoincrement=False),
    Column("company_id", Integer, ForeignKey("companies.company_id"), nullable=False),
    Column("title", String(300), nullable=False),
    Column("category", String(100)),
    Column("employment_type", String(50)),
    Column("workplace_type", String(50)),
    Column("url", String(500)),
    Column("city", String(100)),
    Column("state", String(100)),
    Column("location_raw", String(300)),
    Column("description", Text),
    Column("role_family", String(50)),
    Column("status", String(20), nullable=False, default="open"),
    Column("first_seen", DateTime, nullable=False),
    Column("last_seen", DateTime, nullable=False),
    Column("closed_at", DateTime),
)
students = Table(
    "students", meta,
    Column("student_id", String(30), primary_key=True),
    Column("full_name", String(200), nullable=False),
    Column("roll_number", String(30)),
    Column("headline", Text),
    Column("primary_function", String(80)),
    Column("secondary_functions", Text),
    Column("industries", Text),
    Column("total_experience_months", Integer),
    Column("profile_json", Text, nullable=False),
    Column("conflicts_json", Text),
    Column("role_detail_json", Text),
    Column("contacts_json", Text),
    Column("source_folder", String(300)),
    Column("status", String(20), nullable=False, default="active"),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)

members = Table(
    "members", meta,
    Column("member_id", Integer, primary_key=True),
    Column("name", String(120), nullable=False, unique=True),
    Column("email", String(200)),
    Column("role", String(30), nullable=False, default="member"),
    Column("active", Integer, nullable=False, default=1),
    Column("created_at", DateTime, nullable=False),
)

ownership = Table(
    "ownership", meta,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.company_id"), nullable=False),
    Column("member_id", Integer, ForeignKey("members.member_id"), nullable=False),
    Column("assigned_at", DateTime, nullable=False),
    Column("active", Integer, nullable=False, default=1),
)

contacts = Table(
    "contacts", meta,
    Column("contact_id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.company_id"), nullable=False),
    Column("full_name", String(200), nullable=False),
    Column("title", String(300)),
    Column("contact_type", String(30)),
    Column("profile_url", String(400)),
    Column("email", String(200)),
    Column("source", String(50)),
    Column("notes", Text),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("company_id", "full_name"),
)

outreach = Table(
    "outreach", meta,
    Column("outreach_id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.company_id"), nullable=False),
    Column("contact_id", Integer, ForeignKey("contacts.contact_id")),
    Column("member_id", Integer, ForeignKey("members.member_id"), nullable=False),
    Column("channel", String(20)),
    Column("status", String(20), nullable=False, default="drafted"),
    Column("subject", String(300)),
    Column("body", Text),
    Column("student_ids", Text),
    Column("next_action", String(300)),
    Column("next_action_date", Date),
    Column("created_at", DateTime, nullable=False),
    Column("updated_at", DateTime, nullable=False),
    Column("sent_at", DateTime),
)

outreach_events = Table(
    "outreach_events", meta,
    Column("id", Integer, primary_key=True),
    Column("outreach_id", Integer, ForeignKey("outreach.outreach_id"), nullable=False),
    Column("member_id", Integer, ForeignKey("members.member_id")),
    Column("status", String(20), nullable=False),
    Column("note", Text),
    Column("at", DateTime, nullable=False),
)

prep_briefs = Table(
    "prep_briefs", meta,
    Column("id", Integer, primary_key=True),
    Column("job_id", BigInteger, ForeignKey("job_listings.job_id"), nullable=False),
    Column("student_id", String(30), ForeignKey("students.student_id"), nullable=False),
    Column("brief_json", Text, nullable=False),
    Column("research_text", Text),
    Column("created_at", DateTime, nullable=False),
    UniqueConstraint("job_id", "student_id"),
)

run_log = Table(
    "run_log", meta,
    Column("id", Integer, primary_key=True),
    Column("job", String(50), nullable=False),
    Column("started_at", DateTime, nullable=False),
    Column("finished_at", DateTime),
    Column("status", String(20), nullable=False),
    Column("cells_done", Integer),
    Column("cells_failed", Integer),
    Column("credits", String(20)),
    Column("detail", Text),
)

def init_db() -> None:
    meta.create_all(engine)


def load_seed(path) -> tuple[int, int]:
    added = skipped = 0
    with open(path, newline="") as f, engine.begin() as conn:
        for row in csv.DictReader(f):
            if row["status"] != "confirmed" or not row["crustdata_company_id"]:
                skipped += 1
                continue
            cid = int(row["crustdata_company_id"])
            if conn.execute(select(companies.c.company_id)
                            .where(companies.c.company_id == cid)).first():
                continue
            conn.execute(insert(companies).values(
                company_id=cid, name=row["name"], domain=row["domain"], grp=row["group"]))
            added += 1
    return added, skipped
"""Shows, for every student, whether each title's domain would be a strict filter or a
scoring preference. Reads only; changes nothing; free."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from placecom import students
from placecom.roles import background_families, domain_mode, normalise_title

roster = students.listing()
for row in roster.itertuples():
    rec = students.get(row.student_id)
    profile = rec["profile"]
    fams = ", ".join(sorted(background_families(profile))) or "none detected"
    print(f"\n{row.full_name}")
    print(f"  industries in profile: {', '.join(profile.get('industries', [])) or '-'}")
    print(f"  background families:   {fams}")
    for role in rec["role_detail"]:
        title = role["title"]
        mode, reason = domain_mode(title, profile, role.get("domain_mode"))
        term = normalise_title(title)
        label = (mode or "broad").upper() if term else "NOT SEARCHED"
        print(f"  {label:<12} {title}")
        print(f"               {reason if term else 'Too generic to search.'}")

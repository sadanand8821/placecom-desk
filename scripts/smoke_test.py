import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from placecom.tools.crustdata import Crustdata, CrustdataError

cd = Crustdata()

print("1) Identify (free)")
for domain, matches in cd.identify(["razorpay.com", "practo.com", "meesho.com"]).items():
    name = matches[0]["name"] if matches else "no match"
    flag = "OK" if len(matches) == 1 else f"NEEDS REVIEW ({len(matches)} candidates)"
    print(f"   {domain}: {name} [{flag}]")

print("2) Job count for Razorpay product managers (needs credits)")
try:
    print(json.dumps(cd.job_count(897127, "Product Manager", since="2026-09-01"), indent=2)[:1500])
except CrustdataError as e:
    print("   ", e)

print("3) Calls made")
for call in cd.calls:
    print("   ", call)
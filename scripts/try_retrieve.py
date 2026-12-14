import sys, json, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))
from auditra.grounding.retrieve import retrieve_clauses
for q, v in [("carrier delivered 3 days late, was a credit applied", "V01"),
             ("fuel surcharge is higher than allowed", "V03")]:
    print("\nQ:", q, v)
    for r in retrieve_clauses(q, v):
        print(" ", round(r["score"], 2), r["citation"])
d = json.load(open("data/clauses.json"))
print("\nClauses 9/10 of V01:")
for c in d:
    if c["vendor_id"] == "V01" and c["clause_no"] in ("9", "10"):
        print(c["content"])

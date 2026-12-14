import json, re, pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "clauses.json"

CLAUSE = re.compile(r"^(\d+)\.\s+([A-Z][A-Z0-9 /&,\-]+)\s*$")
SCHED = re.compile(r"^(SCHEDULE\s+[A-Z])\b.*$", re.I)

chunks = []
for path in sorted((ROOT / "data" / "contracts").glob("V*.txt")):
    vendor_id = path.stem
    lines = path.read_text(encoding="utf-8").splitlines()
    text = "\n".join(lines)
    contract_no = re.search(r"Contract No:\s*(\S+)", text).group(1)
    vendor_name = re.search(r'and\s+(.+?)\s+\("Carrier"\)', text).group(1)

    cur = None
    def flush():
        if cur and cur["body"].strip():
            body = " ".join(cur["body"].split())
            cur["content"] = (
                f"[{vendor_id} | {vendor_name} | {contract_no}] "
                f"Clause {cur['clause_no']} - {cur['title']}: {body}"
            )
            chunks.append({
                "id": f"{vendor_id}-{cur['clause_no'].replace(' ', '').replace('.', '')}",
                "vendor_id": vendor_id,
                "vendor_name": vendor_name,
                "contract_no": contract_no,
                "clause_no": cur["clause_no"],
                "title": cur["title"],
                "content": cur["content"],
            })

    for line in lines:
        m, s = CLAUSE.match(line), SCHED.match(line.strip())
        if m:
            flush()
            cur = {"clause_no": m.group(1), "title": m.group(2).strip().title(), "body": ""}
        elif s:
            flush()
            cur = {"clause_no": s.group(1).title(), "title": line.strip().title(), "body": ""}
        elif cur is not None:
            cur["body"] += line + "\n"
    flush()

OUT.write_text(json.dumps(chunks, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"{len(chunks)} chunks -> {OUT}")
by_v = {}
for c in chunks:
    by_v.setdefault(c["vendor_id"], []).append(c["clause_no"])
for v, cl in by_v.items():
    print(v, cl)
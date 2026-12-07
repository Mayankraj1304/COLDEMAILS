"""Validate the manually curated seed CSV without crawling external sites.

Run from backend: python -m app.seed.validate_startups
Each record should be checked against its linked public source before editing.
"""
import csv
from pathlib import Path

SEED = Path(__file__).with_name("startups.csv")
REQUIRED = {"company", "sector", "city", "website", "domain", "description",
            "founder", "role", "company_source", "person_source"}

def main():
    with SEED.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise SystemExit("Missing columns: " + ", ".join(sorted(missing)))
        rows = list(reader)
    errors = []
    for line, row in enumerate(rows, 2):
        for field in ("company", "website", "company_source"):
            if not row.get(field, "").strip():
                errors.append(f"Line {line}: missing {field}")
        if row.get("founder") and (not row.get("role") or not row.get("person_source")):
            errors.append(f"Line {line}: founder row needs role and person source")
        for field in ("website", "company_source", "person_source"):
            value = row.get(field, "").strip()
            if value and not value.startswith("https://"):
                errors.append(f"Line {line}: {field} must be https:// or blank")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Validated {len(rows)} source-linked rows across {len({r['company'] for r in rows})} companies.")

if __name__ == "__main__":
    main()

"""Generate synthetic claims data with realistic, deliberate defects."""
import csv
import os
import random
from datetime import date, timedelta

ICD10 = [
    ("E11.9", "Type 2 diabetes mellitus without complications"),
    ("I10", "Essential (primary) hypertension"),
    ("J45.909", "Unspecified asthma, uncomplicated"),
    ("M54.5", "Low back pain"),
    ("K21.9", "Gastro-oesophageal reflux disease"),
    ("F41.1", "Generalised anxiety disorder"),
    ("N18.3", "Chronic kidney disease, stage 3"),
    ("J18.9", "Pneumonia, unspecified organism"),
]

PLANS = ["BRONZE", "SILVER", "GOLD", "PLATINUM"]
REGIONS = ["SOUTH", "NORTH", "WEST", "EAST"]


def generate(out_dir, n_claims=5000, n_members=400, seed=42):
    rng = random.Random(seed)
    os.makedirs(out_dir, exist_ok=True)

    # ---- members, with plan changes over time (feeds the SCD2 dimension) ----
    members = []
    for m in range(1, n_members + 1):
        mid = "M%05d" % m
        start = date(2024, 1, 1) + timedelta(days=rng.randint(0, 120))
        plan = rng.choice(PLANS)
        region = rng.choice(REGIONS)
        dob_year = rng.randint(1940, 2005)
        # 25% of members change plan mid-period -> a second SCD2 version
        if rng.random() < 0.25:
            switch = start + timedelta(days=rng.randint(90, 330))
            members.append({
                "member_id": mid, "first_name": "First%d" % m, "last_name": "Last%d" % m,
                "dob": "%d-06-15" % dob_year, "region": region, "plan": plan,
                "effective_from": start.isoformat(), "effective_to": switch.isoformat(),
            })
            members.append({
                "member_id": mid, "first_name": "First%d" % m, "last_name": "Last%d" % m,
                "dob": "%d-06-15" % dob_year, "region": region,
                "plan": rng.choice([p for p in PLANS if p != plan]),
                "effective_from": switch.isoformat(), "effective_to": "",
            })
        else:
            members.append({
                "member_id": mid, "first_name": "First%d" % m, "last_name": "Last%d" % m,
                "dob": "%d-06-15" % dob_year, "region": region, "plan": plan,
                "effective_from": start.isoformat(), "effective_to": "",
            })

    providers = [{
        "provider_id": "P%04d" % p,
        "provider_name": "Provider %d" % p,
        "specialty": rng.choice(["CARDIOLOGY", "GENERAL", "ENDOCRINOLOGY", "PULMONOLOGY"]),
        "npi": "%010d" % rng.randint(1000000000, 9999999999),
    } for p in range(1, 121)]

    # ---- claims, with injected defects ----
    member_ids = sorted({m["member_id"] for m in members})
    provider_ids = [p["provider_id"] for p in providers]
    claims = []
    for c in range(1, n_claims + 1):
        cid = "C%07d" % c
        service = date(2025, 1, 1) + timedelta(days=rng.randint(0, 364))
        allowed = round(rng.uniform(40, 4200), 2)
        paid = round(allowed * rng.uniform(0.55, 1.0), 2)
        row = {
            "claim_id": cid,
            "member_id": rng.choice(member_ids),
            "provider_id": rng.choice(provider_ids),
            "service_date": service.isoformat(),
            "diagnosis_code": rng.choice(ICD10)[0],
            "billed_amount": "%.2f" % round(allowed * rng.uniform(1.0, 1.6), 2),
            "allowed_amount": "%.2f" % allowed,
            "paid_amount": "%.2f" % paid,
            "claim_status": rng.choice(["PAID", "PAID", "PAID", "DENIED", "PENDING"]),
        }
        roll = rng.random()
        if roll < 0.020:                      # non-ISO date format
            row["service_date"] = service.strftime("%d/%m/%Y")
        elif roll < 0.035:                    # currency symbol inside the amount
            row["paid_amount"] = "$%.2f" % paid
        elif roll < 0.050:                    # unknown member (referential break)
            row["member_id"] = "M99999"
        elif roll < 0.065:                    # diagnosis code outside the reference set
            row["diagnosis_code"] = "Z99.999"
        elif roll < 0.075:                    # reversal stored as a negative amount
            row["paid_amount"] = "-%.2f" % paid
            row["claim_status"] = "REVERSED"
        elif roll < 0.085:                    # paid more than allowed
            row["paid_amount"] = "%.2f" % round(allowed * 1.2, 2)
        claims.append(row)

    # duplicate rows, as a re-run export would produce
    dupes = rng.sample(claims, int(n_claims * 0.03))
    claims.extend([dict(d) for d in dupes])
    rng.shuffle(claims)

    _write(os.path.join(out_dir, "members.csv"), members)
    _write(os.path.join(out_dir, "providers.csv"), providers)
    _write(os.path.join(out_dir, "claims.csv"), claims)
    _write(os.path.join(out_dir, "icd10_reference.csv"),
           [{"code": c, "description": d} for c, d in ICD10])
    return {"members": len(members), "providers": len(providers), "claims_raw": len(claims)}


def _write(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

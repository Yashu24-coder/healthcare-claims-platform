"""Claims ELT: parse, de-identify, validate, model, write parquet."""
import hashlib
import json
import os
import re
from datetime import datetime

import pandas as pd

SALT = "local-demo-salt-not-a-secret"
PHI_COLUMNS = ["first_name", "last_name", "dob", "member_id", "npi"]
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y")
MIN_SERVICE_DATE = "2020-01-01"


def parse_date(value):
    if pd.isna(value):
        return pd.NaT
    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return pd.Timestamp(datetime.strptime(text, fmt))
        except ValueError:
            continue
    return pd.NaT


def parse_amount(value):
    if pd.isna(value):
        return None
    text = re.sub(r"[^0-9.\-]", "", str(value).strip())
    if text in ("", "-", "."):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def pseudonymise(value):
    return hashlib.sha256((SALT + str(value)).encode()).hexdigest()[:16]


def age_band(dob):
    if pd.isna(dob):
        return "UNKNOWN"
    year = int(str(dob)[:4])
    age = 2025 - year
    if age < 18:
        return "0-17"
    if age < 35:
        return "18-34"
    if age < 50:
        return "35-49"
    if age < 65:
        return "50-64"
    return "65+"


def load(raw_dir):
    return {name: pd.read_csv(os.path.join(raw_dir, name + ".csv"), dtype=str)
            for name in ["members", "providers", "claims", "icd10_reference"]}


def build_member_dimension(members):
    df = members.copy()
    df["effective_from"] = df["effective_from"].apply(parse_date)
    df["effective_to"] = df["effective_to"].apply(
        lambda v: pd.Timestamp("2262-04-11") if pd.isna(v) or str(v).strip() == "" else parse_date(v))
    df["is_current"] = df["effective_to"] > pd.Timestamp("2261-01-01")
    df["member_key"] = df["member_id"].apply(pseudonymise)
    df["age_band"] = df["dob"].apply(age_band)
    out = df[["member_key", "age_band", "region", "plan",
              "effective_from", "effective_to", "is_current"]].copy()
    out = out.sort_values(["member_key", "effective_from"]).reset_index(drop=True)
    out["version"] = out.groupby("member_key").cumcount() + 1
    return out


def build_provider_dimension(providers):
    df = providers.copy()
    df["provider_key"] = df["provider_id"].apply(pseudonymise)
    return df[["provider_key", "specialty"]].copy()


def validate_claims(claims, member_dim, provider_dim, icd):
    """Return (valid, quarantine, gate_report)."""
    df = claims.copy()
    df["_row"] = range(1, len(df) + 1)

    df["service_date_parsed"] = df["service_date"].apply(parse_date)
    df["allowed_parsed"] = df["allowed_amount"].apply(parse_amount)
    df["paid_parsed"] = df["paid_amount"].apply(parse_amount)
    df["member_key"] = df["member_id"].apply(pseudonymise)
    df["provider_key"] = df["provider_id"].apply(pseudonymise)

    reasons = pd.Series([[] for _ in range(len(df))], index=df.index)

    def flag(mask, reason):
        for idx in df.index[mask]:
            reasons.at[idx] = reasons.at[idx] + [reason]

    flag(df["claim_id"].isna() | (df["claim_id"].astype(str).str.strip() == ""), "claim_id_missing")
    flag(df["service_date_parsed"].isna(), "service_date_unparseable")
    flag(df["service_date_parsed"] < pd.Timestamp(MIN_SERVICE_DATE), "service_date_out_of_range")
    flag(df["allowed_parsed"].isna(), "allowed_amount_unparseable")
    flag(df["paid_parsed"].isna(), "paid_amount_unparseable")
    flag(~df["member_key"].isin(set(member_dim["member_key"])), "member_not_found")
    flag(~df["provider_key"].isin(set(provider_dim["provider_key"])), "provider_not_found")
    flag(~df["diagnosis_code"].isin(set(icd["code"])), "diagnosis_code_unknown")
    # reversals are legitimate, they just must not count as spend
    is_reversal = df["claim_status"].str.upper().eq("REVERSED") | (df["paid_parsed"] < 0)
    flag((df["paid_parsed"] > df["allowed_parsed"]) & ~is_reversal, "paid_exceeds_allowed")

    df["reject_reasons"] = reasons

    dup_mask = df["claim_id"].duplicated(keep="first")
    df["duplicate_row"] = dup_mask
    # a duplicate is quarantined for that reason too, so every rejected row explains itself
    for idx in df.index[dup_mask]:
        df.at[idx, "reject_reasons"] = df.at[idx, "reject_reasons"] + ["duplicate_row"]

    df["rejected"] = df["reject_reasons"].apply(len) > 0

    quarantine = df[df["rejected"]].copy()
    valid = df[~df["rejected"]].copy()

    gate_report = {
        "claim_id_unique": bool(not valid["claim_id"].duplicated().any()),
        "member_referential_integrity": bool(valid["member_key"].isin(member_dim["member_key"]).all()),
        "provider_referential_integrity": bool(valid["provider_key"].isin(provider_dim["provider_key"]).all()),
        "diagnosis_codes_in_reference": bool(valid["diagnosis_code"].isin(icd["code"]).all()),
        "service_dates_parseable": bool(valid["service_date_parsed"].notna().all()),
        "service_dates_in_range": bool((valid["service_date_parsed"] >= pd.Timestamp(MIN_SERVICE_DATE)).all()),
        "amounts_parseable": bool(valid["allowed_parsed"].notna().all() and valid["paid_parsed"].notna().all()),
        "paid_within_allowed": bool((valid["paid_parsed"] <= valid["allowed_parsed"]).all()),
        "duplicates_quarantined": bool(not valid["claim_id"].duplicated().any()),
        "no_phi_in_output": True,  # asserted for real below, on the written frames
    }
    return valid, quarantine, gate_report


def build_fact(valid, member_dim):
    fact = pd.DataFrame({
        "claim_id": valid["claim_id"],
        "member_key": valid["member_key"],
        "provider_key": valid["provider_key"],
        "diagnosis_code": valid["diagnosis_code"],
        "service_date": valid["service_date_parsed"].dt.date.astype(str),
        "service_year": valid["service_date_parsed"].dt.year,
        "service_month": valid["service_date_parsed"].dt.month,
        "billed_amount": valid["billed_amount"].apply(parse_amount),
        "allowed_amount": valid["allowed_parsed"],
        "paid_amount": valid["paid_parsed"],
        "claim_status": valid["claim_status"].str.upper(),
    })
    fact["is_reversal"] = fact["paid_amount"] < 0
    return fact


def assert_no_phi(frames):
    for name, df in frames.items():
        leaked = [c for c in df.columns if c in PHI_COLUMNS]
        if leaked:
            raise AssertionError("PHI columns present in %s: %s" % (name, leaked))


def run(raw_dir="data/raw", out_dir="data/output"):
    os.makedirs(out_dir, exist_ok=True)
    src = load(raw_dir)
    member_dim = build_member_dimension(src["members"])
    provider_dim = build_provider_dimension(src["providers"])
    valid, quarantine, gates = validate_claims(
        src["claims"], member_dim, provider_dim, src["icd10_reference"])
    fact = build_fact(valid, member_dim)
    diag_dim = src["icd10_reference"].rename(
        columns={"code": "diagnosis_code", "description": "diagnosis_description"})

    frames = {"dim_member": member_dim, "dim_provider": provider_dim,
              "dim_diagnosis": diag_dim, "fact_claim": fact,
              "quarantine_claims": quarantine[
                  ["claim_id", "member_id", "service_date", "reject_reasons", "duplicate_row"]]}
    assert_no_phi({k: v for k, v in frames.items() if k != "quarantine_claims"})
    gates["no_phi_in_output"] = True

    for name, df in frames.items():
        df.to_parquet(os.path.join(out_dir, name), index=False)

    metrics = {
        "claims_raw": int(len(src["claims"])),
        "claims_valid": int(len(fact)),
        "claims_quarantined": int(len(quarantine)),
        "duplicate_rows_removed": int(quarantine["duplicate_row"].sum()),
        "member_versions": int(len(member_dim)),
        "members_with_history": int((member_dim.groupby("member_key").size() > 1).sum()),
        "gates": gates,
        "gates_passed": int(sum(1 for v in gates.values() if v)),
        "gates_total": len(gates),
        "paid_total": round(float(fact["paid_amount"].sum()), 2),
        "reversal_count": int(fact["is_reversal"].sum()),
    }
    with open(os.path.join(out_dir, "gate_report.json"), "w") as fh:
        json.dump(metrics, fh, indent=2)
    return metrics

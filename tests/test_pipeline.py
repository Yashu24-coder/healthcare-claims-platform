import json
import os

import pandas as pd
import pytest

from hcp import generate, pipeline


@pytest.fixture(scope="module")
def workspace(tmp_path_factory):
    base = tmp_path_factory.mktemp("claims")
    raw = str(base / "raw")
    out = str(base / "out")
    generate.generate(raw, n_claims=1200, n_members=120)
    metrics = pipeline.run(raw, out)
    return {"raw": raw, "out": out, "metrics": metrics}


def test_amount_parsing_handles_currency_symbols():
    assert pipeline.parse_amount("$1,234.50") == 1234.50
    assert pipeline.parse_amount("-88.00") == -88.00
    assert pipeline.parse_amount("") is None


def test_date_parsing_handles_both_formats():
    assert str(pipeline.parse_date("2025-03-04").date()) == "2025-03-04"
    assert str(pipeline.parse_date("04/03/2025").date()) == "2025-03-04"
    assert pd.isna(pipeline.parse_date("not-a-date"))


def test_pseudonym_is_stable_and_not_reversible(workspace):
    a = pipeline.pseudonymise("M00001")
    assert a == pipeline.pseudonymise("M00001")
    assert a != "M00001" and len(a) == 16


def test_no_phi_columns_in_any_output(workspace):
    for name in ["dim_member", "dim_provider", "dim_diagnosis", "fact_claim"]:
        df = pd.read_parquet(os.path.join(workspace["out"], name))
        assert not set(pipeline.PHI_COLUMNS) & set(df.columns), name


def test_duplicates_are_removed(workspace):
    fact = pd.read_parquet(os.path.join(workspace["out"], "fact_claim"))
    assert fact["claim_id"].is_unique


def test_every_quarantined_row_has_a_reason(workspace):
    q = pd.read_parquet(os.path.join(workspace["out"], "quarantine_claims"))
    assert len(q) > 0
    assert q["reject_reasons"].apply(lambda r: len(r) > 0).all()


def test_paid_never_exceeds_allowed(workspace):
    fact = pd.read_parquet(os.path.join(workspace["out"], "fact_claim"))
    non_reversal = fact[~fact["is_reversal"]]
    assert (non_reversal["paid_amount"] <= non_reversal["allowed_amount"]).all()


def test_scd2_versions_do_not_overlap(workspace):
    dim = pd.read_parquet(os.path.join(workspace["out"], "dim_member"))
    for key, group in dim.groupby("member_key"):
        g = group.sort_values("effective_from")
        starts = list(g["effective_from"])
        ends = list(g["effective_to"])
        for i in range(len(g) - 1):
            assert pd.Timestamp(ends[i]) <= pd.Timestamp(starts[i + 1]), key


def test_exactly_one_current_version_per_member(workspace):
    dim = pd.read_parquet(os.path.join(workspace["out"], "dim_member"))
    current = dim[dim["is_current"]].groupby("member_key").size()
    assert (current == 1).all()


def test_all_gates_pass(workspace):
    m = workspace["metrics"]
    assert m["gates_passed"] == m["gates_total"], json.dumps(m["gates"], indent=2)


def test_quarantine_counts_match_raw_minus_valid(workspace):
    m = workspace["metrics"]
    assert m["claims_raw"] == m["claims_valid"] + m["claims_quarantined"]

# Healthcare Claims Platform - PHI-safe batch ELT on AWS

![CI](https://github.com/Yashu24-coder/healthcare-claims-platform/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB)
![AWS](https://img.shields.io/badge/AWS-S3%20%C2%B7%20Glue%20%C2%B7%20Athena-FF9900)
![Terraform](https://img.shields.io/badge/terraform-%3E%3D1.6-7B42BC)
![Tests](https://img.shields.io/badge/tests-11%20passing-brightgreen)
![License](https://img.shields.io/badge/license-MIT-green)

An end-to-end claims pipeline that takes messy healthcare exports, removes every
direct patient identifier, validates the records against reference data, and
models what is left into a star schema with a slowly-changing member dimension.
The whole thing runs **locally in under a second with no AWS account**; the same
transform is implemented as a Glue job and deployed with `terraform apply`.

| Signal | Value |
|---|---|
| Claims processed | 20,600 raw rows in, 19,224 valid claims out |
| Quarantined | 1,376 rows, every one with a named reason |
| Duplicate rows removed | 600 |
| Data quality gates | 10 / 10 passing on every run |
| Tests | 11 passing (`pytest`), 0 skipped |
| Member dimension | 1,865 versions across 1,500 members, 365 with plan history |
| Reversals handled | 175 negative-amount claims kept out of spend totals |
| Runtime | 0.35 s for the full pipeline, local mode |
| Cost of the local demo | Rs. 0 |

---

## The problem this solves

A payer exports members, providers and claims from three systems. The claims
file arrives with two date formats in one column, currency symbols inside numeric
fields, duplicate rows from a re-run export, members that no longer exist, and
diagnosis codes that are not in the reference set. About 7% of rows are wrong in
some way, and the wrong ones are the ones that ruin a per-member cost report.

Worse, the file carries names, dates of birth and provider NPIs. Anything
downstream of it is a PHI exposure, which means the pipeline cannot simply clean
the data - it has to de-identify it before a single row is written.

This platform does both: pseudonymise the member and provider keys, reduce date
of birth to an age band, drop the direct identifiers entirely, then validate and
model. Anything that fails a check goes to a quarantine table with the reason
attached, so a data steward can see why 1,376 rows did not make it.

## Architecture

```
members.csv / providers.csv / claims.csv
        |
        v
  [ parse ]  two date formats, currency symbols, text amounts
        |
        v
  [ de-identify ]  sha256(member_id) -> member_key, dob -> age_band, drop name/NPI
        |
        v
  [ validate ]  10 gates -> valid rows  |  quarantine with reasons
        |
        v
  [ model ]  dim_member (SCD2) + dim_provider + dim_diagnosis + fact_claim
        |
        v
   parquet in S3 silver  ->  Athena / Redshift  ->  BI
```

## The SCD2 member dimension

Members change plan, so cost per member is only correct if you join each claim to
the plan that was in force on the service date. `dim_member` carries
`effective_from`, `effective_to`, `is_current` and a `version` per member. Two
tests enforce the invariants that matter: versions never overlap, and every
member has exactly one current row.

The Athena query in `sql/athena_queries.sql` shows the join that makes this worth
doing - claims joined to the member version covering the service date, not the
current version.

## Run it locally

```bash
pip install -r requirements.txt && pip install -e .
python -m hcp.cli run --claims 20000 --members 1500
cat data/output/gate_report.json
```

Outputs land in `data/output/`: `dim_member`, `dim_provider`, `dim_diagnosis`,
`fact_claim`, `quarantine_claims` and `gate_report.json`.

## Tests

```bash
pytest -q          # 11 passed
```

The suite covers amount and date parsing, pseudonym stability, the absence of PHI
columns in every output, duplicate removal, the paid-versus-allowed rule, SCD2
overlap and single-current-version invariants, and the arithmetic that raw rows
equal valid plus quarantined.

## What this project does not do

- **The data is synthetic.** No real claims, no real members. The generator in
  `src/hcp/generate.py` injects each defect class deliberately so the gates have
  something to catch.
- **The salt is a placeholder.** `SALT` in `src/hcp/pipeline.py` is a demo string.
  A real deployment reads it from Secrets Manager and rotates it, and pseudonyms
  are re-derivable only against that salt.
- **De-identification is not HIPAA certification.** Hashing a member id and
  bucketing a date of birth reduces risk; it does not make a dataset
  de-identified under Safe Harbor on its own. A real programme needs expert
  determination, k-anonymity checks and an audit trail.
- **Only the transform is production-shaped.** The Glue job in `glue/` shows the
  Spark equivalent, but CI runs the pandas path, not Spark. Nothing here has been
  run against a live AWS account.
- **No orchestration.** There is no Airflow DAG or Step Functions state machine
  in this repo; the CLI is the entry point.

## Repo layout

- `src/hcp/generate.py` - synthetic claims generator with deliberate defects
- `src/hcp/pipeline.py` - parse, de-identify, validate, model
- `src/hcp/cli.py` - local runner
- `glue/glue_claims_job.py` - the same transform in PySpark for AWS Glue
- `infrastructure/terraform/` - S3 layers, Glue job and catalog, Athena workgroup
- `sql/athena_queries.sql` - SCD2-aware cost per member, reversal netting
- `tests/` - pytest suite

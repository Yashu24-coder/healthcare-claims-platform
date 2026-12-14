"""AWS Glue job: claims CSV in S3 bronze -> de-identified parquet star schema in silver."""
import sys

from awsglue.context import GlueContext
from awsglue.job import Job
from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext
from pyspark.sql import functions as F

args = getResolvedOptions(sys.argv, ["JOB_NAME", "bronze_path", "silver_path"])
sc = SparkContext()
glue = GlueContext(sc)
spark = glue.spark_session
job = Job(glue)
job.init(args["JOB_NAME"], args)

SALT = "set-me-from-secrets-manager"
PHI = ["first_name", "last_name", "dob", "npi"]

claims = spark.read.option("header", True).csv(args["bronze_path"] + "/claims/")
members = spark.read.option("header", True).csv(args["bronze_path"] + "/members/")

# parse dates that arrive in two formats
claims = claims.withColumn(
    "service_date_parsed",
    F.coalesce(
        F.to_date("service_date", "yyyy-MM-dd"),
        F.to_date("service_date", "dd/MM/yyyy"),
    ),
)
claims = claims.withColumn(
    "paid_amount_num", F.regexp_replace("paid_amount", "[^0-9.\\-]", "").cast("double"))

# de-identify: pseudonymise keys, drop direct identifiers
claims = claims.withColumn("member_key", F.sha2(F.concat(F.lit(SALT), F.col("member_id")), 256).substr(1, 16))
members = members.withColumn("member_key", F.sha2(F.concat(F.lit(SALT), F.col("member_id")), 256).substr(1, 16))
for c in PHI:
    if c in claims.columns:
        claims = claims.drop(c)

valid = (claims
         .filter(F.col("service_date_parsed").isNotNull())
         .filter(F.col("paid_amount_num").isNotNull())
         .dropDuplicates(["claim_id"]))

fact = valid.select(
    "claim_id", "member_key", "provider_id", "diagnosis_code",
    F.col("service_date_parsed").alias("service_date"),
    F.date_format("service_date_parsed", "yyyy").cast("int").alias("service_year"),
    "allowed_amount", "paid_amount_num", "claim_status")

fact.write.mode("overwrite").partitionBy("service_year").parquet(args["silver_path"] + "/fact_claim/")
members.drop(*[c for c in PHI if c in members.columns]).write.mode("overwrite").parquet(
    args["silver_path"] + "/dim_member/")

job.commit()

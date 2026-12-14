-- Cost per member per year, using the SCD2 dimension as of the service date
SELECT
    f.service_year,
    m.plan,
    COUNT(*)                    AS claims,
    ROUND(SUM(f.paid_amount), 2) AS paid_total,
    ROUND(AVG(f.paid_amount), 2) AS paid_avg
FROM fact_claim f
JOIN dim_member m
  ON f.member_key = m.member_key
 AND DATE(f.service_date) BETWEEN m.effective_from AND m.effective_to
GROUP BY 1, 2
ORDER BY 1, 4 DESC;

-- Reversals by month, to confirm they net out rather than inflate spend
SELECT
    service_year,
    service_month,
    SUM(CASE WHEN is_reversal THEN paid_amount ELSE 0 END) AS reversal_total,
    SUM(CASE WHEN NOT is_reversal THEN paid_amount ELSE 0 END) AS paid_total
FROM fact_claim
GROUP BY 1, 2
ORDER BY 1, 2;

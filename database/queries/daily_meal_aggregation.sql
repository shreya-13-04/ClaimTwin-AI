-- Daily meal expense aggregation per employee per calendar day.
-- Reusable in the deterministic compliance engine to evaluate cross-claim daily meal limits
-- entirely in SQL without iterating over claims in Python.
-- Excludes rejected claims so previously denied claims do not block valid resubmissions.

SELECT
    e.employee_id,
    e.employee_code,
    e.grade,
    b.bill_date,
    COUNT(b.bill_id) AS meal_bill_count,
    COALESCE(SUM(b.amount), 0.00) AS total_meal_amount
FROM bills AS b
INNER JOIN claims AS c
    ON c.claim_id = b.claim_id
INNER JOIN employees AS e
    ON e.employee_id = c.employee_id
WHERE LOWER(b.category) IN ('meal', 'meals')
  AND c.status <> 'rejected'
GROUP BY
    e.employee_id,
    e.employee_code,
    e.grade,
    b.bill_date
ORDER BY
    e.employee_code ASC,
    b.bill_date ASC;

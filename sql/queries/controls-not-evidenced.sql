-- Which Controls were not Evidenced at $as_of?
-- One row per allowlisted Control that is not. 'No Evidence': no record at or before $as_of is stamped with it
-- (empty date). 'Lapsed': the latest such record is more than 90 days before $as_of, as in core.evidence.
-- Only a record's stamped controls[] counts; Control Map links are not read (AD-6).
SELECT
    allowlisted.control AS control,
    CASE WHEN max(ledger.recorded_at) IS NULL THEN 'No Evidence' ELSE 'Lapsed' END AS status,
    max(ledger.recorded_at) AS latest_recorded_at
FROM controls AS allowlisted
LEFT JOIN ledger
    ON ledger.recorded_at <= $as_of AND list_contains(ledger.controls, allowlisted.control)
GROUP BY allowlisted.control
HAVING max(ledger.recorded_at) IS NULL OR max(ledger.recorded_at) < $as_of - INTERVAL 90 DAY
ORDER BY control;

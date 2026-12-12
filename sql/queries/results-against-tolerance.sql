-- For each Business Service, how did its latest Results at or before $as_of compare with its Impact Tolerance?
-- One row per Business Service and Component with a Result. "Latest" is the greatest (recorded_at, record_id),
-- as in core.status, however old. An aborted Result's Disruption Duration is a lower bound (at-least).
SELECT
    result.business_service AS business_service,
    result.component AS component,
    record_id,
    recorded_at,
    result.disruption_duration_s AS disruption_duration_s,
    CASE WHEN result.aborted THEN 'at-least' ELSE 'measured' END AS disruption_bound,
    result.impact_tolerance_s AS impact_tolerance_s,
    result.passed AS passed,
    result.aborted AS aborted
FROM (
    SELECT record_id, recorded_at, unnest(body.results) AS result
    FROM ledger
    WHERE kind = 'experiment' AND recorded_at <= $as_of
)
QUALIFY row_number() OVER (
    PARTITION BY result.business_service, result.component ORDER BY recorded_at DESC, record_id DESC
) = 1
ORDER BY business_service, component;

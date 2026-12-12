-- What was the latest Experiment on each target Component, at or before $as_of?
-- One row per Component. "Latest" is the greatest (recorded_at, record_id), as in core.status.
SELECT
    body.target_component AS target_component,
    record_id,
    recorded_at,
    body.fault_type AS fault_type,
    body.aborted AS aborted
FROM ledger
WHERE kind = 'experiment' AND recorded_at <= $as_of
QUALIFY row_number() OVER (PARTITION BY body.target_component ORDER BY recorded_at DESC, record_id DESC) = 1
ORDER BY target_component;

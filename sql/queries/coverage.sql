-- What is Coverage at $as_of, per Business Service and overall?
-- One row per Business Service with a Critical Dependency, then one row '(overall)': how many of its Critical
-- Dependencies are Passing, out of all of them in the graph file, as in core.status. Passing: the latest Result
-- for the pair, by (recorded_at, record_id), passed, is not aborted and is at most 90 days old at $as_of.
-- The graph file is the one named by the session variable `graph`.
WITH graph_file AS (
    -- An empty file, a missing list and a second document would otherwise read as no Dependencies.
    SELECT coalesce(
        (
            SELECT CASE WHEN count(*) = 1 THEN any_value(dependencies) END
            FROM read_json(
                getvariable('graph'), format = 'unstructured', records = true, hive_partitioning = false,
                columns = {'dependencies': 'STRUCT(business_service VARCHAR, component VARCHAR, critical BOOLEAN)[]'}
            )
        ),
        error(getvariable('graph') || ': not one graph with a dependencies list')
    ) AS dependencies
),
critical AS (
    SELECT dependency.business_service AS business_service, dependency.component AS component
    FROM (SELECT unnest(dependencies) AS dependency FROM graph_file)
    WHERE dependency.critical
),
latest AS (
    SELECT recorded_at, result.business_service AS business_service, result.component AS component,
        result.passed AS passed, result.aborted AS aborted
    FROM (
        SELECT record_id, recorded_at, unnest(body.results) AS result
        FROM ledger
        WHERE kind = 'experiment' AND recorded_at <= $as_of
    )
    QUALIFY row_number() OVER (
        PARTITION BY result.business_service, result.component ORDER BY recorded_at DESC, record_id DESC
    ) = 1
)
SELECT
    CASE WHEN grouping(critical.business_service) = 1 THEN '(overall)' ELSE critical.business_service END
        AS business_service,
    count(*) FILTER (
        WHERE latest.passed AND NOT latest.aborted AND latest.recorded_at >= $as_of - INTERVAL 90 DAY
    ) AS passing,
    count(*) FILTER (WHERE critical.component IS NOT NULL) AS total
FROM critical
LEFT JOIN latest USING (business_service, component)
GROUP BY GROUPING SETS ((critical.business_service), ())
ORDER BY grouping(critical.business_service), critical.business_service;

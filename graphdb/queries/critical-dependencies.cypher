// Critical Dependencies: every Component $business_service depends on, and whether critically.
// Its entry point (always included) reaches the Component over CALLS without entering a
// Component the service does not call. Cycle-safe: relationship-unique paths, then DISTINCT.
MATCH (bs:BusinessService {id: $business_service})-[:ENTERS]->(e:Component)
MATCH p = (e)-[:CALLS*0..]->(c:Component)
WHERE none(n IN nodes(p)[1..] WHERE (bs)-[:DOES_NOT_CALL]->(n))
WITH DISTINCT bs, c
OPTIONAL MATCH (bs)-[nc:NONCRITICAL]->(c)
RETURN c.id AS component, nc IS NULL AS critical, nc.reason AS noncritical_reason
ORDER BY component

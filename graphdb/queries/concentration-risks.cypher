// Concentration Risks: the Components two or more Business Services critically depend on.
// Same reachability as critical-dependencies.cypher, for every Business Service at once.
MATCH (bs:BusinessService)-[:ENTERS]->(e:Component)
MATCH p = (e)-[:CALLS*0..]->(c:Component)
WHERE none(n IN nodes(p)[1..] WHERE (bs)-[:DOES_NOT_CALL]->(n))
WITH DISTINCT bs, c
WHERE NOT EXISTS { MATCH (bs)-[:NONCRITICAL]->(c) }
WITH c, count(bs) AS business_services
WHERE business_services >= 2
RETURN c.id AS component, business_services
ORDER BY component

// Blast Radius: the Business Services that depend on $component, critically or not.
// A Business Service's entry point reaches the Component over CALLS without passing through
// a Component the service does not call. Cycle-safe: relationship-unique paths.
MATCH (c:Component {id: $component})
MATCH (bs:BusinessService)-[:ENTERS]->(e:Component)
WHERE e = c OR EXISTS {
  MATCH p = (e)-[:CALLS*1..]->(c)
  WHERE none(n IN nodes(p)[1..] WHERE (bs)-[:DOES_NOT_CALL]->(n))
}
RETURN DISTINCT bs.id AS id
ORDER BY id

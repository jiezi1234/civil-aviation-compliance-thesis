// 在项目 Neo4j Browser 的 neo4j 库中逐段执行。以下是只读的图结构演示。
// 仅查看当前开发版本的关系。条件与款项的通用判定、原文回查由问答服务完成。

// 1. 关系分布。相同的两条条文之间可以有多个不同位置的引用。
MATCH (a:Clause)-[r]->(b:Clause)
WHERE r.caac_import = 'caac-clause-links-v1'
RETURN type(r) AS relation, r.rule AS extraction_rule,
       count(r) AS links, count(DISTINCT a) AS starts, count(DISTINCT b) AS ends
ORDER BY links DESC;

// 2. 备案办法第十四条经管理规定第八十三条到四个不同的条款。
MATCH p=(a:Clause {caac_key:'caac-gfxwj-20240809_224989:F001:57d11a80fdac:U00019'})
        -[:REFERS_TO]->(b:Clause)-[:REFERS_TO]->(c:Clause)
WHERE all(r IN relationships(p) WHERE r.caac_import='caac-clause-links-v1')
  AND a<>c
RETURN p, [r IN relationships(p) | r.quote] AS quotes;

// 3. 禁烟规定。同一版本三跳，第二跳和第三跳均有限定项。
MATCH p=(a:Clause {caac_key:'caac-mhgz-20151102_8550:F001:b5e2e2586410:U00013'})
        -[:REFERS_TO*3]->(d:Clause {caac_key:'caac-mhgz-20151102_8550:F001:b5e2e2586410:U00004'})
WHERE all(r IN relationships(p) WHERE r.caac_import='caac-clause-links-v1')
  AND all(n IN nodes(p) WHERE single(m IN nodes(p) WHERE m=n))
RETURN p, [r IN relationships(p) | r.qualifier] AS scope,
       [r IN relationships(p) | r.quote] AS quotes;

// 4. 外来物损伤事件。显示两个互斥的业务候选分支，不能同时用于同一个案。
// 第十四条和第十五条各自通向第十七条。选择分支前必须核对 events 条件。
MATCH p=(a:Clause {caac_key:'caac-mhgz-20251201_229272:F001:2749719fb76a:U00078'})
        -[:REFINES_PROCEDURE]->(b:Clause)-[:SPECIFIES_DEADLINE]->(c:Clause)
        -[:REFINES_PROCEDURE]->(d:Clause)
WHERE all(r IN relationships(p) WHERE r.caac_import='caac-clause-links-v1'
          AND r.review_status='pending' AND r.published=false)
RETURN p, [r IN relationships(p) | r.conditions] AS events,
       [r IN relationships(p) | r.reason] AS reasons;

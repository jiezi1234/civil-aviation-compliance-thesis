"""Regression tests for the pending D21/D32 graph. All inputs are local."""
from copy import deepcopy
import json
import unittest
import caac_fact_graph as g


class ConversionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files=[g.INPUT/x for x in g.CASES]
        cls.data,cls.report=g.build(cls.files)
        cls.nodes={x["node_id"]:x for x in cls.data["nodes"]}
        cls.edges=cls.data["edges"]
        cls.ev={x["evidence_id"]:x for x in cls.data["evidence"]}
        cls.req={x["attributes"]["action_text"]:x for x in cls.nodes.values()
                 if x["node_type"]=="Requirement"}

    def connections(self,action,kind):
        return [(self.nodes[e["to_node_id"]],e["attributes"]) for e in self.edges
                if e["from_node_id"]==self.req[action]["node_id"] and e["relation_type"]==kind]

    def test_reproducible(self):
        self.assertEqual(g.dump(self.data),g.dump(g.build(self.files[::-1])[0]))
        self.assertEqual(g.SCHEMA.read_bytes(),g.schema_bytes())
        self.assertEqual(len(self.nodes),24)
        self.assertEqual(len(self.edges),25)
        self.assertEqual(len(self.ev),5)
        self.assertEqual(len({e["assertion_id"] for e in self.edges}),len(self.edges))
        self.assertEqual(self.report["unmapped"],[])

    def test_article_and_evidence(self):
        clauses={x["attributes"]["unit_id"]:x["attributes"] for x in self.nodes.values()
                 if x["node_type"]=="ClauseVersion"}
        for item in [*self.nodes.values(),*self.edges]:
            self.assertEqual(item["review_status"],"pending")
            for key in item["evidence_ids"]:
                p=self.ev[key]
                text=clauses[p["unit_id"]]["body_text"]
                self.assertEqual(text[p["start_offset"]:p["end_offset"]],p["quote"])
                self.assertEqual(g.digest(text.encode()),p["body_sha256"])
        for edge in self.edges:
            rule=g.RULES[edge["relation_type"]]
            self.assertEqual(self.nodes[edge["from_node_id"]]["node_type"],rule["from"])
            self.assertIn(self.nodes[edge["to_node_id"]]["node_type"],rule["to"])

    def test_actor_scope(self):
        def actors(verb):
            return {node["attributes"]["name"] for node,_ in self.connections(verb,"RESPONSIBLE")}
        self.assertEqual(actors("报送"),{"机场管理机构","航空运输企业","航空器维修单位"})
        self.assertEqual(actors("上传"),{"机场管理机构"})
        self.assertFalse(actors("填写") or actors("说明"))
        self.assertEqual(self.req["报送"]["attributes"]["channel"],"中国民用航空安全信息系统")
        self.assertFalse(self.connections("报送","NOTIFIES"))
        self.assertNotIn("timing",self.req["上传"]["attributes"])

    def test_one_form_three_uses(self):
        forms=[n["node_id"] for n in self.nodes.values() if n["attributes"].get("name")=="《确认表》"]
        self.assertEqual(len(forms),1)
        uses={e["attributes"]["usage"]:e["attributes"].get("qualifier") for e in self.edges
              if e["to_node_id"]==forms[0]}
        self.assertEqual(uses,{"上传":"签字","填写":"逐项完整","依据":None})

    def test_time(self):
        timing=self.req["作出许可决定"]["attributes"]["timing"]
        self.assertEqual((timing["value"],timing["unit"],timing["source_text"]),(20,"workday","２０个工作日内"))
        self.assertEqual(timing["anchor"],"收到评审报告及军方主管部门对场址的书面意见")
        self.assertNotIn("value",self.req["报送"]["attributes"]["timing"])

    def test_logic(self):
        terms=self.connections("说明","REQUIRES_CONDITION")
        self.assertEqual({n["attributes"]["description"] for n,_ in terms},{"未上传《确认表》","《确认表》填写不完整"})
        self.assertTrue(all(a["logic_path"]==["any:1"] for _,a in terms))
        self.assertEqual(self.connections("报送","REQUIRES_CONDITION"),[])

    def test_reject_unsupported_claims(self):
        a=json.loads(self.files[0].read_bytes())["items"][1]
        span=a["source_span"]
        c=next(n["attributes"] for n in self.nodes.values()
               if n["attributes"].get("unit_id")==span["unit_id"])
        segment={**c,"text":c["body_text"],"start":0,"end":len(c["body_text"])}
        g.check_fact(a,c,segment)
        for part,k,v in [(False,"actors",["航空运输企业"]),(False,"quote","并由某机构上传"),
                         (True,"start",0),(True,"body_sha256","bad"),(True,"unit_id","wrong")]:
            b=deepcopy(a)
            (b["source_span"] if part else b)[k]=v
            with self.assertRaises(ValueError):
                g.check_fact(b,c,segment)

    def test_reject_duplicate_jobs_and_unknown_fields(self):
        with self.assertRaises(ValueError):
            g.build([self.files[0],self.files[0]])
        spec=g.FIELDS["edge_attributes"]["RESPONSIBLE"]
        with self.assertRaises(ValueError):
            g.fields({"source_term":"单位","unknown":1},spec)


if __name__=="__main__":
    unittest.main()

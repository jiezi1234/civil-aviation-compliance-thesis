"""Offline regression checks for the four extraction failure modes."""
from copy import deepcopy
import json
import unittest

import caac_batch as b
import caac_batch_audit as audit
import caac_fact_guard as guard
import caac_fact_graph as graph
import caac_prompt_pilot as p
import caac_technical as tech


class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = b.load_plan()
        cls.jobs = {j["job_id"]:j for j,_ in cls.plan}
        cls.by_sample = {s:j for j,s in cls.plan}
        cls.records = audit.read("任务记录.json")
        cls.baseline,cls.v1 = audit.audit()
        cls.rows,cls.unpaired,cls.numbers = guard.build(cls.plan,cls.records)
        cls.raw = {r["unit_id"]:r for r in map(json.loads,p.SAMPLES.read_text(encoding="utf8").splitlines())}

    def pick(self,s,index=0):
        return next(r for r in self.rows if r["sample_id"]==s and r["index"]==index)

    def test_literal_recheck(self):
        self.assertEqual(len(self.rows),len(self.v1))
        for old,r in zip(self.v1,self.rows):
            self.assertEqual(old["fact"],r["original"])
            self.assertEqual(r["review_status"],"pending")
            if old["evidence"]=="fields_located":
                self.assertFalse(r["errors"])
            if r["errors"]:
                self.assertIn(r["route"],("quarantine","evidence_hold"))
                continue
            f = r["fact"]
            seg = p.targets(self.jobs[r["job_id"]])[f["target"]]
            row = self.raw[seg["unit_id"]]
            graph.check_fact(f,row,seg)
            span = f["source_span"]
            for field in r["support"]["fields"] + r["support"]["objects"]:
                self.assertTrue(field["locations"])
                for a,z in field["locations"]:
                    self.assertTrue(span["start"] <= a < z <= span["end"])
                    self.assertEqual(row["body_text"][a:z],field["text"])
        self.assertEqual(sum(not r["errors"] for r in self.rows),92)

    def test_time_prefix(self):
        q = self.pick("D31")["fact"]["quote"]
        self.assertTrue(q.startswith("技能考核结束后10个工作日内"))
        self.assertNotIn("5年",q)
        self.assertIn("actors[0]",self.pick("D31",1)["errors"])
        self.assertEqual(self.pick("D34")["fact"]["conditions"],["申请人执照技能考核合格"])

    def test_no_cross_sentence_or_hidden_actor(self):
        for separator in ("。","；","，另由乙","，并由","，应当向甲"):
            text = "三日内"+separator+"报送材料。"
            f = dict(self.pick("D31")["fact"],quote="报送材料。",times=["三日内"],actors=[],materials=[],
                     conditions=[],qualifiers=[],focus="报送")
            self.assertIsNone(guard.extend(f,dict(text=text)))
        self.assertFalse(guard.unique("哈哈哈","哈哈"))

    def test_deadline_pair(self):
        r = self.pick("D25",3)
        self.assertEqual(r["fact"]["times"],["事件发生后12小时内","24小时内"])
        self.assertEqual([(x["duration"]["quote"], x["condition"]["quote"]) for x in r["time_pair"]["branches"]],
                         [("12小时内","事件发生在我国境内"),("24小时内","事件发生在我国境外")])
        self.assertNotIn("事件发生在我国境外",r["fact"]["exceptions"])
        self.assertEqual(r["route"],"review")

    def test_narrow_reference_restoration(self):
        self.assertEqual(guard.literal("除非满足本条g)要求","除非满足本条(g)要求"),"除非满足本条(g)要求")
        for q,source in [("不得大于4","不得大于3"),("不得小于5毫米","不得大于5毫米"),
                         ("符合第25.810a) 条","符合第25.810(b) 条")]:
            self.assertEqual(guard.literal(q,source),q)
        repaired = [x for x in self.rows if "reference_layout" in x["changes"]]
        self.assertEqual(len(repaired),2)
        self.assertTrue(all(not x["errors"] for x in repaired))

    def test_context_is_not_a_target(self):
        r = self.pick("D52")
        self.assertEqual(r["route"],"quarantine")
        self.assertEqual(r["foreign_sources"],[self.by_sample["D51"]["targets"][0]["unit_id"]])
        self.assertFalse(r["support"])
        for i in (1,2):
            self.assertNotIn("应当在指定",self.pick("D52",i)["fact"]["quote"])
        self.assertTrue(self.pick("D52",3)["errors"])

    def test_cross_target_copy(self):
        job=deepcopy(self.by_sample["D31"])
        job["targets"].append(self.by_sample["D32"]["targets"][0])
        f=deepcopy(self.pick("D32")["original"])
        self.assertEqual(guard.normalize(f,job)["errors"],["span_mismatch"])
        del f["source_span"]
        self.assertEqual(guard.normalize(f,job)["errors"],["foreign_quote"])
        f["target"]="T2"
        self.assertFalse(guard.normalize(f,job)["errors"])
        f["target"]="T9"
        self.assertEqual(guard.normalize(f,job)["errors"],["unknown_target"])

    def test_review_preserves_both_penalties(self):
        for i in (0,1):
            r=self.pick("D55",i)
            self.assertFalse(r["original"]["conditions"])
            self.assertEqual(r["fact"]["recipients"],["公共航空运输企业"])
            self.assertIn("迟报",r["fact"]["conditions"][0])
            self.assertEqual(r["route"],"review")
            self.assertIn("并处",r["fact"]["quote"])
        self.assertFalse(self.pick("D43")["fact"]["recipients"])
        self.assertIn("中国民用航空安全信息系统",self.pick("D43")["fact"]["qualifiers"])

    def test_prior_changes_not_accepted_blindly(self):
        altered=self.pick("D45",0)
        self.assertTrue(altered["review"]["conflicts"])
        self.assertNotIn("并先经其本国政府通过外交途径对其进行指定",altered["fact"]["qualifiers"])
        r = self.pick("D55")
        prior = deepcopy(r["review"]["prior"])
        prior["actors"]=["不存在的主体"]
        item, decision=guard.protect(prior,r["original"],self.by_sample["D55"],[])
        self.assertFalse(decision["restored"])
        self.assertNotIn("不存在的主体",item["fact"]["actors"])

    def test_reordering_and_ambiguous_anchors(self):
        a,b = [self.pick("D55",i)["fact"] for i in range(2)]
        self.assertEqual(guard.align([a,b],[b,a]),{0:1,1:0})
        self.assertEqual(guard.align([a,a],[a]),{})
        self.assertEqual(sum(x["reason"]=="unpaired_prior" for x in self.unpaired),2)

    def test_technical_role_isolation(self):
        moved = [r for r in self.rows if r["objects"]]
        self.assertEqual(len(moved),6)
        for r in moved:
            self.assertFalse(set(r["objects"]) & set(r["fact"]["actors"]))
        self.assertEqual(self.pick("D32")["fact"]["actors"],["民航局"])
        self.assertFalse(tech.objects(dict(title="适航标准"),dict(kind="要求",actors=["飞机维修单位"],quote="飞机维修单位")))
        self.assertTrue(all(r["fact"]["actors"] for r in self.rows if r["sample_id"]=="D35" and r["fact"]["kind"]=="版本"))

    def test_numbers_have_source(self):
        for n in self.numbers:
            for k in ("evidence","line","heading"):
                if k not in n:
                    continue
                s=n[k]
                self.assertEqual(s["quote"],self.raw[s["unit_id"]]["body_text"][s["start"]:s["end"]])
        cells = {r["object_type"]:r["values"][0] for r in self.numbers if r["kind"]=="capacity"}
        self.assertEqual(cells,dict(A="110",B="75",C="55",I="45",II="40",III="35",IV="9"))
        self.assertEqual([n["operator"] for n in self.numbers if n["kind"]=="smaller_of_pair"],["min"])
        self.assertTrue(any(n.get("values")==["483","510"] and n["unit"]=="毫米" for n in self.numbers))

    def test_operator_and_scope(self):
        a, = [n for n in self.numbers if n["sample_id"]=="D33"]
        self.assertEqual((a["operator"],a["values"]),("<=",["3"]))
        self.assertIn("只有一条旅客过道",a["line"]["quote"])
        self.assertTrue(any(n["evidence"]["quote"]=="等于或小于9 座" and n["operator"]=="<=" for n in self.numbers))
        self.assertFalse(tech.constraints(dict(title="普通管理办法",text="不得超过10毫米")))

    def test_supplemental_spans_are_only_leads(self):
        rows=[x for x in self.rows if x.get("leads")]
        self.assertEqual(len(rows),9)
        for row in rows:
            self.assertEqual(row["route"],"evidence_hold")
            self.assertTrue(row["errors"])
            seg = self.jobs[row["job_id"]]["targets"][0]
            for lead in row["leads"]:
                self.assertTrue(lead["candidates"])
                for loc in lead["candidates"]:
                    t = loc["span"]
                    self.assertEqual(seg["unit_id"],t["unit_id"])
                    self.assertTrue(seg["start"]<=t["start"]<t["end"]<=seg["end"])
                    self.assertEqual(self.raw[t["unit_id"]]["body_text"][t["start"]:t["end"]],t["quote"])
        self.assertNotIn("leads",self.pick("D52"))
        punishment = self.pick("D52",3)["leads"][-1]["candidates"][0]
        self.assertEqual(punishment["amount"]["quote"],"1万元以上3万元以下")
        self.assertTrue(any(len(l["candidates"])>1 for x in rows for l in x["leads"]))

    def test_repeat_without_side_effects(self):
        self.assertEqual(guard.build(self.plan,self.records),(self.rows,self.unpaired,self.numbers))
        self.assertEqual(self.records,audit.read("任务记录.json"))
        rec=deepcopy(self.records[0])
        rec["checked"]["items"][0]["actors"]=["更改"]
        with self.assertRaises(ValueError):
            guard.guard(self.plan[0][0],rec)


if __name__=="__main__":
    unittest.main()

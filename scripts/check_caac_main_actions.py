"""Structure counterexamples, occurrence checks, stage isolation and end-to-end replay."""
from copy import deepcopy
from unittest import TestCase,main
from collections import Counter

import caac_clause_structure as cs
import caac_main_actions as engine
import caac_main_eval as regression


def seg(text,off=23):
    return dict(text=text,start=off,end=off+len(text),body_sha256="body",unit_id="unit",doc_version_id="version")


def parse(text):
    return cs.analyze(seg(text))


def anchors(text):
    return [m["focus"]["text"] for m in parse(text)["anchors"]]


class Structure(TestCase):
    def test_same_numbering_three_functions(self):
        for h,kind in [("受理机构可以采取下列措施","duties"),("制度至少应当包括以下内容","content"),
                       ("有下列情况之一的，应当拒绝受理","conditions")]:
            self.assertEqual(parse(h+"：（一）复核；（二）登记。")["frames"][0]["kind"],kind)

    def test_numbering_and_nonzero_offset(self):
        t="公司有下列行为之一的，予以警告：\n(1)未报告的；(2)未办理的。"
        result=parse(t)
        h=result["frames"][0]
        self.assertEqual(h["logic"],"any")
        for item in [h["cue"],h["heading"],h["body"],*h["items"][0].values(),result["anchors"][0]["focus"]]:
            self.assertEqual(t[item["start"]-23:item["end"]-23],item["text"])

    def test_conjunction(self):
        t="同时符合下列条件的，可以减轻或免于处罚：（一）主动报告；（二）及时处置。"
        self.assertEqual(parse(t)["frames"][0]["logic"],"all")
        self.assertEqual(anchors(t),["减轻","免于"])

    def test_missing_numbers(self):
        for content in ("(1)甲；(3)乙。","(1)甲；(2)乙","(1)甲；(2)甲。","(1)甲：(a)乙；(2)丙。"):
            self.assertEqual(parse("同时满足下列条件的，可免于处罚："+content)["frames"][0]["logic"],"unresolved")

    def test_negation_or_uncertainty(self):
        for cue in ("除非同时满足下列条件","不具备下列全部条件","符合以下条件","同时符合下列条件之一"):
            t=cue+"，可以免于处罚：(1)曾报告；(2)已改正。"
            self.assertNotIn("免于",anchors(t))

    def test_escalation(self):
        t="甲企业有下列情形之一的，给予警告；情节严重的，处3万元罚款：（一）未登记；（二）未报告。"
        self.assertEqual(parse(t)["frames"][0]["logic"],"any")
        self.assertEqual(set(anchors(t)),{"处","警告"})

    def test_branch_switch(self):
        t="有下列情形之一的，给予警告；改由乙单位处理：（一）未登记；（二）未报告。"
        self.assertEqual(parse(t)["frames"][0]["logic"],"unresolved")

    def test_no_new_actions_in_trigger(self):
        t="有下列情形之一的，应当报告：(1)已经给予警告；(2)面积应当不小于20㎡。"
        self.assertFalse(anchors(t))

    def test_negated_warning(self):
        for phrase in ("不得给予警告","未予以警告","可以不予以警告","免于给予警告"):
            self.assertNotIn("警告",anchors(phrase+"。"))

    def test_numeric_polarity(self):
        for op,operator in [("不大于","lte"),("不小于","gte"),("不超过","lte"),("不低于","gte")]:
            m=parse("设备面积必须"+op+"３２．５平方米。")["anchors"][0]
            self.assertEqual((m["focus"]["text"],m["amount"]["operator"],m["amount"]["value"]),(op,operator,32.5))
            self.assertEqual(m["modal"]["text"],"必须")

    def test_negation_not_counted_twice(self):
        self.assertFalse(anchors("净高不得小于20米。"))
        self.assertFalse(anchors("净高应当不小于标准规定值。"))

    def test_article_label_outside_metric(self):
        result=parse("第五十二条　维修区面积应当不低于350平方米。")
        self.assertEqual(result["anchors"][0]["basis"]["text"],"维修区面积")

    def test_mixed_duty_and_quantity(self):
        t="运营部门应当履行以下义务：（一）进行检查；（二）作业区净高必须不小于3米。"
        self.assertEqual(anchors(t),["不小于"])

    def test_negative_catalogue_transition(self):
        self.assertNotIn("移出",anchors("设备有以下情形之一的，不得移出《目录》：(1)甲；(2)乙。"))

    def test_status_transition(self):
        header="项目满足以下条件之一的，经审核后移出《管理目录》"
        self.assertIn("移出",anchors(header+"：(1)期限届满；(2)材料失效。"))
        self.assertNotIn("退出",anchors("企业满足以下条件之一的，可以自行退出《评估名录》：(1)甲；(2)乙。"))

    def test_recommendation(self):
        self.assertTrue(parse("学校可以推荐学员向主管部门申请资格。")["embedded"])
        for t in ("学校可以推荐学员。学员应当申请资格。","学校可以推荐学员，另由机构申请资格。"):
            self.assertFalse(parse(t)["embedded"])

    def test_content_and_nominal(self):
        self.assertIn("实施",anchors("现场复核必须按照审查标准实施。"))
        self.assertNotIn("实施",anchors("申请人应当提出复核意见，主管部门实施检查。"))
        self.assertIn("载明",anchors("申请表应当载明下列事项：（一）名称；（二）日期。"))

    def test_no_false_optional_action(self):
        self.assertNotIn("参加",anchors("是否无需参加考试，另行决定。"))
        self.assertIn("提交",anchors("已提交原件的人员无需提交复印件。"))

    def test_source_only(self):
        with self.assertRaises(ValueError):
            engine.source_term(seg("甲乙"),dict(text="甲",start=24,end=25))


class Replay(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan,cls.base,cls.prior,cls.labels,_=regression.load("N")
        cls.out=engine.normalize(cls.plan,cls.base)
        cls.graph=engine.preview(cls.plan,cls.out)
        cls.rows=regression.score.evaluate(cls.labels,cls.out)

    def find(self,sid,word):
        return next(f for f in self.out["facts"] if f["sample_id"]==sid and f["fact"]["focus"]==word)

    def test_end_to_end(self):
        read=regression.old.prev.read
        root=regression.third.v.OUT
        self.assertEqual(engine.build(self.plan,read(root/"动作证据.json"),read(root/"角色记录.json")),self.out)
        self.assertEqual(self.base,read(root/"作用范围证据.json"))

    def test_immutable_and_repeatable(self):
        self.assertEqual(self.out,engine.normalize(self.plan,self.base))
        with self.assertRaises(ValueError):
            engine.normalize(self.plan,self.out)

    def test_changed_target(self):
        bad=deepcopy(self.plan)
        bad[0][0]["targets"][0]["text"]+="。"
        with self.assertRaises(ValueError):
            engine.normalize(bad,self.base)

    def test_foreign_fact(self):
        other=deepcopy(self.base)
        other["facts"][0]["unit_id"]="wrong"
        with self.assertRaises(ValueError):
            engine.normalize(self.plan,other)

    def test_graph_integrity(self):
        regression.verify(self.out,self.graph)

    def test_sanction_choice(self):
        for verb in ("从轻","减轻","免于"):
            f=self.find("N03",verb)
            self.assertNotIn(engine.aid(f),self.graph["action_nodes"])
            self.assertEqual(f["fact"]["actors"],["民航行政机关"])
            self.assertEqual(f["fact"]["recipients"],["报告人"])
            groups={g["axis"]:g for k in f["action"]["group_ids"] for g in [self.out["groups"][k]]}
            self.assertEqual(groups["actions"]["logic"],"any")
            self.assertEqual(groups["conditions"]["logic"],"all")
            self.assertEqual(len(groups["conditions"]["member_evidence"]),6)

    def test_nested_predicates_saved(self):
        kept=Counter(f["fact"]["fact"]["focus"] for f in self.out["structural_context"])
        self.assertEqual(kept,Counter(["提交","参加","整改","整改","申请"]))
        self.assertEqual([f["fact"]["focus"] for f in self.out["facts"] if f["sample_id"]=="N10"],["警告","处"])

    def test_severity(self):
        a,b=[self.find("N10",w) for w in ("警告","处")]
        self.assertEqual(set(b["fact"]["conditions"])-set(a["fact"]["conditions"]),{"情节严重的"})
        self.assertNotIn("情节严重的",a["fact"]["conditions"])
        for f in (a,b):
            self.assertIn(engine.aid(f),self.graph["action_nodes"])
            self.assertEqual(self.graph["condition_formulas"][engine.aid(f)]["logic"],"all")

    def test_parallel_anchors(self):
        for w in ("暂停受理","限缩"):
            f=self.find("N05",w)
            self.assertEqual(f["fact"]["recipients"],["公共航空运输企业"])
            self.assertEqual(len(f["fact"]["conditions"]),3)
            self.assertEqual(f["status"],"hold")

    def test_threshold_area(self):
        limits=[f["action"] for f in self.out["facts"] if f["sample_id"]=="N18" and f["fact"]["focus"]=="不小于"]
        self.assertEqual([a["threshold"]["value"] for a in limits],[1000,400,200,200,100])
        self.assertTrue(all(a["threshold"]["operator"]=="gte" for a in limits))

    def test_no_unsupported_promotion(self):
        for f in self.out["facts"]:
            if f["source_route"]=="structure" or f["sample_id"] in ("N14","N19"):
                self.assertNotIn(f.get("action",{}).get("action_id"),self.graph["action_nodes"])

    def test_wrong_place_in_document_title(self):
        f=self.find("N08","警告")
        self.assertEqual(f["field_support"]["recipients[0]"]["locations"],[[5,9]])

    def test_unlocated_quotes_unchanged(self):
        before=[f for f in self.base["facts"] if "unlocated_quote" in f["remaining"]]
        self.assertEqual(len(before),6)
        self.assertEqual(before,[f for f in self.out["facts"] if "unlocated_quote" in f["remaining"]])

    def test_probes(self):
        checks=regression.third.probes(self.labels,self.rows,self.out)
        self.assertEqual(sum(c["passed"] for c in checks if c["test"]=="group"),7)
        self.assertEqual([r["sample_id"] for r in self.rows if r["scores"]["action"]["fn"]],["N19"])

    def test_existing_panels(self):
        for tag in ("G","H"):
            plan,base,g,labs,_=regression.load(tag)
            after=engine.normalize(plan,base)
            self.assertEqual(regression.score.evaluate(labs,base),regression.score.evaluate(labs,after))
            self.assertEqual(g["action_nodes"],engine.preview(plan,after)["action_nodes"])


if __name__=="__main__":
    main()

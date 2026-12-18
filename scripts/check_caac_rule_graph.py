"""Trace the original Q actions through graph extensions, recomputation and release checks."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import caac_rule_graph as g
import caac_rule_policy as p
import caac_rule_probe as neo
import caac_rule_eval as audit
from caac_rule_graph import read,gate,logic,qty
from caac_source_graph import Invalid


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api=p.Protected()
        cls.view=cls.api._view
        cls.data=read(g.GRAPH)
        cls.rows=cls.data["rules"]
        cls.report=read(audit.RESULT)
        cls.by={(r["sid"],r["event"]["focus"][0]):r for r in cls.rows.values()}

    def rule(self,sid,pos):
        return self.by[(f"Q{sid:02d}",pos)]

    def quantities(self,sid,pos):
        return [self.data["quantities"][k] for k in self.rule(sid,pos)["quantities"]]

    def groups(self,sid,pos):
        return [self.data["groups"][k] for k in self.rule(sid,pos)["groups"]]

    def test_complete_projection(self):
        self.assertEqual(set(self.view.cards),set(self.rows))
        self.assertEqual(len(self.rows),80)
        self.assertEqual(g.build(self.view),self.data)
        self.assertEqual(g.edges(self.data),self.data["edges"])
        self.assertEqual(self.data["issued"],0)

    def test_pending_only(self):
        self.assertTrue(all(set(r["review_fields"].values())=={"unreviewed"} and r["review_status"]=="pending"
                            for r in self.rows.values()))
        self.assertEqual([(r["sid"],r["event"]["focus"][2]) for r in self.rows.values() if not r["blocks"]],
                         [("Q17","负责")])

    def test_separate_axes(self):
        obj,=self.groups(5,29)
        actor,=self.groups(5,49)
        self.assertEqual((obj["axis"],actor["axis"]),("objects","actors"))
        self.assertEqual({v["span"][2] for v in logic.leaves(obj["expr"])},{"航空安保机构","航空安保负责人"})
        self.assertFalse({v["key"] for v in logic.leaves(obj["expr"])} &
                         {v["key"] for v in logic.leaves(actor["expr"])})
        self.assertIn("dependent_predicate_review",self.rule(5,29)["blocks"])

    def test_no_duplicate_approval(self):
        a,b=self.rule(6,102),self.rule(6,106)
        self.assertEqual(a["groups"],b["groups"])
        x,=self.groups(6,102)
        self.assertEqual(x["owners"],[a["id"],b["id"]])
        self.assertEqual((x["axis"],x["expr"]["op"]),("actions","any"))
        self.assertEqual(p.bundle(self.data,a["id"]),p.bundle(self.data,b["id"]))
        self.assertIn("shared_subject_review",a["blocks"])

    def test_local_exception_binding(self):
        x,=self.data["exceptions"].values()
        self.assertEqual((x["owner"],x["target"]["span"][2],x["peer"]["span"][2]),
                         (self.rule(11,52)["id"],"体检合格证持有人","所在单位"))
        for pos in (31,39):
            self.assertFalse(self.rule(11,pos)["exceptions"])
        self.assertEqual(len(audit.exception_trials(x)),9)

    def test_complete_enumerations(self):
        for sid,pos,num in ((11,31,4),(11,39,4),(11,52,4),(13,28,6),(14,28,5)):
            x,=self.groups(sid,pos)
            self.assertEqual((x["axis"],x["expr"]["op"],len(x["expr"]["args"])),("conditions","any",num))
        self.assertIn("recovered_group_unconfirmed",self.rule(14,28)["blocks"])

    def test_contents_not_conditions(self):
        x,=self.groups(16,55)
        self.assertEqual((x["axis"],x["expr"]["op"],len(x["expr"]["args"])),("contents","all",7))
        self.assertFalse(x["exhaustive"])

    def test_contract_and_responsibility_scope(self):
        c,=self.rule(16,15)["complements"]
        self.assertEqual((c["role"],c["span"][2]),("counterparty","包机方"))
        self.assertFalse(self.rule(16,15)["event"]["recipients"])
        self.assertIn("complement_scope_review",self.rule(16,15)["blocks"])
        s,=self.rule(17,184)["complements"]
        self.assertEqual((s["role"],s["span"][2]),("responsibility_scope","材料的真实性"))

    def test_amount_owner(self):
        for pos,values in ((72,["20000","50000"]),(96,["50000","100000"]),(122,["100000","200000"])):
            x,=self.quantities(10,pos)
            self.assertEqual([b["value"] for b in x["limits"]],values)
            self.assertIn("sanction_scope_review",x["issues"])
            self.assertEqual(x["target"]["key"],self.rule(10,pos)["id"])

    def test_ambiguous_amount(self):
        r=self.rule(8,127)
        self.assertFalse(r["quantities"])
        h,=r["unattached"]
        self.assertEqual((h["reason"],h["span"][2]),("ambiguous_owner","１万元以下"))
        self.assertEqual(len(h["candidates"]),2)
        self.assertFalse(self.quantities(8,126))

    def test_nested_frequency(self):
        a=self.rule(21,89)
        self.assertEqual([x["role"] for x in a["timing_roles"]],["applicability","embedded_frequency"])
        f,x=self.quantities(21,89)
        self.assertEqual((f["target"]["kind"],f["target"]["span"][2]),("embedded_action","组织"))
        self.assertEqual((f["target"]["prefix"][2],f["period"]["unit"]),("民航局","年"))
        self.assertNotEqual(f["target"]["key"],a["id"])
        self.assertFalse(any(e["src"]==a["id"] and e["dst"]==f["id"] for e in self.data["edges"]))
        self.assertEqual(x["target"]["key"],a["id"])

    def test_three_identically_named_activities(self):
        distinct=[]
        for pos,n in ((14,30),(49,10),(89,10)):
            q=self.quantities(21,pos)[-1]
            self.assertEqual((q["limits"][0]["value"],q["limits"][0]["unit"]),(str(n),"学时"))
            self.assertEqual(q["binding"],"trailing_measure")
            self.assertIn("unmodeled_threshold",self.rule(21,pos)["represented"])
            distinct.append(q["id"])
        self.assertEqual(len(set(distinct)),3)
        self.assertIn("shared_measure_scope",self.rule(21,14)["blocks"])

    def test_comparison_preserved(self):
        r=self.rule(20,33)
        self.assertEqual((r["original_code"],r["canonical"]["code"],r["canonical"]["operator"]),("LT","GE","gte"))
        self.assertEqual(r["canonical"]["focus"][2],"不少于")
        q,=self.quantities(20,33)
        self.assertEqual(q["target"]["span"][2],"实习飞行")
        self.assertEqual([qty.compare(q,v,"小时") for v in (59,60,61)],[False,True,True])
        self.assertIn("measurement_subject_review",r["blocks"])

    def test_no_implicit_resolution_of_disagreement(self):
        c=deepcopy(self.view.cards[self.rule(20,33)["id"]])
        c["threshold"]["value"]=61
        flags=set()
        self.assertIsNone(g.canonical(c,self.quantities(20,33),flags,set()))
        self.assertIn("conflicting_quantity",flags)

    def test_anchor_and_frequency(self):
        x,=self.quantities(20,107)
        self.assertEqual(x["anchor"][2],"自获得执照之日起")
        self.assertEqual(x["limits"][0]["value"],"180")
        x,=self.quantities(22,108)
        self.assertEqual((x["period"]["value"],x["limits"][0]["value"],x["limits"][0]["op"]),("3","1","gte"))
        self.assertFalse(self.quantities(22,121))
        self.assertFalse(self.quantities(23,39))

    def test_quantity_nested_inside_condition(self):
        x,=self.quantities(14,28)
        self.assertEqual(x["target"]["kind"],"condition")
        self.assertIn("半年内",x["target"]["span"][2])
        self.assertIn("fractional_window_review",x["issues"])
        self.assertEqual(x["limits"][0]["value"],"2")

    def test_time_scope_not_leaked(self):
        self.assertIn("time_scope_mismatch",self.rule(7,103)["blocks"])
        self.assertIn("time_scope_mismatch",self.rule(7,106)["blocks"])
        self.assertIn("anchor_missing",self.rule(7,58)["blocks"])
        self.assertIn("exception_scope_unclear",self.rule(12,25)["blocks"])

    def test_material_is_not_a_trigger(self):
        self.assertIn("material_condition_overlap",self.rule(4,86)["blocks"])
        self.assertIn("local_material_scope",self.rule(17,51)["blocks"])

    def test_every_path_and_proof(self):
        g.validate_paths(self.data,self.view)
        raw=read(neo.RESULT)
        self.assertTrue(raw["rolled_back"])
        self.assertEqual(raw["remaining_nodes"],0)
        self.assertEqual(raw["paths"],neo.expected(self.data))
        self.assertEqual(len(raw["paths"]),74)
        self.assertEqual(sum(x["typ"]=="quantity" for x in raw["paths"]),18)

    def test_wrong_paths_rejected(self):
        rows=neo.expected(self.data)
        for when in (rows[1:],rows+rows[:1],[dict(rows[0],proofs=["fake"])]+rows[1:]):
            with self.assertRaises(Invalid):
                neo.metrics(self.data,when)

    def test_legacy_approval_cannot_export(self):
        a=self.rule(6,102)
        with patch.object(gate,"decide",return_value="supported"):
            r=gate.answer(self.view,a["source"]["unit_id"],a["event"]["kind"],a["event"]["focus"],"actors")
        self.assertEqual((r["status"],r["values"],r["reason"]),("source_only",None,"semantic_review_required"))

    def test_actual_api(self):
        r=self.rule(17,184)
        args=(r["source"]["unit_id"],r["event"]["kind"],r["event"]["focus"],"actors")
        a=gate.answer(self.view,*args,semantic_case={"scope":"approve"})
        self.assertEqual(a,self.api.answer(*args))
        self.assertIsNone(a["values"])
        self.assertNotIn("rule",a)
        self.assertEqual(a["reason"],"review_missing")

    def test_integrity_traps(self):
        for update in ("group","quantity","exception","header","operator","case","direction","hold","member"):
            d=deepcopy(self.data)
            if update=="group":
                next(iter(d["groups"].values()))["expr"]["op"]="or"
            elif update=="quantity":
                next(x for x in d["quantities"].values() if x["limits"])["limits"][0]["unit"]="英尺"
            elif update=="exception":
                v,=d["exceptions"].values()
                v["target"],v["peer"]=v["peer"],v["target"]
            elif update=="header":
                d["issued"]=1
            elif update=="operator":
                d["rules"][self.rule(20,33)["id"]]["canonical"]["code"]="LT"
            elif update=="case":
                d["rules"][self.rule(17,184)["id"]]["review_status"]="approved"
            elif update=="direction":
                d["edges"][0]["src"]=d["edges"][0]["dst"]
            elif update=="hold":
                d["rules"][self.rule(20,33)["id"]]["blocks"]=[]
            elif update=="member":
                d["edges"].pop()
            with self.assertRaises(Invalid):
                g.validate(d,self.view)

    def test_answer_refuses_unknown(self):
        r=self.rule(17,184)
        self.assertEqual(self.api.answer("unknown","要求",[],"actors")["status"],"missing")
        self.assertEqual(self.api.answer(r["source"]["unit_id"],"要求",[0,1,"第"],"actors")["reason"],"unknown_action")

    def test_actual_approvals_empty(self):
        self.assertFalse(p.TRUSTED or p.ISSUED)
        for r in self.rows.values():
            b=p.bundle(self.data,r["id"])
            self.assertEqual(p.decide(b,[p.template(b)],set(),set(),"2026-05-01",{})["reason"],"review_missing")


if __name__=="__main__":
    unittest.main()

"""Unit and replay tests for candidate selection, action boundaries and graph projection."""
import asyncio
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import unittest

import caac_actions as a
import caac_action_links as links
import caac_action_run as run
import caac_action_scope as scope


def job(t, start=0):
    target = dict(text=t, unit_id="unit", body_sha256="sha", doc_version_id="version", title="标题",
                  label="条文", start=start, end=start+len(t))
    return dict(targets=[target], context_only=[], job_id="j", mode="normal", review=False, stage2_hints=[])


def fact(t, word, cid="", **kw):
    return dict(target="T1", quote=t, kind="要求", focus=word, cid=cid, **kw)


def split(t, rows, skips=None, offset=0):
    j = job(t, offset)
    result = run.parse(j, "split", json.dumps(dict(facts=rows, skip=skips or {})), a.candidates(j))
    details, groups = scope.organize(j, result["positions"], result["items"])
    return result, details, list(groups.values())


class Boundaries(unittest.TestCase):
    def test_search_keys_never_replace_anchors(self):
        self.assertTrue(set(a.WORDS) <= scope.CODES.keys())
        t = "甲存档，乙归档。"
        _, d, _ = split(t, [fact(t, w) for w in ("存档", "归档")])
        self.assertEqual(d[0]["action_code"], d[1]["action_code"])
        self.assertNotEqual(d[0]["action_id"], d[1]["action_id"])

    def test_short_repeated_is_split(self):
        j = job("由本人提出，也可以由代理人提出。")
        self.assertEqual(a.route(j, a.candidates(j)), "split")

    def test_two_occurrences_one_quote(self):
        t = "本人可以提出，也可以由代理人提出。"
        r,d,g = split(t, [fact(t, "提出", "T1.1"), fact(t, "提出", "T1.2")], offset=100)
        self.assertFalse(r["issues"])
        self.assertNotEqual(d[0]["action_id"], d[1]["action_id"])
        self.assertEqual(d[1]["focus"]["start"], 100+t.rindex("提出"))
        self.assertEqual(g[0]["logic"], "any")

    def test_ambiguous_occurrence_has_no_position(self):
        t = "先检查，再检查。"
        r, d, _ = split(t, [fact(t, "检查")])
        self.assertIn("0:ambiguous_focus", r["issues"])
        self.assertFalse(d)

    def test_wrong_selector_rejected(self):
        t = "可以检查和复核。"
        r, d, _ = split(t, [fact(t, "检查", "T1.2")])
        self.assertFalse(d)
        self.assertIn("0:bad_selector",r["issues"])

    def test_other_target_forbidden(self):
        j = job("检查")
        j["targets"] += job("检查")["targets"]
        with self.assertRaisesRegex(ValueError, "bad_selector"):
            a.anchor(j["targets"][0], fact("检查", "检查"), a.candidates(j), "T2.1")

    def test_same_position_branches(self):
        t = "可以书面或者口头提出。"
        r,d,g = split(t,[fact(t,"提出",branch=x) for x in ("书面","口头")])
        self.assertFalse(r["issues"])
        self.assertNotEqual(d[0]["action_id"],d[1]["action_id"])
        self.assertEqual(g[0]["logic"],"any")

    def test_duplicate_action(self):
        t = "应当公示。"
        r,_,_ = split(t,[fact(t,"公示")]*2)
        self.assertIn("1:action_overlap",r["issues"])

    def test_out_of_vocabulary(self):
        t = "承办方应当封存原件。"
        r,d,_ = split(t, [fact(t,"封存")])
        self.assertFalse(r["issues"])
        self.assertEqual(d[0]["action_text"],"封存")

    def test_nested_command(self):
        t = "主管部门责令停止相关业务。"
        r,d,_ = split(t,[fact(t,"责令停止")],{"T1.2":"内容"})
        self.assertEqual(r["changes"],[[0,"责令停止","责令"]])
        self.assertEqual(d[0]["command_content"]["text"],"停止相关业务")

    def test_retain_compound(self):
        t = "主管部门可以同意变更。"
        self.assertIn("0:compound_fragment",split(t,[fact(t,"变更")])[0]["issues"])
        self.assertEqual(split(t,[fact(t,"同意变更")])[1][0]["action_text"],"同意变更")

    def test_threshold_with_decimal(self):
        t = "宽度不得小于１．５米。"
        r,d,_ = split(t,[fact(t,"不得小于")])
        self.assertEqual(r["items"][0]["focus"],"小于")
        self.assertEqual(d[0]["threshold"]["value"],1.5)
        self.assertEqual(d[0]["threshold"]["operator"],"gte")
        self.assertEqual(d[0]["expression"]["text"],"不得小于１．５米")
        self.assertEqual(links.attributes(r["items"][0],d[0],{})["modality"],"stated")

    def test_negative_not_ban(self):
        t = "本次不编制报表。"
        r,d,_ = split(t,[fact(t,"不编制")])
        self.assertEqual(d[0]["modal"]["text"],"不")
        self.assertNotEqual(links.attributes(r["items"][0],d[0],{})["kind"],"prohibition")

    def test_parallel_negative(self):
        t = "不得提交、转交或者保存原件。"
        _,d,g = split(t,[fact(t,w) for w in ("提交","转交","保存")])
        self.assertEqual(g[0]["logic"],"forbid_each")
        self.assertEqual({x["modal"]["text"] for x in d.values()},{"不得"})

    def test_actor_switch_and_different_modal(self):
        t = "甲应当核实，另由乙决定是否可以办理。"
        _,d,g = split(t,[fact(t,w) for w in ("核实","办理")])
        self.assertEqual([x["modal"]["text"] for x in d.values()],["应当","可以"])
        self.assertFalse(g)

    def test_inconsistent_scope(self):
        t = "可以检查或者必须上报。"
        r,_,g = split(t,[fact(t,w) for w in ("检查","上报")])
        self.assertEqual(g[0]["logic"],"unresolved")
        self.assertTrue(any("check_modal_scope" in s for s in r["issues"]))

    def test_nominalized_repetition(self):
        t = "应当检查和清理设施，并将检查和清理情况上报。"
        r,d,g = split(t,[fact(t,w,k) for w,k in (("检查","T1.1"),("清理","T1.2"),("上报","T1.5"))],
                        {"T1.3":"内容","T1.4":"内容"})
        self.assertEqual(r["issues"],[])
        self.assertEqual(len(d),3)
        self.assertEqual(g[0]["logic"],"all")

    def test_trigger_group(self):
        t = "有下列情形之一的，应当通报：\n（一）发现超期的；\n（二）发现缺页的。"
        r,d,g = split(t,[fact(t,"通报")],{"T1.2":"条件","T1.3":"条件"})
        self.assertEqual((len(d),g[0]["axis"],g[0]["logic"],len(g[0]["alternatives"])),(1,"conditions","any",2))
        r,_,_ = split(t,[fact(t,"发现","T1.2")])
        self.assertIn("0:check_条件",r["issues"])

    def test_material_list(self):
        t = "应当提交证书、表单或者副本。"
        r,d,g = split(t,[fact(t,"提交")])
        self.assertEqual(len(d),1)
        self.assertFalse(g)

    def test_short_circuit_bad_skip(self):
        t = "应当检查和清理。"
        r,_,_ = split(t,[fact(t,"检查")],{"T1.2":"材料"})
        self.assertIn("check_parallel:T1.2",r["issues"])

    def test_enrich_cannot_change_focus(self):
        t = "应当检查。"
        r,_,_ = split(t,[fact(t,"检查")])
        roles = dict(slot=0, focus="伪造", **run.ROLES)
        bad = run.parse(job(t),"enrich",json.dumps({"facts":[roles]}),a.candidates(job(t)),r)
        self.assertIn("invalid_json_schema",bad["issues"])

    def test_duplicate_key(self):
        out = run.parse(job("正文"),"split",'{"facts":[],"facts":[]}',{})
        self.assertEqual(out["issues"],["invalid_json_schema"])

    def test_one_review(self):
        class Fake(run.Session):
            async def ask(self, sid, step, body):
                return "invalid",{"finish":"stop"},"test"
        rec = asyncio.run(Fake(None).extract(job("应当检查和核实。"),"case"))
        self.assertEqual([r["step"] for r in rec["rounds"]],["split","review"])
        self.assertEqual(rec["checked"]["status"],"needs_review")


@unittest.skipUnless(run.DB.exists(),"Requires the separate Flash ledger")
class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        samples = json.loads(run.flash.prior.h.PANEL.read_bytes())["samples"]
        cls.plan = [(s["job"],s["sample_id"]) for s in samples]
        with closing(sqlite3.connect(run.DB.as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            cls.records = asyncio.run(run.Session(db).panel(cls.plan))
        cls.bundle = links.build(cls.plan,cls.records)
        cls.preview = links.preview(cls.plan,cls.bundle)

    def test_no_tampering(self):
        mutated = deepcopy(self.records[0])
        mutated["rounds"][-1]["positions"][0]["a"] += 1
        with self.assertRaisesRegex(ValueError,"Position"):
            links.inventory(self.plan[0][0],mutated)

    def test_original_spans_retained(self):
        for f in self.bundle["facts"]:
            if "action" in f:
                word = f["action"]["focus"]
                self.assertEqual(f["field_support"]["focus[0]"]["locations"],[[word["start"],word["end"]]])
                self.assertTrue(set(f["evidence_ids"]) <= self.bundle["spans"].keys())

    def test_distinct_graph_nodes(self):
        sample = [f for f in self.bundle["facts"] if f["sample_id"]=="H06"]
        self.assertEqual(len({self.preview["action_nodes"][f["action"]["action_id"]] for f in sample}),2)

    def test_condition_links(self):
        edges = [e for e in self.preview["graph"]["edges"] if e["relation_type"]=="REQUIRES_CONDITION"]
        self.assertEqual(len(edges),3)
        self.assertEqual(len({e["from_node_id"] for e in edges}),1)

    def test_never_preview_partial_groups(self):
        nodes = self.preview["action_nodes"]
        for g in self.bundle["groups"].values():
            hits = set(g["members"]) & nodes.keys()
            self.assertIn(len(hits),(0,len(g["members"])))
            if g["logic"] == "unresolved":
                self.assertFalse(hits)

    def test_review_limit_and_frozen_annotations(self):
        for r in self.records:
            self.assertLessEqual(sum(x["step"]=="review" for x in r["rounds"]),1)
        self.assertEqual(run.p.sha(run.flash.prior.h.LABELS.read_bytes()),run.flash.prior.LABEL_SHA)


if __name__ == "__main__":
    unittest.main()

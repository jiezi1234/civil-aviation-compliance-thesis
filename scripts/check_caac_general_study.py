"""Invariants for independent testing. No service, assessment answer or mutable project DB required."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import sqlite3
import unittest

import caac_general_sources as src
import caac_general_sample as sample
import caac_general_lock as lock
import caac_general_reference as ref
import caac_general_eval as ge
import caac_general_run as drive
import caac_general_predict as pred
import caac_general_diagnose as diag
from caac_general_lock import ensure, sg, ctx


def event(s=1,word="执行",kind="要求",mode="应",**kw):
    e=dict(kind=kind,mode=mode,focus=[s,s+len(word),word],**{k:[] for k in ge.ROLES})
    e.update(kw)
    return e


class Scoring(unittest.TestCase):
    def score(self,left,right):
        return ge.mt.oe.metrics(left,right)

    def test_offset(self):
        g=self.score([event()],[event(3)])
        self.assertEqual((g["action"]["fp"],g["action"]["fn"]),(1,1))

    def test_kind(self):
        self.assertEqual(self.score([event()],[event(kind="后果")])["action"]["tp"],0)

    def test_modes_do_not_change_primary(self):
        a,b=event(),event(mode="禁")
        self.assertEqual(self.score([a],[b])["complete"]["tp"],1)
        r=ge.extra([a],[b])
        self.assertEqual((r["agree"],r["aligned"],r["strict_mode"]["tp"]),(0,1,0))

    def test_unknown_not_credit(self):
        x=event(mode="未知")
        self.assertEqual(ge.extra([x],[x])["aligned"],0)

    def test_repeats_and_duplicates(self):
        x=event(actors=[[1,2,"甲"]])
        g=self.score([x],[x,x])
        for k in ge.METRICS:
            self.assertEqual((g[k]["tp"],g[k]["fp"]),(1,1))
        self.assertEqual(ge.extra([x],[x,x])["aligned"],0)

    def test_roles_not_interchangeable(self):
        span=[[1,2,"甲"]]
        g=self.score([event(actors=span)],[event(recipients=span)])
        self.assertEqual((g["action"]["tp"],g["relation"]["tp"],g["complete"]["tp"]),(1,0,0))

    def test_role_multisets(self):
        spans=[[1,2,"甲"],[3,4,"乙"]]
        self.assertEqual(self.score([event(actors=spans)],[event(actors=spans[::-1])])["complete"]["tp"],1)
        self.assertEqual(self.score([event(actors=spans)],[event(actors=spans*2)])["relation"]["fp"],2)

    def test_cannot_pool_across_sids(self):
        x=event()
        result=ge.mt.score({"a":[x],"b":[]},{"m":{"a":[],"b":[x]}})
        self.assertEqual(result["totals"]["m"]["action"]["f1"],0)

    def test_empty(self):
        self.assertIsNone(self.score([],[])["complete"]["f1"])
        self.assertTrue(ge.same(self.score([],[])["action"]))
        r=ge.detail([ge.extra([],[event()]),ge.extra([event()],[]),ge.extra([],[])])
        self.assertEqual((r["negative"],r["negative_fp"],r["missed_positive"],r["empty_output"]),(2,1,1,2))

    def test_missing_pair(self):
        with self.assertRaises(sg.Invalid):
            ge.grade({"s":[]},{"whole":{"s":[]},"blind":{},"final":{"s":[]}},{"s":"a"},{"s":"x"})

    def test_registered_methods(self):
        with self.assertRaises(sg.Invalid):
            ge.grade({"s":[]},{"final":{"s":[]}},{"s":"a"},{"s":"x"})

    def test_cluster_bootstrap(self):
        data={"a":[event()],"b":[event()],"c":[]}
        output={k:data for k in ("whole","blind","final")}
        with patch.object(ge,"N_BOOT",40):
            def run():
                return ge.grade(data,output,dict(a=1,b=1,c=2),dict.fromkeys(data,"g"))["uncertainty"]
            result=run()
            self.assertEqual(result,run())
            self.assertEqual(result["family_count"],2)
            self.assertEqual(result["percentile_95"]["action"]["final_minus"]["whole"]["high"],0)
            self.assertIsNone(result["percentile_95"]["relation"]["f1"]["final"]["low"])

    def test_abstentions_stay(self):
        r=ge.decisions([(True,dict(usable=True,tag="缺项")),(True,{}),(False,dict(usable=True,tag="可省")),
                        (False,dict(usable=False,tag="支持")),(False,dict(usable=True,tag="待定"))])
        self.assertEqual((r["false_reject"],r["false_accept"],r["undecided"]),(.5,.333333,.6))
        self.assertIsNone(ge.decisions([])["false_accept"])

    def test_no_predicate_anchor_kept_as_error(self):
        d={"rules":[dict(m="应",s=[],cond=[],exc=[],acts=[dict(h=None,id="abc",docs=[],time=[],to=[])])]}
        vals=ge.raw_events(d)
        self.assertEqual(self.score([],vals)["action"]["fp"],1)
        self.assertEqual(vals[0]["focus"][:2],[-1,-1])

    def test_reference_ambiguous(self):
        with self.assertRaises(sg.Invalid):
            ref.locate("报告再报告","报告")
        self.assertEqual(ref.locate("报告再报告",("报告",2)),[3,5,"报告"])

    def test_missing_actions_not_assumed_role_failures(self):
        a,b=event(actors=[[1,2,"甲"]]),event(6,actors=[[1,2,"甲"]])
        split=diag.recount([a],[b])
        self.assertEqual((split["unmatched"]["fn"],split["unmatched"]["fp"]),(1,1))
        self.assertIsNone(split["aligned"]["recall"])

    def test_boundary_not_promoted(self):
        data=diag.case("test", [event()],[event(1,"执行检查")],{"rules":[]},[])
        self.assertEqual(data["rows"][0]["reason"],"动作边界交叠")
        self.assertIsNone(data["rows"][0]["index"])

    def test_extra_only(self):
        data=diag.case("test", [],[event()],{"rules":[]},[])
        self.assertEqual(data["extra"][0]["reason"],"空参考多报")

    def test_counterfactual_pairs_use_sid(self):
        r={"a":[event()],"b":[event()]}
        left={"a":[event()],"b":[]}
        right={"a":[],"b":[event()]}
        stats=diag.links(r,dict(whole=left,blind=right,final=left))["action"]
        self.assertEqual((stats["shared"],stats["either"],stats["neither"]),(0,2,0))


class Boundaries(unittest.TestCase):
    def test_frozen_artifact_cannot_be_replaced(self):
        with TemporaryDirectory() as td:
            f=Path(td)/"f"
            ctx.freeze(f,dict(n=1))
            with self.assertRaises(sg.Invalid):
                ctx.freeze(f,dict(n=2))
            self.assertEqual(ctx.read(f),dict(n=1))

    def test_registration_wrong_digest(self):
        with self.assertRaises(sg.Invalid):
            lock.validate("0"*64)

    def test_snapshot(self):
        data=lock.validate(src.STUDY)
        self.assertEqual(data["original"],lock.ORIGINAL)
        self.assertEqual(len(data["files"]),105)

    def test_markup(self):
        blob="<p>第一条　甲<b>乙</b>丙。</p><script>数据</script><p>第二条 丁。</p>"
        self.assertEqual(list(src.html_lines(blob.encode())),[(None,"第一条甲乙丙。"),(None,"第二条丁。")])

    def test_ignore_last_and_cross_reference(self):
        l=[(1,"第一条甲。"),(2,"第二条前项参照"),(2,"第一条办理。"),(2,"第三条丙。")]
        with patch.object(src,"lines",return_value=iter(l)):
            rows=src.extract("fake",{"sha":"ab"*32})
        self.assertEqual([a["body_text"] for a in rows],["第一条甲。","第二条前项参照第一条办理。"])

    def test_restore_data_root(self):
        old=sg.RAW
        with self.assertRaisesRegex(RuntimeError,"simulated"):
            with src.repository({}, {}) as db:
                self.assertNotEqual(sg.RAW,old)
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("DELETE FROM clause")
                raise RuntimeError("simulated")
        self.assertEqual(sg.RAW,old)

    def test_symmetric_containment(self):
        for s,t in [("甲乙","乙"),("甲乙丙丁","甲乙丙丁"),("规范条例第一版","规范条例第二版")]:
            self.assertTrue(sample.similar(s,t))
            self.assertTrue(sample.similar(t,s))

    def test_text_index(self):
        corpus=["运输条例第七条应当做这样的操作","aaabbbc","通用航空国家管理规定"]
        search=sample.CopyIndex(corpus)
        for t in corpus+["运输条例","完全不同","cbbbaaa","通用航空国家管理办法","通用航空国家管理规程"]:
            self.assertEqual(search.overlaps(t),any(sample.similar(t,v) for v in corpus))

    def test_not_full_sentence(self):
        self.assertFalse(sample.qualified("第十一条"+"文本"*22+"；"))

    def test_not_phone(self):
        self.assertFalse(sample.qualified("第十一条"+"文本"*22+"10000000000。"))

    def test_near_titles_transitive(self):
        papers={k:dict(name=n,listed=n,sha=k,page=k,url=k) for k,n in zip(
            "abc",["净空环境规章","净空环境规章实施办法","实施办法"])}
        self.assertEqual(len(set(sample.clusters(papers,set(),set(),set(),{}).values())),1)

    def test_near_old(self):
        papers={"x":dict(name="甲规章第一卷",listed="甲规章",sha="h",url="",page="p")}
        self.assertFalse(sample.clusters(papers,{"甲规章"},set(),set(),{}))

    def test_old_hash(self):
        papers={"x":dict(name="新名字",listed="新名字",sha="h",url="",page="p")}
        self.assertFalse(sample.clusters(papers,set(),{"h"},set(),{}))

    def test_quota_matching(self):
        k=src.OTHER
        options=[("x",{"unit_id":"1"},{"a":k,"b":k}),("y",{"unit_id":"2"},{"a":k})]
        with patch.object(sample,"TARGET",{k:1}), patch.object(sample,"FILTERS",["a","b"]):
            self.assertEqual(len(sample.assignment(options,{"x":"x","y":"y"})),2)
            self.assertEqual(len(sample.assignment(options,{"x":"x","y":"x"})),1)

    def test_no_claims_on_empty(self):
        c={"T":{"span":[0,3,"第一条"],"title":"说明"},"context":{},"links":[],"groups":[],"clues":[]}
        raw=pred.pipe.import_text('{"rules":[]}')
        self.assertEqual(pred.pipe.decode.decode(c,"x",raw)["rules"],[])
        group, mapping=drive.val.control_jobs({"x":c},{"replies":{"whole":{"x":raw}}})
        self.assertEqual((group,mapping),([],{}))


if __name__=="__main__":
    unittest.main()

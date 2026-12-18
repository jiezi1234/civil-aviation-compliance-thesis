"""Negative and positive cases for scoped source retrieval and atomic decoding."""
from copy import deepcopy
from contextlib import closing
import json
import sqlite3
import unittest

import caac_whole_context as ctx
import caac_whole_decode as dec
import caac_whole_inspect as inspect
import caac_whole_panel as panel
import caac_whole_pipeline as pipe
import caac_whole_tasks as task
import caac_whole_validation_panel as v
import caac_whole_transfer_panel as w
from caac_whole_tasks import sg


def case(t):
    return dict(T={"span":[0,len(t),t]}, context={}, links=[], clues=[], groups=[])


def readout(text):
    return dict(id="test",text=text,usage={"finish":"stop"})


class Retrieval(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows=ctx.read(ctx.CONTEXT)["cases"]

    def test_complete(self):
        self.assertEqual(len(self.rows),29)
        self.assertEqual(len(ctx.targets()),29)

    def test_rebuild(self):
        self.assertEqual(ctx.build(),ctx.read(ctx.CONTEXT))

    def test_exclusion(self):
        items=panel.excluded()+sum((ctx.read(x)["entries"] for x in (panel.PANEL,v.V,w.DEST)),[])
        for k in ("source_id","file_sha256"):
            self.assertEqual(len(items),len({r[k] for r in items}))
        self.assertEqual(len(items),171)

    def test_context_version(self):
        for row in self.rows.values():
            for x in row["context"].values():
                self.assertNotEqual(x["unit_id"],row["T"]["unit_id"])
                for k in ("doc_version_id","file_sha256","source_id"):
                    self.assertEqual(x[k],row["T"][k])

    def test_exact_scope(self):
        for s,label in (("Q09","第二十二条"),("Q10","第十五条"),("Q19","第二条")):
            c=self.rows[s]
            q,=(x for x in c["links"] if x["kind"]=="citation")
            self.assertEqual(c["context"][q["ref"]]["label"],label)
            self.assertEqual(q["authority"],"context_only")

    def test_ambiguous_neighbours_are_not_citations(self):
        self.assertTrue(any(x["authority"]=="lead_only" for x in self.rows["Q18"]["links"]))
        self.assertFalse(any(x["kind"]=="citation" for x in self.rows["Q22"]["links"]))

    def test_window(self):
        for x in self.rows.values():
            self.assertLessEqual(len(x["context"]),ctx.MAX_CTX)
            self.assertLessEqual(sum(len(r["span"][2]) for r in x["context"].values()),ctx.MAX_CHARS)

    def test_article_numbers(self):
        for name,n in (("第九条",9),("第十三条",13),("第二十条",20),("第九十九条",99),("第１２条",12),
                       ("第33.6条",None),("附件一",None)):
            self.assertEqual(ctx.number(name),n)

    def test_no_adjacent_across_heading_or_gaps(self):
        a=dict(label="第十条",heading_path='["第二章"]',unit_id="k:U00012",doc_version_id="v")
        b=dict(a,label="第九条",unit_id="k:U00011")
        self.assertTrue(ctx.previous(a,b))
        for k,v in (("heading_path","[]"),("unit_id","k:U00010"),("doc_version_id","m"),("label","第七条")):
            self.assertFalse(ctx.previous(a,dict(b,**{k:v})))

    def test_multiple_definitions(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory=sqlite3.Row
            db.execute("CREATE TABLE clause(unit_id,doc_version_id,label,heading_path,body_text)")
            db.executemany("INSERT INTO clause VALUES(?,?,?,?,?)",[
                ("f:U00001","v","第一条","[]","本办法所称任务，是指材料核验。"),
                ("f:U00002","v","第二条","[]","本办法所称任务，是指提交附件。"),
                ("f:U00003","v","第三条","[]","单位应当完成任务。")])
            c=dict(db.execute("SELECT * FROM clause WHERE label='第三条'").fetchone())
            r,=ctx.origins(db,c)
            self.assertIsNone(r[2])
            self.assertEqual(r[4],"multiple_definitions")

    def test_pair_has_no_prior_answers(self):
        jobs=task.plan(self.rows)
        self.assertEqual(len(jobs),66)
        self.assertEqual(len(ctx.paired(self.rows)),8)
        for j in jobs:
            x=json.loads(j["body"]["messages"][1]["content"])
            self.assertLessEqual(set(x),{"T","标题","X","检索线索"})
            self.assertEqual(x["T"],self.rows[j["sid"]]["T"]["span"][2])
            if j["step"]=="alone":
                self.assertEqual(set(x),{"T","标题"})

    def test_ablation_identical_instructions(self):
        jobs=task.plan(self.rows)
        for sid in ctx.paired(self.rows):
            a,b=[j for j in jobs if j["sid"]==sid and j["provider"]=="deepseek"]
            self.assertEqual(a["body"]["messages"][0],b["body"]["messages"][0])
            self.assertEqual(a["body"]["max_tokens"],b["body"]["max_tokens"])
            self.assertNotEqual(a["id"],b["id"])


class Decoding(unittest.TestCase):
    def setUp(self):
        self.tr=dict(issues=[],traces=[])

    def test_repeated_head(self):
        a=dec.action("甲报告乙。丙报告丁。",dict(h="报告",b="报告丁"),"a")
        self.assertEqual(a["h"],[6,8,"报告"])
        self.assertEqual(a["traces"][0]["method"],"body")

    def test_ambiguous(self):
        self.assertIsNone(dec.locate("甲乙乙","乙",self.tr,"s"))
        self.assertEqual(self.tr["issues"][0]["code"],"ambiguous")

    def test_ordinals(self):
        self.assertEqual(dec.locate("中中中",["中中",2],self.tr,"s"),[1,3,"中中"])
        for i in (0,-1,True,3,"2",1.0):
            self.assertIsNone(dec.locate("中中中",["中中",i],self.tr,"s"))

    def test_do_not_fix_wrong_ordinal(self):
        row=dec.action("检查并检查材料",dict(h=["检查",1],b="检查材料"),"a")
        self.assertIn("head_outside_body",{e["code"] for e in row["issues"]})

    def test_no_joined_quote(self):
        a=dec.action("不得迟报、瞒报。",dict(h="瞒报",b="不得瞒报"),"k")
        self.assertIsNone(a["b"])
        self.assertEqual(a["h"][2],"瞒报")

    def test_no_alias_from_future(self):
        self.assertIsNone(dec.relation("其职责由甲负责",self.tr,"link",["其","甲"],None))
        self.assertEqual(self.tr["issues"][-1]["code"],"scope_collision")

    def test_alias_insertion(self):
        t="设备管理机构（以下简称管理机构）登记。"
        a,b=dec.relation(t,self.tr,"link",["管理机构","设备管理机构"],None)
        self.assertGreater(a[0],b[1])

    def test_unrelated_context(self):
        q=ctx.read(ctx.CONTEXT)["cases"]["Q18"]
        lead=next(x for x in q["links"] if x["authority"]=="lead_only")
        self.assertIsNone(dec.support(q,self.tr,[lead["trigger"][2],lead["ref"],q["context"][lead["ref"]]["span"][2]]))

    def test_unrelated_definition(self):
        q=ctx.read(ctx.CONTEXT)["cases"]["Q24"]
        self.assertIsNone(dec.support(q,self.tr,["系统","X1","为了规范"]))
        self.assertIsNone(dec.support(q,self.tr,["系统","X9","系统"]))

    def test_do_not_borrow_predicate(self):
        c=ctx.read(ctx.CONTEXT)["cases"]["Q10"]
        proposal=dec.decode_rule(c,"O",0,dict(s=["建设单位"],acts=[dict(h="提出审查申请",b="提出审查申请")]))
        self.assertIsNone(proposal["acts"][0]["h"])

    def test_parse_guards(self):
        for s in ('{"rules":[1],"rules":[2]}','{"rules":[NaN]}','{"rules":[]}','not json'):
            with self.assertRaises(sg.Invalid):
                inspect.load_items(readout(s),"rules")

    def test_partial_completion(self):
        r=readout('{"rules":[{}]}')
        r["usage"]["finish"]="length"
        with self.assertRaises(sg.Invalid):
            inspect.load_items(r,"rules")

    def test_malformed_record_localized(self):
        src=dict(s=["申请人"],via="明示",m="应",op="单",join="单",
                 acts=[None,dict(h="保存",b="保存文件",time=["明年"],docs=["文件"])])
        row=dec.decode_rule(case("申请人应保存文件。"),"s",0,src)
        self.assertEqual(len(row["acts"]),2)
        self.assertTrue(row["acts"][0]["issues"])
        self.assertEqual(row["acts"][1]["time"],[])
        self.assertEqual(row["acts"][1]["docs"][0][2],"文件")

    def test_preview_and_ad_hoc_read(self):
        c=ctx.read(ctx.CONTEXT)["cases"]["Q05"]
        payload=pipe.preview(c,"unseen")
        self.assertFalse(payload["dispatched"])
        prop=pipe.import_text(sg.pack({"rules":[dict(s=["运营人"],via="明示",m="应",op="单",join="单",
                                                      acts=[dict(h="制定",b="制定航空安保方案")])]}))
        out=pipe.infer(c,"unseen",prop)
        self.assertEqual(out["issued"],0)
        self.assertEqual(out["case"]["cards"][0]["triage"]["route"],"review_incomplete")
        self.assertFalse(out["case"]["cards"][0]["triage"]["publish"])


if __name__=="__main__":
    unittest.main()

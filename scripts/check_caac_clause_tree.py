"""Lossless structure and fragment-specific parsing checks. No credentials or saved predictions."""
from copy import deepcopy
import random
import unittest

from caac_whole_tasks import sg
import caac_clause_tree as tree
import caac_clause_audit as audit
import caac_clause_reading as reader
import caac_clause_meaning as meaning


class Structure(unittest.TestCase):
    def build(self,t):
        result=tree.build(t)
        self.assertEqual(t,"".join(x["span"][2] for x in result["leaves"]))
        self.assertEqual(result["sha"],sg.digest(t))
        self.assertEqual(result,tree.build(t))
        for i,x in enumerate(result["leaves"],1):
            self.assertEqual(i,x["i"])
            for v in x["connectors"]:
                self.assertEqual(sg.span(t,*v),v)
            self.assertTrue(all(result["nodes"][j]["kind"]=="item" for j in x["items"]))
        return result

    def test_nested(self):
        g=self.build("一、办理：\n（一）申请；\n（二）审核。二、备案。")
        self.assertEqual([x[1] for x in tree.neutral(g)],[[1],[1,1],[1,2],[2]])
        self.assertEqual({n["kind"] for n in g["nodes"]},{"article","paragraph","item","list","fragment","clause"})

    def test_nested_categories(self):
        g=self.build("（1）流程：①记录；②保存；（2）监督。")
        self.assertEqual([x[1] for x in tree.neutral(g)],[[1],[1,1],[1,2],[2]])

    def test_reference(self):
        g=self.build("适用第（一）、（二）项和第（三）项规定，不适用第（四）项。")
        self.assertFalse(any(x["items"] for x in g["leaves"]))

    def test_marker_variants(self):
        for s in ("一、登记；二、复核。","(1)登记；(2)复核。","1.登记；2.复核。","（a）登记；（b）复核。",
                  "A.登记；B.复核。","①登记；②复核。","第九条（一）登记；（二）复核。"):
            with self.subTest(s=s):
                self.assertEqual([x[1] for x in tree.neutral(self.build(s))],[[1],[2]])

    def test_gap(self):
        g=self.build("（一）登记；（三）复核。")
        self.assertIn("index_gap",[x[0] for x in g["issues"]])

    def test_restart(self):
        g=self.build("（一）询问；（二）调查。另有规定：（一）报告；（二）登记。")
        self.assertEqual(sum(x["kind"]=="list" for x in g["nodes"]),2)

    def test_sentence_inside_item_and_tail(self):
        g=self.build("有下列要求：（一）登记。核对后发放；（二）归档。\n职责另行明确。")
        self.assertEqual([x[1]for x in tree.neutral(g)],[[],[1],[1],[2],[]])
        self.assertIn("check_list_tail",[a[0]for a in g["issues"]])

    def test_numeric(self):
        g=self.build("应当在09:30前，提交1,000份《材料、方案》。比例为3：1或3.25%。")
        self.assertEqual(len(g["leaves"]),3)

    def test_titles(self):
        g=self.build('《规定（草案，版本二）》的“第一条；第二条”均适用。')
        self.assertEqual(len(g["leaves"]),1)

    def test_unnumbered(self):
        g=self.build("负责选拔、培训、复核和考评等工作。")
        self.assertEqual(len(g["leaves"]),3)
        self.assertEqual(g["leaves"][-1]["connectors"][-1][2],"和")

    def test_suspicious_brackets(self):
        g=self.build("收取《申请材料。")
        self.assertEqual(g["issues"][0][0],"unmatched_open")

    def test_invalid_input(self):
        for s in ("",None,"  ","甲"*100001):
            with self.assertRaises(sg.Invalid):
                tree.build(s)

    def test_detect_corruption(self):
        t="第七条 经办人：（一）检查；（二）签署。"
        original=self.build(t)
        for change in (lambda g:g["leaves"].pop(),lambda g:g["nodes"][0].update(stop=1),
                       lambda g:g["nodes"][0]["children"].append(0),
                       lambda g:g["leaves"][-1].update(span=[0,1,"第"])):
            g=deepcopy(original)
            change(g)
            with self.assertRaises(sg.Invalid):
                tree.verify(t,g)

    def test_fragment_properties(self):
        rng=random.Random(401)
        pieces=["甲","（一）","（二）","“姓名、单位”","《报告》","3：1","，","；","。","或者","：","\n","😀","  ","检查"]
        for _ in range(320):
            t="第七条 管理机构"+"".join(rng.choices(pieces,k=rng.randint(2,35)))
            self.build(t)

    def test_headings_are_hints(self):
        for q,expected in [("不得实施以下行为：","work"),("应当提交下列材料：","materials"),
                           ("有下列情形之一的，予以处理：","trigger"),("说明：","unspecified")]:
            t=q+"（一）甲；（二）乙。"
            self.assertEqual(audit.geometry(t,self.build(t))["lists"][0]["type"],expected)


class Parse(unittest.TestCase):
    def decode(self,t,raw,subset=None,finish="stop"):
        if type(raw)!=str:
            raw=sg.pack(raw)
        return reader.read(t,tree.build(t),dict(text=raw,usage=dict(finish=finish)),subset)

    def test_duplicate_key(self):
        r=self.decode("应检查。",'{"parts":[],"parts":[],"acts":[]}')
        self.assertEqual(r["issues"][0]["code"],"Invalid JSON")

    def test_non_finite(self):
        r=self.decode("应当检查。",'{"parts":[],"acts":[NaN]}')
        self.assertIsNone(r["raw_count"])

    def test_unsupported_format(self):
        for payload in ["[]","null",'{"parts":[],"answers":[]}','{"parts":[],"acts":[],"extra":"yes"}']:
            r=self.decode("应检查。",payload)
            self.assertIsNone(r["raw_count"])

    def test_truncation(self):
        r=self.decode("应检查。",dict(parts=[[1,"行为","检查",[]]],acts=[]),finish="length")
        self.assertEqual(r["issues"][0]["code"],"incomplete_reply")
        self.assertEqual(r["units"][0]["uses"],["未定"])

    def test_logged_format_repair(self):
        raw='{"parts":[[1,"要求","检查",[1]]],[2,"说明","说明",[]]],"acts":[{"i":1,"k":"要求","m":"应","h":"检查","s":"机场"}]}'
        r=self.decode("机场应检查。说明。",raw)
        self.assertEqual([x["code"] for x in r["repairs"]],["extra_closing_bracket","function_alias","singleton_role"])
        self.assertEqual(r["units"][0]["actions"][0]["event"]["actors"][0][2],"机场")

    def test_duplicate_piece(self):
        r=self.decode("检查。",dict(parts=[[1,0,None,[]],[1,"行为","检查",[]]],acts=[]))
        self.assertEqual(r["units"][0]["uses"],["未定"])

    def test_no_unrequested_action(self):
        r=self.decode("检查，备案。",dict(parts=[[2,"行为","备案",[]]],acts=[dict(i=1,h="检查",k="要求",m="应")]),[2])
        self.assertEqual(len(r["units"]),1)
        self.assertEqual(r["rejected"][0]["code"],"unrequested_action")

    def test_same_lemma(self):
        t="先检查再检查。"
        ls=tree.build(t)["leaves"]
        with self.assertRaises(sg.Invalid):
            meaning.locate(t,ls,"检查")
        self.assertEqual(meaning.locate(t,ls,["检查",2]),[4,6,"检查"])

    def test_bad_occurrence(self):
        t="先检查再检查。"
        ls=tree.build(t)["leaves"]
        for x in (["检查",False],["检查",3],["检查",-1],[0,"检查"],[99,"检查"],[],{},None):
            with self.assertRaises(sg.Invalid):
                meaning.locate(t,ls,x)

    def test_anchored_move(self):
        r=self.decode("应当核实资料、证件并登记。",dict(parts=[[1,"材料","资料",[2]],[2,"行为","登记",[]]],
              acts=[dict(i=1,k="要求",m="应",h="登记",b="核实资料、证件并登记")]))
        self.assertEqual(r["units"][1]["actions"][0]["i"],2)
        self.assertEqual(r["repairs"][0]["code"],"core_in_body")

    def test_cross_item_move_rejected(self):
        r=self.decode("（一）申请；（二）核准。",dict(parts=[],acts=[
            dict(i=1,k="要求",m="应",h="核准",b="申请；（二）核准")]))
        self.assertEqual(len(r["rejected"]),1)

    def test_one_corrupt_role(self):
        r=self.decode("机构检查。",dict(parts=[[1,"行为","检查",[]]],
              acts=[dict(i=1,k="要求",m="应",h="检查",s=["不存在","机构"],b="不存在")]))
        a=r["units"][0]["actions"][0]
        self.assertEqual(a["event"]["actors"],[[0,2,"机构"]])
        self.assertEqual(a["body"][2],"检查")
        self.assertIn("s_not_in_source",a["issues"])

    def test_bad_enums(self):
        r=self.decode("机构检查。",dict(parts=[[1,"foo","机构",[]]],acts=[
          dict(i=1,h="检查",m="推定",k="要求",g=True,p=[],op="置信")]))
        a=r["units"][0]["actions"][0]
        self.assertIsNone(a["group"])
        self.assertEqual(a["event"]["action_logic"],"未知")
        self.assertEqual(a["event"]["mode"],"未知")

    def test_fragments_isolated(self):
        r=self.decode("检查。备案。",dict(parts=[[1,"行为","伪造",[]],[2,"行为","备案",[]]],
                     acts=[{},False,dict(i=1,k="要求",m="应",h="编造"),dict(i=2,k="要求",m="应",h="备案")]))
        self.assertEqual(len(r["rejected"]),3)
        self.assertEqual(r["units"][0]["uses"],["未定"])
        self.assertEqual(r["units"][1]["actions"][0]["event"]["focus"][2],"备案")


if __name__=="__main__":
    unittest.main()

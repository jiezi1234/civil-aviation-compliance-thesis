"""Checks over real source lookups and deliberately degraded development paths."""
from collections import Counter
from copy import deepcopy
from contextlib import closing
import unittest

import caac_qa_benchmark as qa
import caac_qa_reserve as reserve
import caac_qa_review_notes as notes
import caac_review_explorer as page
from caac_qa_benchmark import paths,sg,read,pack


class Paths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sg.readonly()
        cls.addClassCleanup(cls.db.close)
        cls.r, cls.e = paths.evidence(cls.db)

    def test_positive_negative(self):
        z = paths.probes(self.db)
        self.assertEqual([len(z[k]) for k in ("positive","negative")],[13,9])
        self.assertTrue(all(x["checked"] and x["protected"] for x in z["positive"]))
        self.assertTrue(all(x["checked"] for x in z["negative"]))

    def test_switch_jurisdiction(self):
        for location, want in [(True,"事件发生后12小时内"),(False,"事件发生后24小时内"),(None,None)]:
            r = paths.route(self.r,self.e,"start","period",dict(paths.FIX,domestic=location))
            self.assertEqual(r["answer"],want)
            self.assertFalse(r["official"])

    def test_depth(self):
        for n, target in enumerate(("start","form","deadline","channel")):
            route, = paths.search(self.r,self.e,"start",target,n)
            self.assertEqual(len(route),n)
            if n:
                self.assertEqual(paths.search(self.r,self.e,"start",target,n-1),[])
        for x in (-1,False,4):
            with self.assertRaises(sg.Invalid):
                paths.search(self.r,self.e,"start","form",x)

    def test_direct_entry_requires_emergency(self):
        out = paths.route(self.r,self.e,"deadline","period",dict(paths.FIX,emergency=None))
        self.assertEqual(out["status"],"scope_unconfirmed")
        self.assertIsNone(out["answer"])

    def test_path_cut(self):
        for n in (0,1,2):
            partial = self.e[:n]+self.e[n+1:]
            answer = paths.route(self.r,partial,"start","restore",dict(paths.FIX,outage=True,restored=True))
            self.assertEqual(answer["status"],"insufficient_path")
        result = paths.route(self.r,self.e+[self.e[0]],"start","period",paths.FIX)
        self.assertEqual(result["status"],"ambiguous_path")

    def test_version_and_endpoint_corruption(self):
        for k,v in [("unit_id","other_unit"),("doc_version_id","foreign_version"),
                    ("file_sha256","!"),("span",[0,1,"!"])]:
            edges=deepcopy(self.e)
            edges[1]["evidence"][1][k]=v
            with self.assertRaises(sg.Invalid):
                paths.search(self.r,edges,"start","channel",3)

    def test_mutated_scope_unsupported(self):
        edges=deepcopy(self.e)
        edges[1]["needs"]=[]
        with self.assertRaises(sg.Invalid):
            paths.route(self.r,edges,"start","period",paths.FIX)
        edges=deepcopy(self.e)
        edges[2]["evidence"].pop(0)
        with self.assertRaises(sg.Invalid):
            paths.route(self.r,edges,"start","period",paths.FIX)

    def test_counterfactual_roles(self):
        excerpts = [paths.route(self.r,self.e,start,goal,paths.FIX)["answer"]
                    for start,goal in (("start","signature"),("start","three"),("fill","fill"))]
        self.assertNotIn("航空运输企业",excerpts[0])
        self.assertIn("航空运输企业",excerpts[1])
        self.assertIn("现场确认人员",excerpts[2])

    def test_raw_lookup(self):
        self.assertEqual(qa.compare([[1,2,"甲"]],None),"no_action")
        self.assertEqual(qa.compare([[1,2,"甲"]],[]),"no_value")
        self.assertEqual(qa.compare([[1,2,"甲"]],[[1,2,"甲"]]*2),"partial_or_extra")
        self.assertEqual(qa.compare([[1,2,"甲"]],[[5,6,"甲"]]),"mismatch")


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = read(qa.RESULT)

    def test_rebuild_and_check_neoj(self):
        with closing(sg.readonly()) as db:
            data = qa.evaluate(db)
            rows,_=paths.evidence(db)
        data["neo_sha"]=qa.verify_neo(data)
        self.assertEqual(pack(data),pack(self.r))
        self.assertEqual(qa.format_sheet(data,rows),qa.SHEET.read_text(encoding="utf8"))

    def test_positive_denominators(self):
        m = self.r["metrics"]
        self.assertEqual(len(self.r["questions"]),181)
        self.assertEqual([m[k]["overall"]["exact"] for k in qa.STAGES],[66,93,97])
        self.assertEqual([m[k]["conditions"]["exact"] for k in qa.STAGES],[12,18,22])
        for k in qa.STAGES:
            overall=m[k]["overall"]
            self.assertEqual(overall["total"],181)
            self.assertEqual(sum(overall[x]for x in ("exact","partial_or_extra","mismatch","no_action","no_value")),181)
            self.assertEqual(self.r["empty_field_checks"][k]["empty_reference"],341)

    def test_abstention_is_not_success(self):
        result = self.r["protected"]
        self.assertEqual(result["answered"],0)
        self.assertEqual(result["outcomes"]["source_only"],522)
        self.assertIsNone(result["supported_accuracy"])
        self.assertFalse(result["ready"])
        self.assertFalse(self.r["independent_test"])

    def test_ambiguous_results(self):
        result = self.r["retrieval"]
        self.assertEqual(result["direct_hits"],24)
        self.assertEqual(result["ambiguous_blocked"],result["ambiguous_cases"])
        self.assertEqual(result["ambiguous_cases"],670)

    def test_holdout(self):
        manifest=reserve.select()
        self.assertEqual(manifest,read(reserve.MANIFEST))
        items=manifest["entries"]
        self.assertEqual(len(items),120)
        for k in ("source_id","unit_id","file_sha256","family_sha256"):
            self.assertEqual(len({x[k] for x in items}),120)
        self.assertEqual(set(manifest["length_bands"]),set(reserve.LENGTHS))
        self.assertTrue(all("body_text" not in x and "reference" not in x for x in items))
        self.assertEqual(manifest["questions"],0)
        self.assertEqual(manifest["approved"],0)

    def test_semantic_risks_and_rendering(self):
        with closing(sg.readonly()) as db:
            view=qa.gate.load(db)
            audit=notes.scan(view)
            model=page.extract(view)
        self.assertEqual(audit,read(notes.OUT))
        self.assertEqual(notes.markdown(audit),notes.SHEET.read_text(encoding="utf8"))
        self.assertEqual(audit["issued"],0)
        self.assertEqual(audit["flags"]["complete"],26)
        self.assertEqual(audit["flags"]["complete_with_specific_flags"],16)
        self.assertEqual(len(model["rows"]),24)
        self.assertEqual(sum(len(s["items"]) for s in model["rows"]),97)
        for s in model["rows"]:
            self.assertTrue(any(x["id"] and x["focus"][0]==s["jump"] for x in s["items"]))
        self.assertEqual(page.render(model).encode(),page.FILE.read_bytes())


if __name__=="__main__":
    unittest.main()

"""Cross-article lookups, bounded prompt isolation and original-page counterexamples."""
from contextlib import closing
import unittest

import caac_whole_pipeline as pipe
import caac_whole_references as ref
from caac_whole_tasks import ctx,sg


def row(n,body=None,label=None):
    label=label or f"第{n}条"
    text=label+(body or "正文")
    return dict(unit_id=f"z:U{n:05}",doc_version_id="z",body_text=text,body_sha256=sg.digest(text),
                file_sha256="x",label=label,source_id="id",heading_path='["第一章"]',title="载体",
                url="",page_start=None,page_end=None,review_status="pending",flags="")


def table(*items):
    return ref.endpoint_map({u["unit_id"]:u for u in items})


class ReferencePaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report=ctx.read(ref.REPORT)

    def test_counters(self):
        c=self.report["counts"]
        self.assertEqual((c["clauses"],c["carriers"],c["origins"]),(1572,44,81))
        self.assertEqual((c["old_total"],c["in_packet"],c["long"],c["shared_limit"]),(122,105,13,4))
        self.assertEqual((c["continuation"],c["linked"],c["middle"]),(28,150,3))
        self.assertEqual((c["qualifiers"],c["part_located"],c["part_unresolved"]),(36,35,1))

    def test_every_reference_is_local(self):
        d=self.report
        for origin in d["cases"].values():
            for k in origin["links"]:
                a=origin["origin"]
                for span in (k["group"],k["ref"],k["connector"]):
                    if span:
                        sg.span(a["span"][2],*span)
                for key in [k["unit"],*k["middle"]]:
                    b=d["references"][key]
                    self.assertTrue(all(a[u]==b[u] for u in ("source_id","doc_version_id","file_sha256")))
                    self.assertNotEqual(a["unit_id"],b["unit_id"])
                    self.assertEqual(sg.digest(b["span"][2]),b["body_sha256"])
                for p in k["qualifiers"]:
                    sg.span(a["span"][2],*p["trigger"])
                    for z in [p.get("location"),p.get("lead"),p.get("parent"),*p.get("between",[])]:
                        if z:
                            sg.span(d["references"][k["unit"]]["span"][2],*z)
        self.assertEqual(d["issued"],0)
        self.assertEqual(d["model_calls"],0)

    def test_only_explicit_references(self):
        t="本办法第八条、第十条或者第十一条和《其他规定》第九条。第十二条另有要求。"
        parts=list(ref.principal(t))
        self.assertEqual([v["label"] for v in parts],["第八条","第十条","第十一条"])
        self.assertEqual(parts[2]["connector"][2],"或者")
        self.assertFalse(list(ref.principal("《甲规定》第十条、第二十条。")))

    def test_stops_at_new_sentence(self):
        t="本规定第一条。第二条。其他条文另列。"
        self.assertEqual(len(list(ref.principal(t))),1)

    def test_simple_consecutive_range(self):
        res=ref.resolve(row(9,"按本办法第1条至第3条。"),table(row(1),row(2),row(3)))
        self.assertEqual(res["links"][1]["middle"],[row(2)["unit_id"]])
        self.assertIn(row(2)["unit_id"],res["references"])

    def test_do_not_invent_missing_article(self):
        for cells in ((row(1),row(3)),(row(1),dict(row(2),heading_path='["另一章"]'),row(3)),
                      (row(1),row(8,label="第2条"),row(3)),(row(1),row(2),row(3),row(4,label="第二条"))):
            res=ref.resolve(row(9,"按本办法第1条至第3条。"),table(*cells))
            self.assertEqual(res["links"][1]["range_status"],"range_unresolved")
            self.assertEqual(res["links"][1]["middle"],[])

    def test_no_range_for_dotted_ccar(self):
        a,b=row(1,label="第25.1条"),row(2,label="第25.3条")
        result=ref.resolve(row(4,"本规则第25.1条至第25.3条"),table(a,b))
        self.assertEqual(result["links"][1]["range_status"],"range_unresolved")

    def test_cannot_alias_fullwidth_collision(self):
        result=ref.resolve(row(5,"本规则第3条"),table(row(1,label="第３条"),row(3)))
        self.assertEqual(result["links"][0]["state"],"ambiguous")
        self.assertFalse(result["references"])

    def test_self(self):
        a=row(5,"本规则第5条")
        self.assertEqual(ref.resolve(a,table(a))["links"][0]["state"],"self")

    def test_no_second_hop(self):
        a,b,c=row(1,"本规则第2条"),row(2,"本规则第3条"),row(3,"本规则第1条")
        report=ref.resolve(a,table(a,b,c))
        self.assertEqual(list(report["references"]),[b["unit_id"]])

    def test_wrong_carrier(self):
        with self.assertRaisesRegex(sg.Invalid,"Version mismatch"):
            ref.resolve(row(9,"本规定第1条"),table(dict(row(1),file_sha256="other")))

    def test_scope_one_parent(self):
        t="(a)处置。\n(1)通知。\n(2)受理。\n(b)登记。\n(1)入库。\n(2)核对。"
        a,b=ref.locate(t,ref.selectors("(b)款第(2)项",0))
        self.assertEqual(b["location"][2],"(2)核对。")
        self.assertEqual(b["parent"],a["location"])
        self.assertNotIn("受理",b["location"][2])

    def test_missing_selector_never_uses_sibling(self):
        t="(a)处置。\n(1)甲。\n(2)乙。\n(3)丙。\n(b)登记。\n(1)丁。\n(2)戊。"
        a,b=ref.locate(t,ref.selectors("(b)款第(3)项",0))
        self.assertEqual(a["status"],"located")
        self.assertEqual(b["status"],"unresolved")
        self.assertIsNone(b["location"])

    def test_paragraph_number_not_an_item(self):
        t="第八条　（一）甲；（二）乙。"
        self.assertIsNone(ref.locate(t,ref.selectors("第二款",0))[0]["location"])
        self.assertEqual(ref.locate(t,ref.selectors("第二项",0))[0]["location"][2],"（二）乙。")

    def test_repeated_number_unresolved(self):
        for text in ("（一）甲；（二）乙；（二）丙。","（一）甲；（三）丙。"):
            self.assertIsNone(ref.locate(text,ref.selectors("第一项",0))[0]["location"])

    def test_item_range(self):
        t="（一）甲；（二）乙；（三）丙；（四）丁。"
        q=ref.locate(t,ref.selectors("第一项至第四项",0))
        self.assertEqual([u[2] for u in q[1]["between"]],["（二）乙；","（三）丙；"])

    def test_range_forward_only(self):
        z=ref.locate("（一）甲；（二）乙。",ref.selectors("第二项至第一项",0))
        self.assertEqual(z[1]["status"],"ambiguous_range")

    def test_only_marker_numbering(self):
        self.assertEqual(ref.selectors("一项要求",0),[])
        self.assertFalse(ref.series("仅根据(1)项及(2)项执行",0,13,"1"))

    def test_item_clip_not_whole_parent(self):
        t="(a)甲。\n(1)复查。\n(2)确认。\n(b)乙。\n(1)申报。\n(2)登记。"
        z=ref.locate(t,ref.selectors("(b)款第(2)项",0))
        leaf,=ref.regions(dict(qualifiers=z))
        self.assertEqual(leaf[2],"(2)登记。")
        areas={"X1":[dict(trigger=[0,1,"条"],regions=[leaf])]}
        self.assertTrue(ref.admits(areas,"X1",leaf))
        self.assertFalse(ref.admits(areas,"X1",z[0]["location"]))
        self.assertFalse(ref.admits(areas,"X1",[3,4,"甲"]))

    def test_item_range_keeps_middle(self):
        t="（一）起；（二）中；（三）止；（四）余。"
        z=ref.locate(t,ref.selectors("第一项至第三项",0))
        self.assertEqual(len(ref.regions(dict(qualifiers=z))),3)

    def test_wrong_selector_cannot_supply_supplemental_support(self):
        k=[0,3,"引条文"]
        ok=[10,11,"乙"]
        bad=[14,15,"丙"]
        c=dict(reference_regions={"X1":[dict(trigger=k,regions=[ok])]})
        r=dict(ref=[[k,"X1",ok],[k,"X1",bad]],issues=[])
        ref.filter_evidence(c,dict(rules=[r]))
        self.assertEqual(r["ref"],[[k,"X1",ok]])
        self.assertEqual(r["issues"][0]["code"],"outside_cited_item")
        v=dict(evidence=[dict(source="X1",span=bad)],usable=True,errors=[])
        ref.check_votes(c,{"claim":v})
        self.assertFalse(v["usable"])
        self.assertEqual(v["errors"],["outside_cited_item"])

    def test_review_response_rejects_sibling(self):
        s=dict(T="要求",X={"X1":"甲。乙。丙。"},
               reference_regions={"X1":[dict(trigger=[0,2,"要求"],regions=[[2,4,"乙。"]])]})
        self.assertEqual(pipe.reread.quote(s,["X1",2,3,"乙"]),["X1",2,3,"乙"])
        with self.assertRaisesRegex(sg.Invalid,"Outside cited item"):
            pipe.reread.quote(s,["X1",4,5,"丙"])

    def test_different_item_mentions_need_explicit_trigger(self):
        t,u=[0,2,"第一"],[5,7,"第二"]
        a,b=[4,5,"甲"],[12,13,"乙"]
        areas={"X1":[dict(trigger=t,regions=[a]),dict(trigger=u,regions=[b])]}
        self.assertTrue(ref.admits(areas,"X1",a,t))
        self.assertFalse(ref.admits(areas,"X1",b,t))
        self.assertFalse(ref.admits(areas,"X1",b))

    def test_all_explicit_citations_on_frozen_documents(self):
        affected=held=0
        with closing(sg.readonly()) as db:
            for uid,out in self.report["cases"].items():
                before=ctx.case(db,sg.get_clause(db,uid))
                areas=ref.restrict(before,out)
                affected+=bool(areas["reference_regions"])
                held+=bool(areas["reference_holds"])
                self.assertLessEqual(len(areas["context"]),ctx.MAX_CTX)
                self.assertLessEqual(sum(len(x["span"][2]) for x in areas["context"].values()),ctx.MAX_CHARS)
                self.assertTrue(all(k in areas["context"] for k in areas["reference_regions"]))
        self.assertEqual((affected,held),(10,1))

    def test_mask_all_aliases(self):
        target=row(1,"(a)甲。(b)乙。")
        a=row(9,"本规定第1条(c)款")
        r=ref.resolve(a,table(target))
        original=dict(T=sg.cite(a),context={"X1":sg.cite(target)},links=[
            dict(ref="X1",kind=k,trigger=r["links"][0]["ref"],status="pending",authority="context_only")
            for k in ("citation","alias")])
        packet=ref.restrict(original,r)
        self.assertTrue(original["context"])
        self.assertEqual(packet["context"],{})
        self.assertFalse(any(x["ref"] for x in packet["links"]))

    def test_original_pages_and_prompt_fence(self):
        uid="caac-mhgz-20240103_222566:F001:474019ff1ee8:U00165"
        c=pipe.packet(uid)
        self.assertEqual(c["reference_holds"][0]["selectors"][0][2],"第(4)项")
        link,=c["reference_lookup"]["links"]
        a,b=link["qualifiers"]
        self.assertEqual((a["status"],b["status"]),("located","unresolved"))
        self.assertIn("(3)",a["location"][2])
        self.assertNotIn("(4)",a["location"][2])
        self.assertFalse(c["context"])
        out=pipe.preview(c,"probe")
        self.assertNotIn("安全操控要求",sg.pack(out["requests"]))
        self.assertNotIn("references",sg.pack(out["requests"]))
        self.assertNotIn("reference_lookup",sg.pack(out["requests"]))
        proposal={"rules":[dict(acts=[dict(h="持有",b="持有有效的相应执照和等级")],
                                 ref=[["本规则第92.51条","X1","安全操控要求"]])]}
        v=pipe.infer(c,"probe",pipe.import_text(sg.pack(proposal)))
        self.assertEqual(v["case"]["source_warnings"][-1]["reason"],"reference_scope_unresolved")
        self.assertFalse(v["decode"]["primary"]["rules"][0]["ref"])
        self.assertFalse(v["issued"])

    def test_normal_reference_still_available(self):
        with closing(sg.readonly()) as db:
            raw=ctx.read(ctx.CONTEXT)["cases"]["Q09"]
            row=sg.get_clause(db,raw["T"]["unit_id"])
            new=ref.restrict(raw,ref.get(db,row))
            self.assertEqual(ctx.material(raw),ctx.material(new))
            self.assertFalse(new["reference_holds"])

    def test_overlength_evidence_only(self):
        s=next(s for s,c in self.report["cases"].items() if any(
            x["old"]=="outside_window" and len(self.report["references"][x["unit"]]["span"][2])>ctx.MAX_CHARS
            for x in c["links"]))
        c=pipe.packet(s)
        self.assertTrue(any(len(x["span"][2])>ctx.MAX_CHARS for x in c["reference_lookup"]["references"].values()))
        self.assertLessEqual(sum(len(x["span"][2]) for x in c["context"].values()),ctx.MAX_CHARS)
        self.assertEqual(c["reference_lookup"]["issued"],0)


if __name__=="__main__":
    unittest.main()

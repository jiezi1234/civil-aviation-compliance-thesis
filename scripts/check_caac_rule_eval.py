"""Cross-file reproductions, blindness boundaries, protected lookups and archive checks."""
from collections import Counter
import json
import re
import unittest

import caac_rule_challenge as panel
import caac_rule_challenge_score as score
import caac_rule_eval as audit
import caac_rule_followup as probe
import caac_rule_graph as g
import caac_rule_lab as lab
import caac_rule_policy as policy
import caac_rule_rescore as second
import caac_rule_scan as scan
from caac_rule_graph import sg,read,fingerprint


class Study(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph=read(g.GRAPH)
        cls.report=read(audit.RESULT)
        cls.data,cls.jumps=lab.build(cls.graph,cls.report)

    def test_development_inputs(self):
        self.assertEqual(sg.file_sha(panel.PANEL),scan.SAMPLE_SHA)
        self.assertEqual(sg.file_sha(panel.REFERENCE),score.REF_SHA)
        self.assertEqual(sg.file_sha(panel.EXTRA),probe.PANEL_SHA)
        self.assertEqual(sg.file_sha(panel.EXTRA_REF),probe.LABEL_SHA)
        self.assertEqual(sg.file_sha(panel.reserve.MANIFEST),panel.LOCK)

    def test_no_overlap(self):
        reserved=read(panel.reserve.MANIFEST)["entries"]
        dev=read(panel.PANEL)["entries"]
        extra=read(panel.EXTRA)["entries"]
        self.assertEqual([len(x) for x in (reserved,dev,extra)],[120,21,10])
        rows=reserved+dev+extra
        for key in ("unit_id","file_sha256","source_id","body_sha256","doc_version_id"):
            self.assertEqual(len({r[key] for r in rows}),len(rows))
        self.assertEqual(len({x.get("family",x.get("family_sha256")) for x in rows}),len(rows))
        self.assertFalse({x["file_sha256"] for x in rows} &
                         {r["source"]["file_sha256"] for r in self.graph["rules"].values()})
        self.assertTrue(all(x["status"]=="reserved_unlabeled" for x in reserved))

    def test_q_only_foreign_objects_removed(self):
        protected={r["unit_id"] for r in read(panel.reserve.MANIFEST)["entries"]}
        self.assertFalse(protected & set(self.graph["audit"]))

    def test_frozen_panel_and_score(self):
        self.assertEqual(read(scan.CURRENT),scan.scan())
        self.assertEqual(sg.file_sha(scan.FIRST),score.FIRST_SHA)
        x=read(score.RESULT)
        self.assertEqual(x,score.report())
        self.assertEqual(score.sheet(x),score.SHEET.read_text(encoding="utf8"))
        self.assertEqual(tuple(x["summary"][k]["hit"] for k in ("first","current")),(8,20))
        self.assertEqual(tuple(x["summary"][k]["extra"] for k in ("first","current")),(7,0))

    def test_followup_not_relabelled(self):
        x=read(probe.RESULT)
        self.assertEqual(sg.file_sha(probe.RESULT),second.PROBE_SHA)
        self.assertEqual(x,probe.followup())
        self.assertEqual((x["summary"]["hit"],x["summary"]["miss"],x["summary"]["extra"]),(6,7,2))
        r=read(second.RESULT)
        self.assertEqual(r,second.score())
        self.assertEqual(second.SHEET.read_text(encoding="utf8"),second.markdown(r))
        for k,count in (("S",20),("T",13)):
            stats=r["panels"][k]["summary"]
            self.assertEqual((stats["hit"],stats["miss"],stats["extra"]),(count,0,0))

    def test_missing_prediction_counts(self):
        baseline=read(panel.EXTRA_REF)["entries"]["T04"]
        empty=score.count(baseline,dict(signals=[],quantities=[],held=[]))
        self.assertEqual((empty["hit"],empty["miss"]),(0,1))

    def test_graph_independent_of_labels(self):
        for key in ("logic","graph","quantity","measures","policy"):
            txt=(sg.ROOT/"scripts"/("caac_rule_"+key+".py")).read_text(encoding="utf8")
            self.assertNotRegex(txt,r"\b(?:Q|S|T)\d\d\b|caac_rule_(?:eval|challenge|rescore|followup)|\bLABELS\b")

    def test_queue_does_not_lose_members(self):
        queue=read(audit.QUEUE)
        self.assertEqual(queue,audit.queue(self.graph))
        self.assertEqual(len(queue["units"]),79)
        ids=[k for u in queue["units"].values() for k in u["pending"]["keys"]]
        self.assertEqual(Counter(ids),Counter(self.graph["rules"].keys()))
        for signature,u in queue["units"].items():
            b=policy.bundle(self.graph,u["pending"]["keys"][0])
            self.assertEqual(u["pending"]["claim_sha256"],signature)
            self.assertEqual(signature,fingerprint(b))
            self.assertEqual(u["pending"]["status"],"pending")
            self.assertIsNone(u["pending"]["identity"])

    def test_full_evaluation(self):
        api=policy.Protected()
        r=audit.audit(self.graph,audit.protected_checks(api))
        self.assertEqual(self.report,r)
        summary=r["summary"]
        self.assertEqual(summary["protected"],dict(checks=522,reasons=dict(unknown_action=102,review_missing=420),released=0))
        self.assertEqual([summary[k] for k in ("logic_trials","exception_trials","boundary_trials","non_computable")],
                         [3429,9,48,6])
        self.assertEqual(summary["prior_full_matches"]["now_flagged"],25)
        self.assertEqual(summary["prior_full_matches"]["previously_flagged_still_held"],16)

    def test_zero_fabricated_reviews(self):
        self.assertEqual(self.report["summary"]["published"],0)
        self.assertEqual(sum(not r["blocks"] for r in self.graph["rules"].values()),1)
        self.assertEqual(self.graph["issued"],0)

    def test_html_frozen_data(self):
        html=lab.HTML.read_text(encoding="utf8")
        self.assertEqual(lab.render(self.data),html)
        match=re.search(r'<script id="raw" type="application/json">(.*?)</script>',html)
        self.assertEqual(json.loads(match[1]),self.data)
        self.assertNotRegex(html,r"fetch\(|WebSocket|https?://|innerHTML|eval\(")
        self.assertNotIn("</script><script>fake()",lab.render({"id":"</script><script>fake()"}))

    def test_scenarios_and_jumps(self):
        self.assertEqual(len(self.data["cases"]),28)
        self.assertEqual(len(self.data["sources"]),14)
        names={x["name"] for x in self.data["cases"]}
        self.assertEqual(names,{k for v in self.jumps.values() for k in v})
        self.assertEqual(lab.SHEET.read_text(encoding="utf8"),lab.worksheet(self.graph,self.report,self.jumps))
        for x in self.data["cases"]:
            text=self.data["sources"][x["sid"]]["text"]
            for span in x["highlights"]:
                sg.span(text,*span)

    def test_published_truth_tables_match_logic(self):
        for x in self.data["cases"]:
            if x["kind"]=="logic":
                row=self.report["tables"][x["key"]]
                self.assertEqual(len(x["out"]),3**len(x["options"]))
                self.assertEqual(Counter(x["out"]),Counter({str(i):row[k] for i,k in enumerate(("true","false","unknown"))}))
            elif x["kind"]=="numeric":
                self.assertEqual(x["trials"],self.report["numeric"][x["key"]]["trials"])
            else:
                self.assertEqual(len(x["out"]),9)


if __name__=="__main__":
    unittest.main()

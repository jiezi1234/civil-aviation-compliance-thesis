from contextlib import closing
from types import SimpleNamespace
import unittest

import caac_qa_paths as fixture
import caac_source_graph as sg
from qa_dev import reports, references
from check_cross_support import development


def dev_sources():
    with closing(sg.readonly()) as db:
        records, _ = fixture.evidence(db)
    by_uid = {r["unit_id"]:r for r in records.values()}

    def clause(uid):
        with closing(sg.readonly()) as db:
            row = sg.get_clause(db, uid)
        sg.ensure(row == by_uid[uid], "Development clause drift")
        return sg.cite(row)

    return reports.DialogueSources(SimpleNamespace(
        release="original", records=records, rows=by_uid, clause=clause),development())


class ReportEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = dev_sources()

    def test_q05_only_known_requirements(self):
        out = reports.partial(self.sources, {"domestic":True})
        self.assertEqual(out["missing"], ["confirmed","reportable","emergency"])
        self.assertEqual(out["status"],"clarify")
        self.assertEqual([c["label"] for c in out["citations"]], ["第七十五条","第七十六条","第十三条"])
        self.assertIn("及时通报机场运营人", out["citations"][0]["focus"])
        self.assertFalse(out["paths"])
        self.assertNotIn("12小时",str(out))
        references.handles(self.sources,out["citations"])

    def test_known_scope_and_unresolved(self):
        out = reports.partial(self.sources, {"domestic":True,"confirmed":True,"emergency":True})
        self.assertEqual(out["missing"], ["reportable","is_atc"])
        self.assertNotIn("是否已确认",out["answer"])
        self.assertIsNone(reports.partial(self.sources, fixture.FIX))
        self.assertIn("domestic", reports.pending(dict(confirmed=True,reportable=True,emergency=True)))

    def test_negative_is_not_missing(self):
        for k in ("confirmed","reportable"):
            out = reports.partial(self.sources,fixture.FIX|{k:False})
            self.assertEqual(out["status"],"scope_mismatch")
            self.assertEqual(out["missing"],[])
            self.assertNotIn("第十四条",str(out))

    def test_carrier_change_refused(self):
        data = dev_sources()
        data.base.records["deadline"]["file_sha256"] = "other"
        with self.assertRaises(sg.Invalid):
            data.by_name("ordinary")

    def test_corrected_jurisdiction_recomputes_chain(self):
        for domestic, wanted in [(True, "12"), (False, "24")]:
            out = reports.resolve(self.sources, fixture.FIX|{"domestic":domestic})
            self.assertIn(f"事件发生后{wanted}小时内", out["answer"])
            self.assertEqual([c["label"] for c in out["citations"]], ["第七十六条","第二十八条","第十四条","第二十七条","第十七条"])
            self.assertEqual(out["paths"][0]["source"],"neo4j_cross")
            self.assertEqual(len(out["paths"][0]["steps"]),2)
            self.assertFalse(out["published"])
            references.handles(self.sources,out["citations"])

    def test_nonurgent_and_atc_do_not_reuse_deadline(self):
        ordinary = reports.resolve(self.sources, fixture.FIX|{"emergency":False})
        self.assertFalse(ordinary["paths"])
        self.assertNotIn("第十四条", str(ordinary))
        self.assertIn("不适用于外国航空公司", ordinary["citations"][-1]["focus"])
        atc = reports.resolve(self.sources, fixture.FIX|{"is_atc":True})
        self.assertFalse(atc["paths"])
        self.assertNotIn("12小时", atc["citations"][0]["focus"])
        self.assertEqual(atc["status"], "scope_mismatch")

    def test_changed_path_evidence_refused(self):
        data = dev_sources()
        data.explorer.reader.failure = sg.Invalid("Changed proof")
        out = reports.resolve(data, fixture.FIX)
        self.assertEqual(out["status"],"invalid_evidence")
        self.assertEqual(out["paths"],[])
        self.assertNotIn("12小时",out["answer"])

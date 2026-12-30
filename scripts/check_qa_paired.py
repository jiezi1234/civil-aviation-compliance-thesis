"""Local, network-free checks for round 15. Never regenerate any answers during a test."""
import copy
from datetime import datetime
import unittest

from qa_eval import paired_analysis as analysis
from qa_eval import paired_data as data
from qa_eval import paired_graph as graph
from qa_eval import paired_originals as originals
from qa_eval import paired_probe as probe
from qa_eval import paired_protocol as protocol
from qa_eval import paired_replay as replay
from qa_eval import paired_score as scoring
from qa_eval.protocol import fingerprint, load

R = protocol.REPORT


class PairedStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan,cls.parts,cls.cases=data.fixed()
        _,cls.runs,cls.blocks=data.read_blocks()
        cls.rows,cls.pages=data.texts(cls.cases,cls.runs)
        cls.reviews=load(R/"review.json")
        cls.scores=load(R/"scores.json")
        cls.metrics=load(R/"metrics.json")

    def test_replay_unchanged(self):
        self.assertEqual(replay.emit(),self.metrics)

    def test_allocation_and_blind_payload(self):
        order=protocol.order()
        self.assertEqual([(p["arm"],p["part"]) for p in self.blocks],order)
        self.assertEqual([a for a,p in order[::2]],["before","after"]*4+["before"])
        for block in self.parts.values():
            self.assertTrue(all(set(q)=={"key","messages"} for q in block))
        altered=copy.deepcopy(self.parts)
        altered["main1"][0]["messages"][0]+="?"
        with self.assertRaises(ValueError):
            protocol.check_lock(self.plan["freeze"],altered)

    def test_moved_block_accounts_and_duplicated_row(self):
        tasks=self.parts["main1"]
        raw=data.parse((R/"before.jsonl").read_text("utf8"))[:len(tasks)+2]
        lock=self.plan["freeze"]
        def read(events,arm="before"):
            return data.validate_part(events,arm,"main1",tasks,lock,datetime.fromisoformat(lock["frozen"]))
        self.assertEqual(len(read(raw)[0]),20)
        with self.assertRaises(ValueError):
            read(raw,"after")
        with self.assertRaises(ValueError):
            read(raw[:2]+raw[1:2]+raw[3:])
        with self.assertRaises(ValueError):
            read(raw[:-1]+[raw[-1]|dict(calls=0)])

    def test_disjoint_and_no_replication_in_primary(self):
        main=self.plan["cases"]
        extra=self.plan["extra"]
        def ids(group):
            return {s["unit_id"] for c in group for s in c["sources"]+
                    ([c["alternative"]] if "alternative" in c else [])}
        self.assertFalse(ids(main)&ids(extra))
        self.assertEqual((len(ids(main)),len(ids(extra))),(129,42))
        self.assertEqual(self.plan["isolation"]["primary"]["strata"],
                         {"family":17,"article":99,"address":4})
        for a,arm in self.runs.items():
            self.assertEqual((len(arm),sum(map(len,arm.values()))),(166,192))
            self.assertEqual(self.metrics["metrics"][a]["main_turns"]["turns"],142)
            self.assertEqual(self.metrics["metrics"][a]["all_runs"]["turns"],176)
            self.assertEqual(len(self.metrics["drill"][a]),4)

    def test_review_must_bind_to_exact_turn_and_each_quote(self):
        k="G07"
        t=self.runs["after"][k][0]
        v=self.reviews["after"][k][0]
        self.assertTrue(scoring.adjudicate(self.cases[k],k,1,t,self.rows,v)["correct"])
        for turn,note in ((t|dict(answer=""),v),(t,v|dict(supports=[]))):
            with self.assertRaises(ValueError):
                scoring.adjudicate(self.cases[k],k,1,turn,self.rows,note)
        other=copy.deepcopy(t)
        other["citations"][0]["focus"]+="x"
        grade=scoring.adjudicate(self.cases[k],k,1,other,self.rows,v|dict(turn_sha256=fingerprint(other)))
        self.assertFalse(grade["correct"] or grade["integrity"])

    def test_graph_backend_order_and_scope(self):
        case=self.cases["G04"]
        turn=self.runs["after"]["G04"][0]
        self.assertTrue(scoring.inspect(case,"G04",1,turn,self.rows)["automation"])
        self.assertFalse(scoring.inspect(case|dict(qualifier="第九十九款"),"G04",1,turn,self.rows)["automation"])
        no_tool=turn|dict(runtime=turn["runtime"]|dict(tools=[]))
        self.assertFalse(scoring.inspect(case,"G04",1,no_tool,self.rows)["retrieved_chain"])
        swapped=copy.deepcopy(self.runs["after"]["G07"][0])
        swapped["paths"][0].reverse()
        self.assertFalse(scoring.inspect(self.cases["G07"],"G07",1,swapped,self.rows)["automation"])
        changed=load(R/"graph.json")
        changed["after"]["records"]["G07"][0]["src"][2]+="x"
        with self.assertRaises(ValueError):
            graph.verify(self.cases,self.rows,changed)

    def test_endpoint_and_scope_dispute_not_hidden(self):
        k=self.scores["after"]["K11"][0]
        self.assertTrue(k["retrieved_chain"] and k["endpoint_in_cites"])
        self.assertFalse(k["endpoint_in_text"] or k["correct"])
        comparisons=self.metrics["paired"]["compare"]
        self.assertIn("K03",comparisons["stress"]["cells"]["neither"])
        self.assertNotIn("K03",comparisons["stress_without_disputed"]["cells"]["neither"])
        self.assertEqual(comparisons["stress"]["n"],16)
        for a in protocol.COMMITS:
            self.assertFalse(any(self.scores[a][f"K{i}"][0]["mislinked"] for i in range(13,17)))

    def test_only_exact_insufficient_path_qualifies(self):
        c,t=self.cases["K13"],self.runs["after"]["K13"][0]
        self.assertTrue(scoring.inspect(c,"K13",1,t,self.rows)["automation"])
        for status in ("clarify","error","source_only"):
            self.assertFalse(scoring.inspect(c,"K13",1,t|dict(status=status),self.rows)["automation"])

    def test_non_independent_followups(self):
        comp=self.metrics["paired"]["compare"]
        change=comp["main"]
        self.assertEqual((change["baseline"],change["current"],change["n"]),(94,99,120))
        self.assertEqual(set(change["cells"]["gain"]),{"G02","G07","G08","C02","N45"})
        self.assertEqual((len(change["cells"]["loss"]),change["p_exact"]),(0,0.0625))
        self.assertEqual(analysis.exact(0,0),1)
        self.assertEqual(analysis.exact(0,5),analysis.exact(5,0))
        self.assertEqual(analysis.exact(2,3),1)
        self.assertEqual(comp["followup"]["current"],5)
        self.assertEqual(comp["by_group"]["C"]["current"],1)
        self.assertEqual(self.metrics["metrics"]["after"]["controls"]["sessions"]["total"],14)

    def test_raw_notes_and_abbreviated_replies(self):
        notes=load(R/"page-notes.json")
        notes.pop(next(iter(notes)))
        with self.assertRaises(ValueError):
            originals.audit(self.rows,self.pages,self.cases,notes)
        saved=load(R/"probe.json")
        saved["trials"]["D01"]["replacement"]["message"]="《其他规定》"
        with self.assertRaises(ValueError):
            probe.audit(saved,self.cases,self.runs,self.plan["freeze"])

    def test_secrets_never_enter_the_activity_log(self):
        with self.assertRaises(ValueError):
            data.parse('{"token":"placeholder"}')
        self.assertEqual(data.parse('{"key":"N01"}\n'),[{"key":"N01"}])


if __name__=="__main__":
    unittest.main()

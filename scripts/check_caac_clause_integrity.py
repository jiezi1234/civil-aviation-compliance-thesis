"""Source identity, anti-leakage, deterministic replay and non-release tests."""
from copy import deepcopy
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import caac_clause_pipeline as pipe
import caac_clause_inputs as inputs
import caac_clause_run as run
import caac_whole_gate as gate
from caac_whole_tasks import sg
from check_caac_clause_pipeline import packet,act,data


class Integrity(unittest.TestCase):
    def setUp(self):
        self.t="申请人应当向管理机构提交申请书。"
        self.c=packet(self.t)
        self.sid="demo"
        self.a=data(self.t,["行为"],[act(1,"提交",s=["申请人"],d=["申请书"],to=["管理机构"])])
        self.args=(self.c,self.sid,self.a,self.a,None)

    def test_dry_preview(self):
        with patch.object(run.engine,"live",side_effect=AssertionError("not offline")):
            p=pipe.preview(self.c,self.sid)
        self.assertFalse(p["dispatched"])
        self.assertEqual(p["issued"],0)
        self.assertEqual([x["provider"]for x in p["requests"]],["deepseek","qwen"])
        self.assertNotEqual(p["requests"][0]["id"],p["requests"][1]["id"])
        self.assertEqual(p["requests"][0]["body"]["messages"][1],p["requests"][1]["body"]["messages"][1])

    def test_no_reference_fields(self):
        self.c.update(reference=[{"answer":"hidden-answer"}],prior="prior-answer",predictions="never-supply")
        req=pipe.preview(self.c,self.sid)
        self.assertNotRegex(sg.pack(req["requests"]),r"hidden-answer|prior-answer|never-supply")

    def test_hash_tamper(self):
        self.c["T"]["body_sha256"]="0"*64
        with self.assertRaises(sg.Invalid):
            pipe.infer(*self.args)

    def test_publication_privilege(self):
        self.c["T"]["authority"]="reviewed"
        with self.assertRaises(sg.Invalid):
            pipe.preview(self.c,self.sid)

    def test_context_hash(self):
        x=packet("不同条文。")["T"]
        self.c["context"]["X1"]=x
        x["body_sha256"]=self.c["T"]["body_sha256"]
        with self.assertRaises(sg.Invalid):
            pipe.preview(self.c,self.sid)

    def test_context_not_target(self):
        self.c["context"]["X1"]=packet("受理单位应当查验。")["T"]
        self.a["acts"].append(act(1,"查验"))
        d=pipe.infer(*self.args)
        self.assertEqual(d["coverage"]["decision_counts"]["invalid"],2)
        self.assertEqual(len(d["case"]["cards"]),1)

    def test_no_identity(self):
        for k in ("unit_id","doc_version_id","file_sha256","body_sha256"):
            bad=deepcopy(self.c)
            del bad["T"][k]
            with self.assertRaises(sg.Invalid):
                pipe.preview(bad,self.sid)

    def test_capacity(self):
        for t in ("申请。"*201,"甲"*6001):
            with self.assertRaises(sg.Invalid):
                pipe.preview(packet(t),self.sid)

    def test_stale_reply(self):
        wrong=dict(text=sg.pack(self.a),usage={"finish":"stop"},id=inputs.job(self.c,"other","whole")["id"])
        with self.assertRaises(sg.Invalid):
            pipe.infer(self.c,self.sid,wrong)

    def test_local_scope(self):
        t="应当检查。应当报告。"
        a=data(t,["行为","未定"],[act(1,"检查")])
        b=data(t,["行为","行为"],[act(1,"检查"),act(2,"报告")])
        first=pipe.infer(packet(t),"demo",a,b)
        self.assertEqual([x["i"]for x in first["recheck"]],[2])
        job=first["local_request"]
        body=json.loads(job["body"]["messages"][1]["content"])
        self.assertEqual(body["待判片号"],[2])
        self.assertEqual(body["T"],t)
        self.assertNotIn("acts",body)
        wrong=dict(text=sg.pack(b),usage={"finish":"stop"},id=inputs.job(packet(t),"demo","local",[1])["id"])
        with self.assertRaises(sg.Invalid):
            pipe.infer(packet(t),"demo",a,b,wrong)

    def test_local_injection(self):
        with self.assertRaises(sg.Invalid):
            pipe.infer(*self.args[:-1],self.a)
        with self.assertRaises(sg.Invalid):
            pipe.infer(self.c,self.sid,self.a,None,self.a)

    def test_lost_independent_read(self):
        d=pipe.infer(self.c,self.sid,self.a)
        self.assertEqual(set(d["stages"]),{"primary"})
        self.assertIn("missing_independent_read",d["case"]["source_warnings"])

    def test_no_machine_approval(self):
        d=pipe.infer(*self.args)
        record=dict(authority="draft_only",issued=0,cases={self.sid:d["case"]})
        self.assertEqual(gate.block_release(record),1)
        for key in ("human_approval","version_approval"):
            obj=deepcopy(record)
            obj["cases"][self.sid]["cards"][0][key]=True
            with self.assertRaises(sg.Invalid):
                gate.block_release(obj)

    def test_roundtrip(self):
        d=pipe.infer(*self.args)
        self.assertEqual(pipe.verify(*self.args,json.loads(sg.pack(d))),1)
        self.assertEqual(pipe.infer(*self.args),d)

    def test_tamper_outputs(self):
        d=pipe.infer(*self.args)
        for tamper in (lambda a:a.update(issued=1),lambda a:a["case"].update(released=True),
                       lambda a:a["case"]["cards"][0]["event"].update(actors=[]),
                       lambda a:a["coverage"]["reverse"].clear(),lambda a:a["coverage"]["forward"].clear(),
                       lambda a:a["readings"]["whole"]["units"].clear(),
                       lambda a:a["tree"]["leaves"][0].update(connectors=[[1,2,"某"]])):
            bad=deepcopy(d)
            tamper(bad)
            with self.assertRaises(sg.Invalid):
                pipe.verify(*self.args,bad)

    def test_invalid_raw_preserved(self):
        with TemporaryDirectory() as tmp:
            fn=Path(tmp)/"answer.json"
            fn.write_text('{"parts":[],"acts":[],"parts":[]}',encoding="utf8")
            a=pipe.load_response(fn,"whole","demo")
            r=pipe.infer(self.c,self.sid,a)
            self.assertIsNone(r["readings"]["whole"]["raw_count"])
            self.assertEqual(r["coverage"]["empty"],"unresolved")

    def test_invalid_fields_local(self):
        rng=random.Random(313)
        bad=[False,0,1,None,[],{},["bad"],"伪造",["x",True],[[1,2,3]],-1]
        t="应当申请。应当检查。"
        for _ in range(120):
            a=act(1,"申请",s=["申请人"])
            a[rng.choice(list("ihkmsg")+["to","p","op","cue","b","join"])]=rng.choice(bad)
            source=data(t,["行为","行为"],[a,act(2,"检查")])
            d=pipe.infer(packet(t),"demo",source)
            self.assertEqual(d["case"]["cards"][-1]["event"]["focus"][2],"检查")

    def test_bad_local_cannot_approve(self):
        b=deepcopy(self.a)
        b["parts"]=[]
        d=pipe.infer(self.c,self.sid,self.a,b,'{"parts":[],"acts":[],"acts":[]}')
        self.assertTrue(d["coverage"]["global_issues"])
        self.assertEqual(d["case"]["cards"][0]["status"],"needs_review")

    def test_run_modes(self):
        with self.assertRaises(sg.Invalid):
            run.run("G读",register=True,live=True)
        self.assertEqual(2*run.CAP,run.SCALE)
        self.assertEqual(run.STEPS,("G读","G核","H读","H核"))


if __name__=="__main__":
    unittest.main()

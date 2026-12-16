"""Offline regression tests. Fake replies exercise retry bounds without sending data."""
import json
import unittest
from copy import deepcopy

from caac_prompt_pilot import audit_final, load_jobs, parse, messages, route, run_job


class PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        jobs, ids = load_jobs()
        cls.jobs = {ids[j["targets"][0]["unit_id"]]:j for j in jobs}
        cls.normal = cls.jobs["D32"]
        cls.complex = cls.jobs["D21"]

    def setUp(self):
        self.anchor = dict(target="T1", kind="要求", focus="作出", quote=self.normal["targets"][0]["text"])
        self.fact = dict(self.anchor,actors=["民航局"],times=["２０个工作日内"],conditions=[],
                         exceptions=[],materials=[],recipients=[],qualifiers=[],uncertain="")

    def dump(self, item):
        return json.dumps({"facts":[item]},ensure_ascii=False)

    def run_staged(self,job,*responses):
        replies = iter(responses)
        return run_job(job,lambda msg: (next(replies),{}))

    def test_route(self):
        self.assertEqual(route(self.normal),"direct")
        self.assertEqual(route(self.complex),"split")
        self.assertEqual(route(self.jobs["D35"]),"split")
        self.assertEqual(route(dict(self.normal,review=["boundary"])),"hold")

    def test_no_answer_leak(self):
        user = messages(self.complex,"split")[1]["content"]
        self.assertEqual(set(json.loads(user)),{"targets","context_only"})
        for bad in ("D21","unit_id","stage2_hints","source_id","file_sha256","sample_id","review_status"):
            self.assertNotIn(bad,user)

    def test_direct_and_offset(self):
        record = self.run_staged(self.normal,self.dump(self.fact))
        self.assertEqual(record["status"],"candidate")
        self.assertEqual(record["review_status"],"pending")
        self.assertEqual(record["rounds"][0]["items"][0]["source_span"]["start"],0)
        part = deepcopy(self.jobs["D35"])
        seg = part["targets"][0]
        f = dict(self.fact,focus=seg["text"][:2],quote=seg["text"],actors=[],times=[],kind="其他")
        items, issues = parse(part,self.dump(f),"direct")
        self.assertFalse(issues)
        self.assertEqual(items[0]["source_span"]["start"],seg["start"])

    def test_false_fields_rejected(self):
        for change in (dict(target="T2"),dict(focus="不存在"),dict(quote="…"),dict(actors=["虚构单位"]),
                       dict(actors=[]),dict(times=["20个工作日内"]),dict(hallucination="test")):
            _,issues = parse(self.normal,self.dump(dict(self.fact,**change)),"direct")
            self.assertTrue(issues,change)

    def test_context_not_target(self):
        f = dict(self.fact,quote=self.complex["context_only"][0]["text"])
        _,issues = parse(self.complex,self.dump(f),"enrich")
        self.assertIn("0:quote_missing_or_ambiguous",issues)

    def test_two_steps_and_retry_cap(self):
        job = dict(self.normal,mode="split")
        s, f = self.dump(self.anchor), self.dump(self.fact)
        ok = self.run_staged(job,s,f)
        self.assertEqual([r["step"] for r in ok["rounds"]],["split","enrich"])
        mismatch = self.dump(dict(self.fact,focus="决定"))
        invalid = self.run_staged(job,s,mismatch,"bad JSON")
        self.assertIn("anchor_changed",invalid["rounds"][1]["issues"])
        self.assertEqual(invalid["status"],"needs_review")
        self.assertEqual([r["step"] for r in invalid["rounds"]],["split","enrich","review"])
        fixed = self.run_staged(job,"bad JSON",f)
        self.assertEqual(fixed["status"],"candidate")
        self.assertEqual(len(fixed["rounds"]),2)

    def test_time_cannot_cross_role_boundary(self):
        quote = self.complex["targets"][0]["text"].split("。")[0]
        upload = dict(self.fact,quote=quote,focus="上传",actors=["机场管理机构"],times=["规定的时限要求"])
        _,issues = parse(self.complex,self.dump(upload),"review")
        self.assertEqual(issues,["0:check_time_scope"])

    def test_audit_keeps_model_history(self):
        t=self.complex["targets"][0]["text"]
        first=dict(self.fact,quote=t.split("，包含")[0],focus="报送",actors=["机场管理机构"],
                   recipients=["中国民用航空安全信息系统"],times=[])
        second=dict(self.fact,quote=t[t.index("未上传"):],actors=[],focus="说明",times=[],
                    conditions=["未上传《确认表》","或者","《确认表》填写不完整"])
        raw=dict(job_id=self.complex["job_id"],sample_id="D21",prompt_sha256="mock",
                 rounds=[dict(items=[first,second])],issues=[])
        before=deepcopy(raw)
        checked=audit_final(self.complex,raw)
        self.assertEqual(raw,before)
        a,b=checked["items"]
        self.assertEqual(a["recipients"],[])
        self.assertIn("中国民用航空安全信息系统", a["qualifiers"])
        self.assertEqual(b["conditions"],["未上传《确认表》或者《确认表》填写不完整"])
        self.assertEqual(checked["status"],"needs_review")


if __name__=="__main__":
    unittest.main()

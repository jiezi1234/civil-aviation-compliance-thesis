from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from check_dialogue_reports import dev_sources
from check_dialogue_routing import ROOT
from qa_dev.api import make_app
from qa_dev.dialogue_api import passage, record
from qa_dev.facts import Turn
from qa_dev.references import excerpt


def app(path=":memory:"):
    sources = dev_sources()
    corpus = sources.base
    corpus.rows = {r["unit_id"]:r for r in corpus.records.values()}
    corpus.pieces = {}
    return make_app(corpus,None,{},session_path=path,explorer=sources.explorer)


def start(http):
    r = http.post("/sessions")
    assert r.status_code == 201, r.text
    return {"Authorization":"Bearer " + r.json()["token"]}


def send(http, headers, n, msg, **kwargs):
    return http.post("/sessions/turns", headers=headers, json=dict(revision=n,message=msg,**kwargs))


class DialogueHTTP(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(TestClient(app()))
        self.auth = start(self.http)

    def test_auth_and_isolation(self):
        h = self.http
        self.assertEqual(h.get("/sessions/current").status_code,401)
        self.assertEqual(h.get("/sessions/current",headers={"Authorization":"Bearer "+"x"*43}).status_code,404)
        other = start(h)
        r = send(h,self.auth,0,ROOT)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertEqual(r.json()["session"]["release_id"],h.get("/health").json()["dialogue_release"])
        self.assertEqual(h.get("/sessions/current",headers=other).json()["history"],[])
        self.assertNotIn(self.auth["Authorization"].split()[1],r.text)
        self.assertNotIn("sources",r.json()["session"]["history"][0])

    def test_web_assets_and_examples(self):
        h = self.http
        response = h.get("/")
        self.assertEqual(response.url.path,"/chat")
        self.assertIn("民航合规问答", response.text)
        self.assertIn("frame-ancestors 'none'",response.headers["content-security-policy"])
        examples = h.get("/chat/examples").json()
        self.assertEqual(len(examples),7)
        self.assertIn("Agent 查证",[e["title"] for e in examples])
        self.assertIn("javascript",h.get("/chat/main.js").headers["content-type"])
        self.assertIn("text/css",h.get("/chat/style.css").headers["content-type"])
        self.assertEqual(h.get("/chat/dialogue.sqlite3").status_code,404)

    def test_stale_and_reset(self):
        h = self.http
        r = send(h,self.auth,0,ROOT)
        c = r.json()["reply"]["citations"][0]
        self.assertEqual(h.get("/clauses/"+c["unit_id"]).json()["span"][2],c["text"])
        self.assertEqual(send(h,self.auth,0,"是").status_code,409)
        state = h.post("/sessions/reset",json={"revision":1},headers=self.auth).json()
        self.assertEqual((state["revision"],state["history"],state["context"]),(2,[],{}))
        self.assertEqual(h.delete("/sessions/current",headers=self.auth).status_code,204)
        self.assertEqual(h.get("/sessions/current",headers=self.auth).status_code,404)

    def test_data_validation(self):
        for payload in [dict(message=ROOT),dict(message=ROOT,revision=True),
                        dict(message=ROOT,revision=0,action="admin"),dict(message=ROOT,revision=0,live=True)]:
            r = self.http.post("/sessions/turns",headers=self.auth,json=payload)
            self.assertEqual(r.status_code,422)
        self.assertEqual(self.http.get("/sessions/current",headers=self.auth).json()["revision"],0)

    def test_restore_after_service_restart(self):
        with TemporaryDirectory() as d:
            file = Path(d)/"local.sqlite3"
            with TestClient(app(file)) as h:
                auth = start(h)
                send(h,auth,0,ROOT).raise_for_status()
            with TestClient(app(file)) as h:
                reply = send(h,auth,1,"已确认，符合报告标准，属于紧急事件，不涉及空管").json()
                self.assertIn("12小时",reply["reply"]["answer"])
                self.assertEqual(reply["session"]["revision"],2)

    def test_history_preserves_newest_terms(self):
        for n,msg in enumerate([ROOT,"已确认","符合报告标准","紧急","否","E3 原文"]):
            r = send(self.http,self.auth,n,msg)
            self.assertEqual(r.status_code,200)
        session = self.http.get("/sessions/current",headers=self.auth).json()
        self.assertEqual(len(session["history"]),6)
        self.assertEqual(session["context"]["focus"],"E3")
        self.assertTrue(session["context"]["facts"]["emergency"])
        self.assertEqual(session["history"][-2]["paths"][0]["source"],"neo4j_cross")
        self.assertEqual(session["history"][-2]["paths"][0]["steps"][1]["target"],"E3 第十四条")

    def test_e1_tracks_the_right_turn(self):
        h = self.http
        send(h,self.auth,0,ROOT).raise_for_status()
        send(h,self.auth,1,"已确认，符合报告标准，紧急事件，不涉及空管").raise_for_status()
        for n,label in [(1,"第七十五条"),(2,"第七十六条")]:
            link = f"/sessions/turns/{n}/sources/E1"
            self.assertEqual(h.get(link,headers=start(h)).status_code,404)
            source = h.get(link,headers=self.auth).json()
            self.assertEqual(source["source"]["label"],label)
            self.assertEqual(source["source"]["span"][2][source["start"]:source["end"]],source["focus"])
        self.assertEqual(h.get("/sessions/current",headers=self.auth).json()["revision"],2)

    def test_form_does_not_parse_its_own_labels(self):
        h = self.http
        send(h,self.auth,0,ROOT).raise_for_status()
        changes = dict(confirmed=True,reportable=True,emergency=True,is_atc=False)
        out = send(h,self.auth,1,"更新事件条件",facts=changes,action="followup").json()
        self.assertEqual(out["session"]["history"][-1]["submitted_facts"],changes)
        self.assertEqual(out["session"]["context"]["facts"],changes|{"domestic":True})
        self.assertIn("12小时",out["reply"]["answer"])

    def test_neo4j_action_occurrences(self):
        row = dev_sources().by_name("start")
        text = row["span"][2]
        starts = [text.index("确认"),text.rindex("确认")]
        data = record(Turn(message="谁确认？",revision=0),dict(
            sources={"E1":row},citations=[excerpt(row,"E1")],
            paths=[dict(unit_id=row["unit_id"],source="neo4j",focus_start=i,
                        steps=[dict(relation="STATES",target="确认")]) for i in starts]))
        self.assertNotEqual(data["paths"][0]["fragment"],data["paths"][1]["fragment"])
        for p in data["paths"]:
            self.assertTrue(p["fragment"][p["offset"]:].startswith("确认"))

    def test_clause_boundary_and_truncation(self):
        phrase = passage("第一条　甲方组织演练，乙方参加。",6)
        self.assertEqual(phrase["fragment"], "甲方组织演练，")
        clipped = passage("甲"*50+"负责"+"乙"*50, 50)
        self.assertTrue(clipped["fragment"].startswith("…"))
        self.assertTrue(clipped["fragment"].endswith("…"))
        self.assertEqual(clipped["fragment"][clipped["offset"]:][:2],"负责")

"""Opt-in integration tests against the existing development databases. No paid requests."""
import os
import unittest
from unittest.mock import patch

from dotenv import dotenv_values
from fastapi.testclient import TestClient

import caac_source_graph as sg
from check_dialogue_api import start, send
from check_dialogue_routing import ROOT
from qa_dev.api import make_app
from qa_dev.corpus import Corpus
from qa_dev.demo import QUESTIONS
from qa_dev.retrieval import Index


@unittest.skipUnless(os.getenv("CAAC_QA_INTEGRATION") == "1","requires Chroma and project Neo4j")
class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        corpus = Corpus()
        index = Index(corpus)
        index.open()
        settings = dotenv_values(sg.ROOT/".env")
        cls.h = cls.enterClassContext(TestClient(make_app(corpus,index,settings)))
        cls.enterClassContext(patch("openai.OpenAI", side_effect=AssertionError("unexpected model request")))

    def setUp(self):
        self.n, self.auth = 0, start(self.h)
        self.addCleanup(self.h.delete,"/sessions/current",headers=self.auth)

    def turn(self, msg, **kwargs):
        r = send(self.h,self.auth,self.n,msg,**kwargs)
        r.raise_for_status()
        self.n += 1
        body = r.json()
        self.assertEqual(body["session"]["revision"],self.n)
        self.assertFalse(body["reply"]["published"])
        return body["session"], body["reply"]

    def test_general_actor_then_ellipsis(self):
        snap, out = self.turn(QUESTIONS["actor"]["question"])
        self.assertEqual((out["model_mode"],out["status"]),("replay","source_only"))
        paths = snap["history"][-1]["paths"]
        self.assertEqual({p["source"] for p in paths},{"neo4j"})
        occurrences = [p for p in paths if p["steps"][0]["target"]=="组织"]
        self.assertGreater(len({p["position"] for p in occurrences}),1)
        for p in occurrences:
            self.assertTrue(p["fragment"][p["offset"]:].startswith("组织"))
        _, answer = self.turn("可以合并实施吗？")
        self.assertIn("合并实施",answer["citations"][0]["focus"])
        self.assertEqual(answer["model_mode"],"local")
        _, full = self.turn("原文呢？")
        self.assertEqual(full["sources"]["E1"]["sample_id"],"N15")

    def test_topic_switch_does_not_use_prior_case(self):
        self.turn(ROOT)
        _, final = self.turn("已确认，符合报告标准，属于紧急事件，不涉及空管")
        self.assertIn("12小时", final["answer"])
        for key, sample in [("gap","N16"),("logic","G02")]:
            snap, out = self.turn(QUESTIONS[key]["question"])
            self.assertEqual(snap["context"]["facts"],{})
            self.assertTrue(out["paths"])
            self.assertTrue(all(p["sample_id"] == sample for p in out["paths"]))
        snap, _ = self.turn(QUESTIONS["outside"]["question"])
        self.assertEqual(snap["context"],{})
        self.assertFalse(self.turn("原文")[1]["citations"])

    def test_free_text_locates_candidates_without_online_call(self):
        _,out = self.turn("谁上传签字确认表？")
        self.assertEqual(out["route"], "local_lookup")
        self.assertTrue(out["choices"])
        chosen = next(c for c in out["choices"] if c["label"]=="第二十八条")
        self.assertIn("签字",self.turn(chosen["ref"])[1]["citations"][0]["focus"])

    def test_turn_id_and_release(self):
        snap, _ = self.turn(ROOT)
        self.assertEqual(snap["release_id"],self.h.get("/health").json()["dialogue_release"])
        self.turn("是")
        snap, _ = self.turn("已确认，符合报告标准，紧急事件，不涉及空管")
        self.assertEqual(snap["history"][-1]["paths"][0]["source"],"neo4j_cross")
        for n,label in [(1,"第七十五条"),(3,"第七十六条")]:
            r = self.h.get(f"/sessions/turns/{n}/sources/E1",headers=self.auth).json()
            self.assertEqual(r["source"]["label"],label)

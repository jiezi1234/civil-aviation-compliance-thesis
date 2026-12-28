from types import SimpleNamespace
import unittest

import caac_source_graph as sg
from qa_dev import references as refs
from qa_dev.facts import Turn


def sample(uid, label, body):
    return dict(unit_id=uid,title="演示文件",label=label,doc_version_id="v",
                body_sha256=sg.digest(body),file_sha256="file",url="https://example.org/doc",
                span=[0,len(body),body])


ROWS = {"a":sample("a","第一条","甲负责组织。乙负责记录。"),
        "b":sample("b","第二条","此为第二条。")}


def turn(msg, ref=None):
    return Turn(revision=1, message=msg, ref=ref)


class Citations(unittest.TestCase):
    def setUp(self):
        self.corpus = SimpleNamespace(clause=ROWS.__getitem__)
        self.cites = [refs.excerpt(ROWS["a"],"E1",0,6), refs.excerpt(ROWS["b"],"E3")]
        self.handles = refs.handles(self.corpus, self.cites)
        self.ctx = {"refs":self.handles}

    def test_recognize(self):
        for text in ["依据是什么？", "给我看看原文", "E3", "请展示 E1 的完整原文", "出处呢", "看一下上条的全文"]:
            with self.subTest(text=text):
                self.assertTrue(refs.looks_like_source(text))
        for text in ["原文说的条件有哪些？", "另一个问题，托运行李延误，请定位原文。"]:
            self.assertFalse(refs.looks_like_source(text))

    def test_reference_choice(self):
        for t in [turn("E1"), turn("请给出第一条"), turn("原文","E1")]:
            self.assertEqual(refs.choose(self.ctx, t)[0], self.handles[0])
        for t in [turn("原文呢"),turn("E2"),turn("E3", "E1"),turn("E1 和 E3")]:
            self.assertEqual(len(refs.choose(self.ctx, t)[1]["choices"]), 2)
        self.assertEqual(refs.choose(self.ctx|{"focus":"E3"},turn("全文"))[0], self.handles[1])
        self.assertIn("还没有", refs.choose({},turn("E1"))[1]["answer"])

    def test_recheck_and_highlight(self):
        self.assertNotIn("text", self.handles[0])
        result = refs.original(self.corpus, self.handles[0])
        self.assertEqual(result["highlighted"],[0,6])
        self.assertEqual(result["citations"][0]["focus"], ROWS["a"]["span"][2])
        self.assertFalse(result["paths"])

    def test_ordinal_is_display_order_and_not_a_clause_number(self):
        for message in ["看第二个依据","给我第二份文件的原文","第二个","选第2个吧"]:
            self.assertTrue(refs.looks_like_source(message))
            self.assertEqual(refs.choose(self.ctx,turn(message))[0]["ref"], "E3")
        self.assertFalse(refs.looks_like_source("第二条说的是什么？"))
        self.assertFalse(refs.looks_like_source("第一个人是谁？"))
        self.assertEqual(refs.choose(self.ctx,turn("第三个"))[1]["status"],"clarify")

    def test_stale_rejected(self):
        for patch in [dict(sha="old"),dict(version="old"),dict(file="old"),
                      dict(quote_sha="wrong"),dict(start=1)]:
            with self.assertRaises(sg.Invalid):
                refs.original(self.corpus,self.handles[0]|patch)
        with self.assertRaises(sg.Invalid):
            refs.handles(self.corpus, [self.cites[0]|{"focus":"未经核验"}])
        with self.assertRaises(sg.Invalid):
            refs.handles(self.corpus, [self.cites[0]]*2)

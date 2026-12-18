"""Reader integrity, presentation-only labels, and article-level navigation."""
from collections import Counter
import json
import re
import unittest

import caac_whole_reader as reader
import caac_whole_verify as verify
from caac_whole_archive import sg, ctx


class Presentation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=reader.build()
        cls.rows=cls.data["cases"]
        cls.published=reader.HTML.read_text("utf-8")

    def test_offline_reproducible(self):
        self.assertTrue(reader.render(self.data)==self.published)
        self.assertTrue(reader.index(self.data)==reader.INDEX.read_text("utf-8"))
        self.assertIn("connect-src 'none'",self.published)
        self.assertNotRegex(self.published,r"<script[^>]+src=")

    def test_json_is_data(self):
        t=reader.render({"a":"</script><script>alert(123)</script> & 告知"})
        raw=re.search('<script id="cases" type="application/json">(.*?)</script>',t).group(1)
        self.assertNotIn("<",raw)
        self.assertNotIn("&",raw)
        self.assertEqual(json.loads(raw)["a"],"</script><script>alert(123)</script> & 告知")

    def test_header(self):
        self.assertEqual((len(self.rows),self.data["issued"],self.data["read_only"]),(44,0,True))
        self.assertEqual(sum(len(c["items"]) for c in self.rows.values()),151)

    def test_controls(self):
        rows=[x for c in self.rows.values() for x in c["controls"]]
        self.assertEqual(Counter(x["stage"] for x in rows),dict(initial=51,repeated=51,contrasts=58))
        self.assertEqual(Counter(x["sid"] for x in rows if x["after"]!=x["before"]),
                         dict(Q09=1,Q11=2,Q21=1,U02=1,U05=1))

    def test_source_chain(self):
        for c in self.rows.values():
            t=c["source"]["span"][2]
            for x in c["items"]:
                sg.span(t,*x["event"]["focus"])
                for a,k,b in x["supplemental"]:
                    sg.span(t,*a)
                    sg.span(c["context"][k]["span"][2],*b)
            for q in c["controls"]:
                for v in q["evidence"]:
                    item=c["source"] if v["source"]=="T" else c["context"][v["source"]]
                    sg.span(item["span"][2],*v["span"])

    def test_positions(self):
        for sid,c in self.rows.items():
            pos=[x["event"]["focus"][0] for x in c["items"]]
            self.assertIn(c["start"],pos,sid)
            self.assertEqual(len(pos),len(set(pos)))
            if sid[0]=="U":
                self.assertIsNone(c["differences"])
            else:
                self.assertEqual(set(c["differences"]["items"]),{x["id"] for x in c["items"]})

    def test_history_is_separate(self):
        for name,n in (("Q",26),("V",7),("W",5)):
            self.assertEqual(sum(c["first"] for s,c in self.rows.items() if s[0]==name),n)
        self.assertFalse(any("first" in c for s,c in self.rows.items() if s[0]=="U"))

    def test_bad_fragment(self):
        href=f"[entry](./{reader.HTML.name}#Q11-0)"
        with self.assertRaisesRegex(ValueError,"Unknown evidence position"):
            verify.links(reader.INDEX,href,{"Q11-52"})

    def test_bad_path(self):
        with self.assertRaisesRegex(ValueError,"Broken path"):
            verify.links(reader.INDEX,"[entry](../../../../outside.invalid)",set())

    def test_vector_source(self):
        verify.images(verify.paths())

    def test_sealed_reports(self):
        self.assertEqual(sg.file_sha(verify.archive.REPORT),verify.REPORT_SHA)
        self.assertEqual(sg.file_sha(verify.graph.PROOF),verify.PROOF_SHA)


if __name__=="__main__":
    unittest.main()

"""Cross-layer extraction, version, evidence and persistence invariants."""
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import caac_neo4j_import as neo
import caac_source_graph as sg
from qa_dev.corpus import RESERVE
from qa_dev.cross_business import business
from qa_dev.cross_index import KINDS, allows_next, article, item_scopes, reference
from qa_dev.cross_route import active_catalog
from qa_dev.cross_store import check_row, install
from qa_dev.cross_reply import query
from qa_dev.cross_search import Explorer, PathRequest
from check_cross_support import development


def record(cat,edge):
    def endpoint(uid):
        return dict(cat.rows[uid],caac_key=uid,caac_import=neo.TAG)
    return dict(src=endpoint(edge.src),dst=endpoint(edge.dst),
                props=edge.properties(cat.release),kind=edge.kind)


class IndexChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = active_catalog()

    def test_frozen_inventory(self):
        d = self.c.describe()
        self.assertEqual((d["clauses"],d["sources"],d["edges"],d["linked_and_support"]),(13762,237,3482,3145))
        self.assertEqual(d["by_type"],dict(zip(KINDS,[3477,3,2])))
        self.assertEqual(d["by_rule"]["named"],22)
        self.assertEqual((d["starts"],d["carriers"]),(1549,244))
        self.assertEqual(d["release_id"],"80975f8843ca0ac28ce22b643386384565fcb4a792dae34df6255d393b0224ae")
        self.assertFalse(d["published"])

    def test_excludes_reserved_endpoints_and_support(self):
        reserved = json.loads(RESERVE.read_bytes())["entries"]
        self.assertEqual(len(reserved),120)
        for field in ("source_id","doc_version_id","body_sha256","file_sha256","unit_id"):
            self.assertFalse({r[field] for r in reserved}&{r[field] for r in self.c.rows.values()})

    def test_alias_requires_unique_definition_in_same_file(self):
        records = {uid:self.c.rows[uid] for link in self.c.links.values() if link.rule=="event_form"
                   for uid in [item["unit_id"] for item in link.evidence]}
        self.assertEqual([e.rule for e in business(records,Counter())],["event_form"])
        definition = next(r for r in records.values() if "以下简称《确认表》" in r["body_text"])
        other = dict(definition,unit_id="unrelated",doc_version_id="foreign-carrier")
        self.assertEqual(len(list(business(records|{"other":other},Counter()))),1)
        ambiguous = dict(definition,unit_id="competing")
        self.assertEqual(list(business(records|{"extra":ambiguous},Counter())),[])
        self.assertEqual(list(business({k:v for k,v in records.items() if v!=definition},Counter())),[])

    def test_item_or_paragraph_does_not_admit_the_rest_of_article(self):
        text = "第八条 内容\n（一）本规定第一条。\n（二）余项。\n（三）本规定第二条。"
        scopes = item_scopes("第（一）、（三）项",text)
        self.assertEqual(len(scopes),2)
        self.assertTrue(all("本规定" in text[a:b] and "余项" not in text[a:b] for a,b in scopes))
        self.assertEqual(item_scopes("第二项",text),[(text.index("（二）"),text.index("（三）"))])
        for spec in ("第一款","第（一）至（三）项","第（四）项"):
            self.assertEqual(item_scopes(spec,text),[])
        self.assertEqual(item_scopes("第一项",text+"\n（一）新表"),[])

    def test_actual_restricted_path_denied(self):
        blocked = []
        for link in self.c.links.values():
            for k in self.c.outgoing.get(link.dst,()):
                nxt = self.c.links[k]
                if not allows_next(link,self.c.rows[link.dst],nxt.evidence[0]["span"][0]):
                    blocked.append((link,nxt))
        self.assertEqual(len(blocked),535)
        first,second = blocked[0]
        out = query(development(self.c),PathRequest(start=first.src,hops=2,end=second.dst),
                    prefix=[first.key,second.key])
        self.assertEqual(out["status"],"insufficient_path")
        self.assertGreater(out["search"]["scope_stops"],0)

    def test_decimal_and_unsupported_extension(self):
        self.assertEqual(article("第２１．４０７条"),"第21.407条")
        self.assertEqual(article("第 １０ 条"),article("第十条"))
        origin = dict(unit_id="left",body_text="本规定第八条之一列明")
        target = dict(unit_id="right",body_text="第八条 原文",label="第八条")
        counts = Counter()
        self.assertEqual(list(reference(origin,target,0,6,"internal",counts)),[])
        self.assertEqual(counts["article_extension"],1)
        origin["body_text"] = "本规定第八条有关规定"
        target["label"] = "第十条"
        self.assertEqual(list(reference(origin,target,0,6,"internal",counts)),[])
        self.assertEqual(counts["unverified_header"],1)

    def test_changed_record_or_endpoint_rejected(self):
        link = next(iter(self.c.links.values()))
        data = record(self.c,link)
        self.assertEqual(check_row(self.c,data),link.key)
        for name,key in (("src","body_text"),("dst","doc_version_id"),("props","release_id"),
                         ("props","evidence_json"),("props","conditions"),("props","published")):
            changed = deepcopy(data)
            changed[name][key] = "changed"
            with self.assertRaises(sg.Invalid):
                check_row(self.c,changed)
        with self.assertRaises(sg.Invalid):
            check_row(self.c,data|dict(src=data["dst"],dst=data["src"]))

    def test_reject_duplicate_projection(self):
        item = record(self.c,next(iter(self.c.links.values())))
        class Tx:
            def run(self,*args,**kw):
                return [item,item]
        with self.assertRaises(sg.Invalid):
            install(Tx(),self.c,write=True)

    def test_graph_cannot_be_substituted_by_the_catalog(self):
        class Transaction:
            def run(self,*args,**kw):
                return []
        class Session:
            @contextmanager
            def begin_transaction(self,**kw):
                yield Transaction()
        class Driver:
            @contextmanager
            def session(self,**kw):
                yield Session()
        @contextmanager
        def absent(*args,**kw):
            yield Driver()
        seed = next(iter(self.c.outgoing))
        with patch("qa_dev.cross_store.neo.connect",absent):
            self.assertEqual(query(Explorer(self.c,{}),PathRequest(start=seed,hops=1))["status"],
                             "invalid_evidence")

    def test_file_mismatch_discards_whole_response(self):
        seed = next(iter(self.c.outgoing))
        with patch("caac_source_graph.verify_file",side_effect=sg.Invalid("drift")):
            out = query(development(self.c),PathRequest(start=seed,hops=1))
        self.assertEqual((out["status"],out["citations"],out["paths"]),("invalid_evidence",[],[]))

"""Build a small, version-bound retrieval inventory using only previous development examples."""
from contextlib import closing
import json

import caac_holdout as families
import caac_neo4j_import as imp
from caac_qa_paths import VERSIONS as PANEL
import caac_source_graph as sg
from caac_source_graph import ensure

WORK = sg.DATA / "qa-pilot-v1"
RESERVE = imp.AUDIT.parents[2] / "知识图谱" / "附件" / "34-独立评测预留清单.json"
MODEL = "text-embedding-v3"
WIDTH = 1024


def separated(row, reserved):
    fields = ("source_id", "doc_version_id", "file_sha256", "body_sha256")
    family = families.digest(families.family(row["title"]))
    ensure(not any(e["family_sha256"] == family or any(e[k] == row[k] for k in fields)
                   for e in reserved), "Protected test source")


class Corpus:
    """Reference material. The graph snapshot is used for verification, never to fake live retrieval."""
    def __init__(self):
        reserved = json.loads(RESERVE.read_bytes())["entries"]
        ensure(len({e["family_sha256"] for e in reserved}) == 120, "Reserve changed")
        self.rows, self.pieces, self.samples = {}, {}, {}
        self.plan = imp.Projection()
        manifest = json.loads(imp.AUDIT.read_bytes())
        with closing(sg.readonly()) as db:
            ensure(sg.logical_sha(db) == imp.SOURCE_SHA, "Source graph changed")
            # Keep the eight comparison documents in the same retrieval experiment.
            # Their hand-labelled paths never enter the service or the index release.
            self.records = {}
            for name,(uid,sha) in PANEL.items():
                row = sg.get_clause(db,uid)
                ensure(row["body_sha256"]==sha,"Comparison source changed")
                self.records[name] = row
            for tag in "GHN":
                payload = json.loads((imp.INPUT / (tag + "-候选子图.json")).read_bytes())
                for node in payload["graph"]["nodes"]:
                    if node["node_type"] == "ClauseVersion":
                        uid = node["attributes"]["unit_id"]
                        self.plan.node("Clause", uid, {"layer":"source"})
                imp.business(self.plan, db, tag, manifest[tag])
            for label, p in self.plan.nodes.values():
                if label == "ClauseVersion":
                    self.samples[p["unit_id"]] = p["sample_id"]
            ensure(len(self.samples)==62, "Wrong candidate pool")
            for key, r in self.records.items():
                ensure(r["unit_id"] not in self.samples, "Overlapping panels")
                self.samples[r["unit_id"]] = "fixture/" + key
            for uid in sorted(self.samples):
                row = sg.get_clause(db, uid)
                separated(row, reserved)
                self.rows[uid] = row
                for part in db.execute("SELECT * FROM piece WHERE parent_id=? ORDER BY chunk_id", (uid,)):
                    a,b = part["evidence_start"],part["evidence_end"]
                    quote = row["body_text"][a:b]
                    ensure(a < b and sg.digest(quote) == part["quote_sha256"], "Wrong piece")
                    context = row["body_text"][:part["context_end"]]
                    text = f"{row['title']} {row['label']} {context}{quote}"
                    self.pieces[part["chunk_id"]] = dict(unit_id=uid, text=text, start=a, end=b,
                              body_sha256=row["body_sha256"], file_sha256=row["file_sha256"],
                              doc_version_id=row["doc_version_id"])
        ensure(len(self.pieces)==98 and {x["unit_id"] for x in self.pieces.values()}==self.rows.keys(),
               "Missing or unexpected development material")
        self.release = sg.digest(sg.pack([imp.SOURCE_SHA, self.plan.inputs, self.pieces,
                                         MODEL, WIDTH, sg.file_sha(RESERVE)]))

    def clause(self, uid):
        ensure(uid in self.rows, "Clause outside development scope")
        with closing(sg.readonly()) as db:
            row = sg.get_clause(db, uid)
        ensure(row == self.rows[uid], "Source changed during query")
        citation = sg.cite(row)
        if uid in self.samples:
            citation["sample_id"] = self.samples[uid]
        return citation

"""Versioned evidence for the project's Q05 reporting dialogue. Development use only."""
from contextlib import closing
import json

import caac_qa_paths as fixture
import caac_source_graph as sg
from .corpus import RESERVE, separated
from .references import excerpt, result

# Supplemental direct readings from the same two carriers as the existing development path.
# They are deliberately NOT added to either arm of the single-turn retrieval experiment.
EXTRA = {
    "notice": ("start", "caac-mhgz-20251201_229272:F001:2749719fb76a:U00077",
               "e00d619b83e967e9a3e0b273d58846c06f2c1e55c76b1771b519e2e5ed01b3c2"),
    "category": ("deadline", "caac-mhgz-20220718_214443:F000:ed10c39ae147:U00016",
                 "e3fb77a5b60ca24257501fc1f7ac7131f3a580385f944684da51e3c145be3acb"),
    "ordinary": ("deadline", "caac-mhgz-20220718_214443:F000:ed10c39ae147:U00018",
                 "caf571d4afc4aaf969343ccbc4685b367c81028e7076d61d9bf41993551e073b"),
}
PROMPTS = {
    "confirmed": "是否已确认属于外来物损伤航空器事件？",
    "reportable": "事件是否符合报告标准？",
    "emergency": "事件是否已被判定为紧急事件？",
    "domestic": "事发地点是否在我国境内？",
    "is_atc": "空管单位是否为事发相关单位？",
}


class DialogueSources:
    def __init__(self, base):
        self.base = base
        self.release = sg.digest(sg.pack(["dialogue-v1", base.release, EXTRA]))
        self.extra_ids = {uid:k for k,(_,uid,_) in EXTRA.items()}

    def clause(self, uid):
        key = self.extra_ids.get(uid)
        if not key:
            return self.base.clause(uid)
        parent, _, sha = EXTRA[key]
        reference = self.base.records[parent]
        with closing(sg.readonly()) as db:
            row = sg.get_clause(db, uid)
        separated(row, json.loads(RESERVE.read_bytes())["entries"])
        sg.ensure(row["body_sha256"] == sha and all(row[k] == reference[k] for k in
                  ("doc_version_id","file_sha256","source_id")), "Dialogue source drift")
        return dict(sg.cite(row), sample_id="dialogue/" + key)

    def by_name(self, key):
        return self.clause(EXTRA[key][1] if key in EXTRA else self.base.records[key]["unit_id"])


def quote(sources, keys):
    rows, quotes = {}, []
    for i, key in enumerate(keys, 1):
        ref = f"E{i}"
        row = rows[ref] = sources.by_name(key)
        quotes.append(excerpt(row, ref, origin="development_case"))
    return dict(sources=rows, citations=quotes, model_mode="local", route="report_case")


def pending(facts):
    if facts.get("confirmed") is False or facts.get("reportable") is False:
        return []
    required = ["confirmed", "reportable", "emergency"]
    if facts.get("emergency") is True:
        required.extend(["domestic", "is_atc"])
    return [name for name in required if name not in facts]


def partial(sources, facts):
    """Show what the evidence can support, without a deadline until the gate is met."""
    missing = pending(facts)
    if facts.get("confirmed") is False or facts.get("reportable") is False:
        return result("scope_mismatch", "当前陈述不满足这条报告路径的前提，不能沿用先前的时限。"
                      "请核对确认结果及报告标准，不能据此推断免除其他要求。",
                      missing=[]) | quote(sources, ["start"])
    if not missing:
        return None
    keys = ["notice", "start"] if facts.get("confirmed") is not True else ["start"]
    parts = []
    if "notice" in keys:
        parts.append("疑似损伤时可先查通报和确认要求。")
    if "emergency" in missing:
        keys.append("category")
    parts.append("现有条件还不能确定填报时限。")
    parts.extend(PROMPTS[k] for k in missing)
    return result("clarify", "".join(parts), missing=missing) | quote(sources, keys)


def resolve(sources, facts):
    """Recompute on every correction. Never reuse a result from a different set of facts."""
    waiting = partial(sources, facts)
    if waiting is not None:
        return waiting
    if facts["emergency"] is False:
        return result("source_only", "已切换为非紧急事件。请核对第十五条的原文和例外。"
                      "当前样例没有核定主体是否适用该条。") | quote(sources, ["start","ordinary"])
    if facts["is_atc"]:
        out = quote(sources, ["deadline"])
        row = out["sources"]["E1"]
        text = row["span"][2]
        marker = "（三）当空管单位为事发相关单位时"
        sg.ensure(text.count(marker) == 1, "Recipient scope changed")
        out["citations"] = [excerpt(row, "E1", text.index(marker), origin="development_case")]
        return result("scope_mismatch", "涉及空管特殊情形，普通报送路径已停止。"
                      "请先核对第十四条第（三）项中的受理范围。") | out
    base = sources.base
    trail = fixture.route(base.records, base.edges, "start", "period", facts, depth=2)
    sg.ensure(trail["status"] == "development_only" and trail["official"] is False
              and trail["ordered"] == ["start","form","deadline"], "Unverified report path")
    out = quote(sources, trail["ordered"])
    rows = list(out["sources"].values())
    steps = []
    for i, edge in enumerate(trail["steps"]):
        fixture.verify_edge(base.records, edge)
        proof = []
        for row, item in zip(rows[i:i+2], edge["evidence"], strict=True):
            sg.ensure(row["unit_id"] == item["unit_id"], "Report endpoint changed")
            sg.span(row["span"][2], *item["span"])
            proof.append(dict(unit_id=row["unit_id"], span=item["span"]))
        steps.append(dict(relation=edge["kind"], target=rows[i+1]["unit_id"], evidence=proof))
    sg.ensure(len(steps)==2 and rows[-1]["unit_id"]==trail["citation"]["unit_id"],
              "Incomplete report path")
    sg.span(rows[-1]["span"][2], *trail["citation"]["span"])
    location = "境内" if facts["domestic"] else "境外"
    response = result("source_only", f"按本轮提供的{location}紧急事件条件，开发样例在 E3 中定位到"
                      f"“{trail['answer']}”这一填报时限。请结合完整原文核对。"
                      "E2 涉及签字确认表，E3 涉及民用航空安全信息报告表。")
    response["paths"] = [dict(source="curated", review="pending",
                              unit_id=rows[0]["unit_id"], steps=steps)]
    return response | out

"""Versioned evidence for the project's Q05 reporting dialogue. Development use only."""
from contextlib import closing
import json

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

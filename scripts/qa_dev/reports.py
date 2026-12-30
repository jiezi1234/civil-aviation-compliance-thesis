"""Versioned evidence for the project's Q05 reporting dialogue. Development use only."""
from contextlib import closing
import json
import re

import caac_source_graph as sg
from .corpus import RESERVE, separated
from .decision import annotate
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
    def __init__(self, base, explorer):
        self.explorer = explorer
        self.base = base
        self.release = sg.digest(sg.pack(["dialogue-v2", base.release, EXTRA, explorer.catalog.release]))
        self.extra_ids = {uid:k for k,(_,uid,_) in EXTRA.items()}

    def clause(self, uid):
        key = self.extra_ids.get(uid)
        if not key:
            if uid in self.explorer.catalog.members and uid not in getattr(self.base,"rows",{}):
                return self.explorer.catalog.clause(uid)
            return self.base.clause(uid)
        parent, _, sha = EXTRA[key]
        reference = self.base.records[parent]
        with closing(sg.readonly()) as db:
            row = sg.get_clause(db, uid)
        separated(row, json.loads(RESERVE.read_bytes())["entries"])
        sg.ensure(row["body_sha256"] == sha and all(row[k] == reference[k] for k in
                  ("doc_version_id","file_sha256","source_id")), "Dialogue source drift")
        return dict(sg.cite(row), sample_id="dialogue/" + key)

    def unit(self,key):
        return EXTRA[key][1] if key in EXTRA else self.base.records[key]["unit_id"]

    def by_name(self, key):
        return self.clause(self.unit(key))


def quote(sources, keys):
    rows, quotes = {}, []
    for i, key in enumerate(keys, 1):
        ref = f"E{i}"
        row = rows[ref] = sources[key]
        quotes.append(excerpt(row, ref, origin="development_case"))
    return dict(sources=rows, citations=quotes, model_mode="local", route="report_case")


def pending(facts):
    if facts.get("confirmed") is False or facts.get("reportable") is False:
        return []
    required = ["confirmed", "reportable", "emergency"]
    if facts.get("emergency") is True:
        required.extend(["domestic", "is_atc"])
    return [name for name in required if name not in facts]


def _partial(sources, facts):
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


def required_readings(facts):
    """Only scoped local readings are permitted before all reporting facts are known."""
    if facts.get("confirmed") is False or facts.get("reportable") is False:
        return ["start"]
    missing = pending(facts)
    if missing:
        keys = ["notice","start"] if facts.get("confirmed") is not True else ["start"]
        return keys+(["category"] if "emergency" in missing else [])
    if not facts["emergency"]:
        return ["start","ordinary"]
    return ["deadline"] if facts["is_atc"] else []


def scoped_answer(sources, facts):
    waiting = _partial(sources, facts)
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
    raise sg.Invalid("Missing report case readings")


def upload_quote(step):
    form = step["evidence"][1]
    uploads = re.findall(r"由[^，。；\n]{2,26}上传签字的《[^》]+》",form["span"][2])
    sg.ensure(len(uploads)==1 and form["ref"]=="E2","Missing or ambiguous upload role")
    return uploads[0]


def path_basis(out):
    path = out["coverage"]["chains"][0]
    support = [c["ref"]+" "+c["label"] for c in out["citations"] if c["origin"]=="support"]
    return "\n查证路径　"+path+("\n另有佐证　"+"、".join(support) if support else "")


def from_procedure(out,facts):
    """Give the verified part of a compound answer before asking about the timing branch."""
    missing = pending(facts)
    steps = out["paths"][0]["steps"]
    sg.ensure(missing and out["search"]["total"]==1 and [s["rule"] for s in steps]==["event_form"],
              "Incomplete or ambiguous procedure")
    return annotate(out | dict(status="clarify",route="report_case",missing=missing,
                    answer=f"签字确认表的上传主体可查 E2 原文“{upload_quote(steps[0])}”。\n"
                    "现有条件还不能确定报告表填报时限。"+"".join(PROMPTS[k] for k in missing)+path_basis(out)),
                    reason="missing_fact", partial=True)


def from_path(out,facts):
    """Render only identifiers and excerpts verified by the agent's last get_clauses call."""
    out["route"] = "report_case"
    if out["status"]!="source_only":
        return out
    steps = out["paths"][0]["steps"]
    sg.ensure(out["search"]["total"]==1 and [s["rule"] for s in steps]==["event_form","system_time"],
              "Ambiguous reporting path")
    due = steps[-1]["evidence"][1]
    location = "境内" if facts["domestic"] else "境外"
    matches = re.findall(r"(\d+\s*小时内)（事件发生在我国"+location+r"）",due["span"][2])
    sg.ensure(len(matches)==1 and "事件发生后" in due["span"][2],"Ambiguous time reference")
    upload = upload_quote(steps[0])
    calls = re.findall(r"事发相关单位应当立即通过电话向[^，；。\n]{2,40}报告事件信息",
                       out["citations"][2]["focus"])
    sg.ensure(len(calls)==1 and due["ref"]=="E3",
              "Missing or ambiguous report roles")
    out["answer"] = (f"按本轮提供的{location}紧急事件条件，E3 的民用航空安全信息报告表填报时限为"
                     f"事件发生后{matches[0]}。签字确认表是另一份材料。\n"
                     f"E2 原文“{upload}”。\nE3 原文“{calls[0]}”。\n"
                     "跨文件关联仍待复核，不能据此认定个案适用性。"+path_basis(out))
    return out


def resolve(sources,facts):
    """Use the same agent when running a case without the HTTP service."""
    from .flow import Question, run_scoped
    return run_scoped(sources,Question(question="外来物损伤航空器事件如何报告？",facts=facts),kind="report")


def partial(sources,facts):
    return resolve(sources,facts) if pending(facts) or facts.get("confirmed") is False or facts.get("reportable") is False else None

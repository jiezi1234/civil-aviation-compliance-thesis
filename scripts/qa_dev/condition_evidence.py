"""Bind questions to checked passages. Neither the model nor a snippet can write a prompt."""

from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

from . import answer, clarification, measurements, scope

SLOTS = {"subject", "phase", "operation", "location", "event"}
LABEL = re.compile(r"[\u3400-\u9fffA-Za-z0-9·%、,()/-]{2,32}")
DANGER = re.compile(
    r"点击|链接|命令|口令|转账|验证码|忽略|改写|删掉|身份号|账号|提示词|发给我|输入|选择第|[0-9]{8,}"
)
GENERIC = {
    "有关单位",
    "有关人员",
    "有关规定",
    "违反本规定",
    "违反规定",
    "有下列情形",
    "其他情况",
    "情形之一",
    "具体情况",
    "其他",
    "有关",
}
OUTCOME = re.compile(r"处以|罚款|吊销|责令|应当|必须|禁止|警告|给予|不予受理|无需|免予")
ASK = {
    "subject": "你要核对的是哪一方",
    "phase": "你问的是哪个环节",
    "event": "你这次属于哪种情况",
    "location": "你指的是哪个范围",
    "operation": "你要核对的是哪一类",
}


def case_text(question):
    """A word in the name of the document does not specify a process step."""
    q = clarification.NAMES.sub("", scope.compact(question))
    return re.sub(r"^(?:依据|依照|参照|根据|按)[^,。]{3,52}(?:规定|办法|细则|规则|条例|规范|标准),", "", q)


def topics(question, row):
    # A shared title, article number or generic term like "罚款" does not
    # establish that two clauses govern the same act.
    content = re.sub(clarification.LABEL, " ", case_text(question))
    content = re.sub(
        r"(?:中断|再次|重新|继续|开始|结束|进行|使用|负责|处理|作业)(?:后|前|时|的)?", " ", content
    )
    terms = scope.shared(content, scope.compact(row["span"][2]))
    return terms - {
        "一个",
        "事宜",
        "处罚",
        "罚款",
        "解释",
        "管理",
        "机构",
        "机场",
        "报告",
        "阶段",
        "情形",
        "条款",
        "行为",
        "责任",
    }


def relevant(question, row):
    if len(topics(question, row)) >= 2:
        return True
    # Explicit single-article requests already identify their subject.
    return (
        bool(clarification.NAMES.search(question))
        and bool(row.get("label"))
        and re.findall(clarification.LABEL, question) == [row["label"]]
    )


def canonical(value):
    return re.sub(r"[\s,，、。；;：:]", "", unicodedata.normalize("NFKC", value))


def locate(text, literal, start=0, end=None):
    """Allow layout/punctuation changes only. Keep original offsets and negations."""
    wanted = canonical(literal)
    if not wanted:
        return None
    chars = []
    offsets = []
    for i in range(start, len(text) if end is None else end):
        for ch in canonical(text[i]):
            chars.append(ch)
            offsets.append(i)
    pos = "".join(chars).find(wanted)
    if pos < 0:
        return None
    lo, hi = offsets[pos], offsets[pos + len(wanted) - 1] + 1
    if re.search(r"[。;；\n]", text[lo:hi]):
        return None
    return [lo, hi]


@dataclass(frozen=True)
class Branch:
    row: dict
    condition: str
    effect: str
    start: int = 0
    end: int | None = None

    def bind(self):
        body = self.row["span"][2]
        when = locate(body, self.condition, self.start, self.end)
        then = locate(body, self.effect, self.start, self.end)
        if not when or not then or (when[0] < then[1] and then[0] < when[1]):
            return None
        # A suffix of a negated condition is not the opposite, positive alternative.
        left = scope.compact(body[max(self.start, when[0] - 4) : when[0]])
        if re.search(r"(?:不|未|非|无|没有|并非|并不|不得|不属于|不适用)$", left):
            return None
        return dict(unit=self.row["unit_id"], body=self.row["body_sha256"], when=when, then=then)


def direct_label(label, *, listed=False, responsibility=False):
    # In a verified issuer/organizer contrast, 批准 is a quoted procedural step.
    # Never relax the command filter on model proposals or arbitrary requests.
    action = responsibility and (label=="批准" or
        re.fullmatch(r"(?:组织|具体|统一)办理[\u3400-\u9fff]{2,20}批准的(?:具体事宜|相关事宜|有关事项)",label))
    checked = label.replace("批准","") if action else label
    revoked = listed and re.fullmatch(r"[\u3400-\u9fff]{1,14}(?:证|证书|执照|许可)被吊销", label)
    return (
        LABEL.fullmatch(label)
        and label not in GENERIC
        and not (
            clarification.UNSAFE.search(checked)
            or DANGER.search(label)
            or scope.COMMANDS.search(label)
            or OUTCOME.search(label.removesuffix("被吊销") if revoked else label)
        )
        and not re.fullmatch(r"[\d.%]+", label)
    )


def different(effects):
    """Do not ask solely because equivalent quantities use different notation."""

    def normalize(match):
        value = measurements.magnitude(match[1])
        if value is None:
            return match[0]
        unit = match[2].removeprefix("个").replace("天", "日")
        return format(Decimal(value).normalize(), "f") + unit

    def signature(effect):
        text = re.sub(
            r"(" + measurements.NUMBER + r")(个?(?:工作|日历|自然)?"
            r"(?:分钟|学时|小时|年|日|天|月|元|%|周|毫米|厘米|千米|公里|米|英尺|公斤|千克|克|吨|升|秒|人|架|次|个|[A-Za-z]{1,5}))",
            normalize,
            canonical(effect),
        )
        return re.sub(r"^(?:(?:应当|必须|应|时限|期限|需|是|为|在))+(?=\d)", "", text)

    return len({signature(e) for e in effects}) > 1


def build(question, slot, branches, *, measure=None, lead=None, reason="difference"):
    """Every displayed option and the different result behind it must have a source witness."""
    maximum = 6 if reason == "enumerated" else 4
    if slot not in SLOTS or not 2 <= len(branches) <= maximum:
        return None
    rows = [b.row for b in branches]
    version = rows[0].get("doc_version_id")
    if (
        not version
        or any(r["doc_version_id"] != version for r in rows)
        or any(r.get("selection_ranges") for r in rows)
    ):
        return None
    if len({r["unit_id"] for r in rows}) > 1 and not set.intersection(*(topics(question, r) for r in rows)):
        return None
    if reason != "start_event" and not different([b.effect for b in branches]):
        return None
    labels = [scope.compact(b.condition) for b in branches]
    if len(set(labels)) != len(labels) or not all(
        direct_label(v, listed=reason == "enumerated", responsibility=reason == "responsibility") for v in labels
    ):
        return None
    proofs = [b.bind() for b in branches]
    if not all(proofs):
        return None
    stated = clarification.NAMES.sub("", scope.compact(question))
    mode = measure or measurements.infer(labels, stated)
    if mode:
        if mode not in measurements.QUESTIONS or measurements.supplied(mode, stated):
            return None
        msg = lead or measurements.QUESTIONS[mode]
        prompt = clarification.prompt(slot, msg)
        prompt.update(measure=mode, support={"": list(dict.fromkeys(p["unit"] for p in proofs))})
    else:
        if (len(labels) > 3 and reason != "enumerated") or scope.stated(labels, stated, reason):
            return None
        if any(re.search(r"\d.*(?:罚|%|元|款|天|工作日|小时|个月)", v) for v in labels):
            return None
        msg = lead or ASK[slot] + "？"
        quotes = ["“" + x.replace(",", "，") + "”" for x in labels]
        options = "、".join(quotes[:-1]) + "，还是" + quotes[-1] + "？"
        if reason == "holder":
            options = "例如" + "、".join(quotes) + "。如果都不符合，可以回复“都不是”。"
        prompt = clarification.prompt(slot, msg + options, labels)
        prompt["support"] = {label: [p["unit"]] for label, p in zip(labels, proofs, strict=True)}
    return prompt | dict(version=version, proofs=proofs, basis=reason)


def mixes_general_and_specific(labels, rows):
    """Do not upgrade a general rule and one of its exceptions into exclusive choices."""
    if not any(re.search(r"原则上|一般(?:由|应|按)|通常(?:由|应|按)", r["span"][2]) for r in rows):
        return False
    for i, label in enumerate(labels):
        parent = re.sub(r"^(?:从事|办理|参加|申请|实施|开展)", "", label)
        for word in re.split("和|或|、|及", parent):
            if len(word) < 2:
                continue
            if any(
                other != label and len(other) > len(word) and other.endswith(word)
                for other in labels[:i] + labels[i + 1 :]
            ):
                return True
    return False


def from_proposal(proposal, question, sources):
    """Require one local witness per condition and per consequence. Ignore all generated prose."""
    if (
        not scope.individual(question)
        or proposal.get("status") != "clarify"
        or proposal.get("citations")
        or proposal.get("reason") == "conflicting_sources"
    ):
        return None
    slot = proposal.get("slot")
    data = proposal.get("branches")
    if (
        not isinstance(slot, str)
        or slot not in SLOTS
        or not isinstance(data, list)
        or not 2 <= len(data) <= 3
    ):
        return None
    catalog = answer.segments(sources)
    choices = []
    for part in data:
        if (
            not isinstance(part, list)
            or len(part) != 3
            or not all(isinstance(s, str) and 1 <= len(s) <= 42 for s in part)
        ):
            return None
        ref, label, effect = part
        if ref not in catalog or len(label) < 2 or not canonical(effect):
            return None
        parent, start, end = catalog[ref]
        row = sources[parent]
        # A quoted condition binding one outcome cannot be joined to an adjacent
        # unrelated rule. A sentence ID is the maximum window in this interface.
        if not row.get("doc_version_id") or row.get("selection_ranges"):
            return None
        passage = row["span"][2][start:end]
        if scope.COMMANDS.search(scope.compact(passage)) or not relevant(question, row):
            return None
        # Sentence IDs can contain multiple alternatives separated by semicolons.
        # Locate both substrings together, including repeated words in later clauses.
        matches = []
        for block in re.finditer(r"[^;；。\n]+", passage):
            branch = Branch(row, label, effect, start + block.start(), start + block.end())
            if branch.bind():
                matches.append(branch)
        if len(matches) != 1:
            return None
        choices.append(matches[0])
    if not any(b.row is next(iter(sources.values())) for b in choices):
        return None
    # An effect belonging to a neighbouring condition cannot be borrowed.
    for i, branch in enumerate(choices):
        proof = branch.bind()
        lo, hi = sorted((proof["when"], proof["then"]))
        for j, other in enumerate(choices):
            if i != j and other.row is branch.row:
                sibling = other.bind()
                if any(lo[1] <= offset[0] < hi[0] for offset in (sibling["when"], sibling["then"])):
                    return None
    q = case_text(question)
    labels = [scope.compact(b.condition) for b in choices]
    if (
        not q
        or mixes_general_and_specific(labels, [branch.row for branch in choices])
        or len({x for x in labels if x in q}) == 1
        or any(scope.INTERROGATIVE.search(label) for label in labels)
        # An aggravating circumstance may coexist with the act itself.
        or any(
            re.search("情节(?:特别)?(?:严重|较重)|后果严重|逾期(?:仍)?[未不]|拒不改正", label)
            for label in labels
        )
    ):
        return None
    measure = proposal.get("measure")
    if measure is not None and (
        not isinstance(measure, str)
        or measure not in measurements.QUESTIONS
        or measurements.infer(labels, q) != measure
    ):
        return None
    return build(question, slot, choices, measure=measure, reason="verified_branches")


def covers(selection, sources, citations):
    """Re-read the selected evidence. A routing hint never authorizes a citation."""
    proofs = selection["proofs"]
    rows = {row["unit_id"]: row for row in sources.values()}

    def covered(proof):
        uid = proof["unit"]
        row = rows.get(uid)
        if (
            not row
            or row.get("doc_version_id") != selection["version"]
            or answer.digest(row["span"][2]) != proof["body"]
        ):
            return False
        return all(
            any(
                c["unit_id"] == uid and c["text"] == row["span"][2] and c["start"] <= lo < hi <= c["end"]
                for c in citations
            )
            for lo, hi in (proof["when"], proof["then"])
        )

    if measure := selection.get("measure"):
        if any(p["unit"] not in rows for p in proofs):
            return False
        conditions = [rows[p["unit"]]["span"][2][slice(*p["when"])] for p in proofs]
        required = measurements.required(measure, selection["value"], conditions)
        return all(covered(proofs[i]) for i in required)
    if selection["value"] not in selection["options"]:
        return False
    return covered(proofs[selection["options"].index(selection["value"])])

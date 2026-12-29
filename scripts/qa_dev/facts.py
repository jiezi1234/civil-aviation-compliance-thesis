"""Ground an explicit statement in the current message. Unknown is distinct from false."""
from dataclasses import dataclass, field
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from .answer import FACT_NAMES


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0, strict=True)
    message: str = Field(min_length=1, max_length=500)
    action: Literal["auto", "new", "followup", "source"] = "auto"
    facts: dict[str, StrictBool | None] = Field(default_factory=dict)
    ref: str | None = Field(default=None, pattern=r"^E[1-5]$")

    @field_validator("facts")
    @classmethod
    def allowed(cls, value):
        if set(value) - (FACT_NAMES.keys() - {"scope_mismatch"}):
            raise ValueError("Unknown dialogue condition")
        return value


# Each match consumes its negation. Never infer the opposite from lack of evidence.
_PATTERNS = {
    "confirmed": (
        r"疑似|(?:尚未|还没(?:有)?|未|无法|不能|待|尚待|没有)确认(?!是否(?:符合|属于紧急))|(?:不确定|不知道|不清楚)(?:是否)?(?:已(?:经)?)?确认",
        r"(?:已(?:经)?)?(?:排除(?:了)?|确认(?:并)?(?:不是|不属于|没有|无))(?:外来物(?:造成的|引起的)?)?损伤",
        r"(?:已(?:经)?|现已|刚刚|确实)确认|确认(?:是|为|属于)(?:外来物)?损伤|损伤已核实",
    ),
    "reportable": (
        r"(?:不确定|不清楚|尚不明确|尚未确定|无法确认)(?:是否)?(?:达到|符合)?报告标准|报告标准(?:不详|未知|待核实)",
        r"(?:不|没有|没|未|尚未)(?:达到|达|符合|满足)(?:了)?(?:事件)?报告标准",
        r"(?:达到|达|符合|满足)(?:了)?(?:事件)?报告标准",
    ),
    "emergency": (
        r"(?:不确定|不清楚|无法确认|尚未确定)(?:是否)?(?:为|属于|是)?紧急(?:事件)?|(?:类别|分类|是否紧急)(?:未定|待定|不详|未知)",
        r"(?:不属于|不是|不算|并非|不|非)紧急(?:事件)?",
        r"紧急事件|(?:认定为|判定为|属于|确定为|是|改为)紧急(?:事件)?|^紧急$",
    ),
    "domestic": (
        r"(?:发生地|地点|位置)(?:不确定|未定|未知|不清楚|不详)",
        r"(?:不在|不是|并非)(?:我国|中国)?境内|境外|国外",
        r"(?:不在|不是|并非)(?:我国|中国)?境外|境内|国内",
    ),
    "is_atc": (
        r"(?:不确定|不清楚|无法确认)(?:是否)?(?:涉及|有)?空管|空管(?:情况)?(?:未知|不详)",
        r"(?:不涉及|未涉及|无|没有|不含|非|不是|并非|不属于)(?:任何)?空管|空管(?:单位)?(?:不涉及|未参与|未涉事|不是事发相关单位)",
        r"(?:涉及|包括|属于|是|有)空管|空管(?:单位)?(?:参与|涉事|为事发相关单位|是事发相关单位)",
    ),
}
PATTERNS = {
    k: re.compile(f"(?P<unknown>{u})|(?P<no>{n})|(?P<yes>{y})")
    for k, (u, n, y) in _PATTERNS.items()
}
BOOLEAN = {"是":True, "是的":True, "对":True, "对的":True, "否":False, "不是":False,
           "不是的":False, "不确定":None, "不知道":None, "不清楚":None}
QUESTION = re.compile(r"是否|能否|有没有|是不是|可否|算不算|属不属于|符合不符合|怎么|如何|什么|为何|哪些|怎样|请问|想知道|请解释")
HYPOTHETICAL = re.compile(r"如果|假如|假设|要是|假定")
# In “国内承运人在境外发生…”, only the second location describes the event.
MODIFIES_ACTOR = re.compile(
    r"^(?:的)?(?:公共航空运输企业|(?:航空|货物|旅客|航空运输)?承运人|航空公司|航司|运营人|经营人|"
    r"申请人|企业|航空运输企业|航空器运营人|航空器所有人|航线|航班|航空运输市场|法人|代理人)")


@dataclass
class Changes:
    values: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)
    conflicts: set = field(default_factory=set)
    ambiguous: bool = False

    def add(self, key, value, origin):
        if key in self.values and self.values[key] != value:
            self.conflicts.add(key)
        self.values[key] = value
        self.evidence[key] = origin


def extract(turn, pending=()):
    text = re.sub(r"[^\S\n]+", "", turn.message)
    delta = Changes()
    for part in re.split(r"[。；;，,、！!？?\n]", text):
        if not part:
            continue
        for key, pattern in PATTERNS.items():
            for match in pattern.finditer(part):
                before, after = part[:match.start()], part[match.end():]
                if key=="domestic" and MODIFIES_ACTOR.match(after):
                    continue
                if match.lastgroup != "unknown":
                    if (QUESTION.search(before) or "还是" in part or "或是" in part
                            or after.startswith(("吗","了没","与否","有没有","了吗","没有"))
                            or (part.endswith("吗") and not HYPOTHETICAL.search(before))
                            or re.search(r"(?:并未|不曾|并不|不能确定|未必|无法确定|可能(?:是)?)$", before)):
                        continue
                delta.add(key, {"unknown":None, "no":False, "yes":True}[match.lastgroup],
                          match.group())
    word = text.strip("。！!")
    if word in BOOLEAN and not turn.facts:
        if len(pending) == 1:
            delta.add(pending[0], BOOLEAN[word], word)
        else:
            delta.ambiguous = True
    for key, value in turn.facts.items():
        delta.add(key, value, "表单")
    return delta


def merge(previous, delta, number):
    """Apply a whole change set or none. Keep the source of each current field."""
    facts, basis = dict(previous.get("facts", {})), dict(previous.get("basis", {}))
    if delta.conflicts or delta.ambiguous:
        return facts, basis
    for key, value in delta.values.items():
        if value is None:
            facts.pop(key, None)
        else:
            facts[key] = value
        basis[key] = dict(turn=number, phrase=delta.evidence[key])
    return facts, basis

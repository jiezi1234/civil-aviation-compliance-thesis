"""Choose how much previous context to use before performing any retrieval."""
from dataclasses import dataclass
import re

from .facts import BOOLEAN, HYPOTHETICAL, Changes, extract
from .references import LABEL, ORDINAL, REFERENCE, looks_like_source

NEW = re.compile(r"^(?:另(?:外)?(?:问|一个问题)|换个(?:话题|问题)|换一?件事|新问题|重新提问|新案例|(?:这是)?另(?:外)?一(?:起|架|件)|第二起)[，,:：。\s]*")
REPORT = re.compile(r"外来物.{0,16}损伤|损伤.{0,16}外来物")
REPORT_FOCUS = re.compile(r"报告|填报|报送|提交|时限|小时|紧急|确认表")
FOLLOW = re.compile(r"^(?:那|那么|这(?:条|个|种|项|里|些|时)|该(?:条|项|规定|单位|事件)|前述|它|他|她|上述|刚才|上面|还有|其中|具体|继续|再说)")
SHORT = re.compile(r"(?:由谁|谁|多久|多长时间|多长|几次|多少次|何时|什么时候|有哪些条件|有没有例外|有例外|什么条件|有别的办法|还有什么|可以合并|能否合并|然后).{0,13}$")
CHANGE = re.compile(r"^(?:更正|纠正|补充|修改|撤回|地点|发生地|改成|改为|如果|假如|假设|要是|实际|刚刚|现已)")
# Concrete subjects in a new question take precedence over a generic connective like “那”.
TOPICS = ("托运行李", "行李延误", "残损航空器", "搬移演练", "事件调查", "航空器租赁",
          "退还航空器", "运输旅客", "面包", "外来物")
VAGUE = {"那个","那个呢","那呢","它呢","他呢","然后呢","还有呢","继续","怎么办","那怎么办"}


@dataclass
class Plan:
    kind: str
    message: str
    delta: Changes
    hypothetical: bool = False


def decide(context, turn):
    message = turn.message
    force_new = turn.action == "new" or bool(NEW.match(message))
    if force_new:
        message = NEW.sub("", message).strip() or message
    active = {} if force_new else context
    text = re.sub(r"[\s！？?!。]", "", message)
    root = active.get("root", "")
    delta = extract(turn, active.get("pending", []))
    report = bool(REPORT.search(message) and REPORT_FOCUS.search(message))
    explicit = bool(re.search(r"《[^》]+》", message))
    has_label = re.search(LABEL, message)
    same_label = has_label and any(h["label"] == has_label.group() for h in active.get("refs", []))
    changed = any(s in message and s not in root for s in TOPICS)
    has_ref = turn.ref or REFERENCE.search(text) or (
        active.get("refs") and not explicit and not has_label and ORDINAL.search(text)
        and re.search(r"依据|引用|条款|来源|证据|文件",text))
    if not force_new and (turn.action == "source" or looks_like_source(message)
                          or (same_label and not explicit and looks_like_source(re.sub(LABEL, "", message)))):
        return Plan("source", message, Changes())
    if not force_new and has_ref:
        return Plan("followup", message, Changes())
    if report:
        same_case = active.get("topic") == "report" and not explicit and (
            turn.action == "followup" or CHANGE.match(text) or FOLLOW.match(text)
            or re.search(r"已(?:经)?确认|现已|刚确认|进一步|经核实", text))
        if not same_case:
            return Plan("report_new", message, extract(turn))
    if force_new or explicit or (has_label and not same_label) or changed:
        return Plan("new", message, extract(turn))
    wants_more = (turn.action == "followup" or same_label or FOLLOW.match(text)
                  or SHORT.fullmatch(text) or text in VAGUE)
    is_update = bool(delta.values or delta.ambiguous or text in BOOLEAN)
    if active.get("topic") == "report":
        if not is_update and re.search(r"怎么认定|如何认定|怎样认定|如何判断|是否属于|是否符合|怎么判断",text):
            return Plan("clarify_criteria", message, delta)
        if is_update or (wants_more and REPORT_FOCUS.search(text)):
            return Plan("report_continue", message, delta, bool(HYPOTHETICAL.search(text)))
    if active.get("topic") == "query" and active.get("pending") and is_update:
        return Plan("resume", message, delta, bool(HYPOTHETICAL.search(text)))
    if not active and (changed or re.search(r"确认表|报告表|航空器|承运人|机场|民航", text)):
        return Plan("new", message, extract(turn))
    if text in VAGUE or text in BOOLEAN or (not active and wants_more):
        return Plan("unclear", message, Changes())
    if wants_more:
        return Plan("followup", message, Changes())
    return Plan("new", message, extract(turn))

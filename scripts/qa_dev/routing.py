"""Choose how much previous context to use before performing any retrieval."""
from dataclasses import dataclass
import re

from .facts import BOOLEAN, HYPOTHETICAL, Changes, extract
from .references import LABEL, ORDINAL, REFERENCE, looks_like_source
from . import clarification, cross_route, docnames, scope
from .cross_search import PathRequest

NEW = re.compile(r"^(?:另(?:外)?(?:问|一个问题)|换个(?:话题|问题)|换一?件事|新话题|新问题|重新提问|新案例|(?:这是)?另(?:外)?一(?:起|架|件)|第二起)[，,:：。\s]*")
REPORT = re.compile(r"外来物.{0,16}损伤|损伤.{0,16}外来物")
REPORT_FOCUS = re.compile(r"报告|填报|报送|提交|时限|小时|紧急|确认表")
FOLLOW = re.compile(r"^(?:那|那么|这(?:条|个|种|项|里|些|时)|该(?:条|项|规定|单位|事件)|前述|它|他|她|上述|刚才|上面|还有|其中|具体|继续|再说)")
SHORT = re.compile(r"(?:由谁|谁|多久|多长时间|多长|几次|多少次|何时|什么时候|有哪些条件|有没有例外|有例外|什么条件|有别的办法|还有什么|可以合并|能否合并|然后).{0,13}$")
SPECIFIED = re.compile(r"^(?:由谁|谁|何时|什么时候)(?:来|应当|可以|必须|负责|需要|能)*"
                       r"(?:办理|登记|组织|保管|维护|受理|审核|检查|颁发|发放|申请|提交|上传|填报|注销|签发)"
                       r"(?!这个|这些|上述|该项|此事|它).{2,}")
CHANGE = re.compile(r"^(?:更正|纠正|补充|修改|撤回|地点|发生地|改成|改为|如果|假如|假设|要是|实际|刚刚|现已)")
# Concrete subjects in a new question take precedence over a generic connective like “那”.
TOPICS = ("托运行李", "行李延误", "残损航空器", "搬移演练", "事件调查", "航空器租赁",
          "退还航空器", "运输旅客", "面包", "外来物", "发动机", "航班延误", "航班取消",
          "体检合格证", "无人机", "无人驾驶航空器", "跑道侵入")
VAGUE = {"那个","那个呢","那呢","它呢","他呢","然后呢","还有呢","继续","怎么办","那怎么办"}


@dataclass
class Plan:
    kind: str
    message: str
    delta: Changes
    hypothetical: bool = False
    path: PathRequest | None = None
    change: tuple | None = None
    refinement: tuple | None = None
    resumed: dict | None = None


def decide(context, turn, *, base=None):
    message = turn.message
    force_new = turn.action == "new" or bool(NEW.match(message))
    if force_new:
        message = NEW.sub("", message).strip() or message
    active = {} if force_new else context
    text = re.sub(r"[\s！？?!。]", "", message)
    root = active.get("root", "")
    if active.get("retry_query") and text=="重试本题" and turn.action!="source" and not turn.ref:
        return Plan("retry_query",message,Changes())
    delta = extract(turn, active.get("pending", []))
    report = bool(REPORT.search(message) and REPORT_FOCUS.search(message))
    explicit = bool(re.search(r"《[^》]+》", message))
    has_label = re.search(LABEL, message)
    same_label = has_label and any(h["label"] == has_label.group() for h in active.get("refs", []))
    changed = any(s in message and s not in root for s in TOPICS)
    # Option numbers are local to a pending question. An explicit E reference and
    # a new event always take priority over a short reply such as “第二个”.
    pending = active.get("clarification")
    if active and turn.action!="source" and not turn.ref and not REFERENCE.search(text) and not report:
        if m := docnames.CORRECT.fullmatch(text):
            # A version correction may only re-open the options verified for this root.
            for item in active.get("refinements",[]):
                if item.get("publication_choice"):
                    choice = item["publication_choice"]
                    update = clarification.resolve(choice,m[1])
                    if update and update[0] in {"refine","version_not_found","unverified_version"}:
                        return Plan("refine",message,Changes(),refinement=update,resumed=choice)
        refinement = None if changed else clarification.switch_goal(active,message)
        if not refinement and pending and (clarification.NUMBER.fullmatch(text) or not looks_like_source(message)):
            answer = scope.reply_text(root,message) if pending["slot"] in scope.BUSINESS else message
            if (not changed or pending["slot"] in clarification.DOC_SLOTS or text in pending["options"]
                    or pending.get("predicate") and pending["predicate"] in answer
                    and not scope.INTERROGATIVE.search(answer)):
                refinement = clarification.resolve(pending, answer, explicit=turn.action=="followup")
        resumed = None
        predicate = active.get("resolved_scope",{}).get("predicate")
        if (not refinement and not explicit and not has_label and not looks_like_source(message)
                and (not changed or predicate and predicate in message)):
            carry = scope.continuation(active,message)
            if carry:
                refinement,resumed = carry
        if refinement:
            changes = Changes()
            choice = resumed or pending
            if choice and choice["slot"]=="location" and refinement[0]=="refine":
                changes = extract(turn.model_copy(update={"message":refinement[1]}))
            return Plan("refine",message,changes,bool(HYPOTHETICAL.search(text)),
                        refinement=refinement,resumed=resumed)
    has_ref = turn.ref or REFERENCE.search(text) or (
        active.get("refs") and not explicit and not has_label and ORDINAL.search(text)
        and re.search(r"依据|引用|条款|来源|证据|文件",text))
    if turn.action!="source" and cross_route.FROM_REF.fullmatch(text):
        if not active.get("refs"):
            raise cross_route.InvalidRequest("当前没有可追溯的引用，请指定文件全名与条号。")
        return Plan("cross_ref",message,delta)
    if turn.action!="source" and not has_ref:
        change = cross_route.command(message)
        if change:
            if active.get("topic")!="cross" and not (active.get("topic")=="report" and active.get("path_keys")):
                raise cross_route.InvalidRequest("请先指定《文件全名》第几条，开始跨条追溯。")
            return Plan("cross_continue",message,delta,change=change)
        request = cross_route.parse(message,base=base)
        if request:
            return Plan("cross_new",message,extract(turn),path=request)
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
    if force_new or explicit or (has_label and not same_label) or changed or (
            (not active or pending) and SPECIFIED.search(text)):
        return Plan("new", message, extract(turn))
    wants_more = (turn.action == "followup" or same_label or FOLLOW.match(text)
                  or (active.get("refs") and re.match(r"^(?:按|根据|就|依照)(?:这条|该条|上条|上一条|刚才这条)", text))
                  or SHORT.fullmatch(text) or text in VAGUE)
    is_update = bool(delta.values or delta.ambiguous or text in BOOLEAN)
    if active.get("topic")=="cross" and is_update and active.get("business"):
        return Plan("cross_continue",message,delta,bool(HYPOTHETICAL.search(text)))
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

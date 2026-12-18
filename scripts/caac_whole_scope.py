"""Subject resolution is directional. Non-human subjects, owners and nearby nouns stay distinct."""
import re
import caac_whole_decode as dec
from caac_whole_align import unique
from caac_whole_tasks import ctx, sg

TECH = re.compile(r"(?:系统|设施|服务|工作|报告|名单|材料|文件|标准|申请书|合同|投诉事项|产品|设备|数据|布局|条件)$")
TECH_MID = re.compile(r"^这些|[布局].{1,18}位置和数量")
BY = re.compile(r"由([^，。；,;：（）()、\n]{2,28}?)(?=责令|给予|没收|吊销|撤销|处以|向|实施|负责|自行|作出|办理|执行|组织)")
PUNITIVE = re.compile(r"责令|给予警告|警告|没收|吊销|撤销|处罚|罚款|不予受理|不予许可|处以|^处$")
BAD_GLYPH = re.compile(r"\ufffd|[A-Za-z]{10,}|\u7062")
SHARED = re.compile(r"^(?:[（(][^）)]{1,4}[）)])?(?:并且|并|同时|不准|不得|必须|严禁|应当|可以|禁止|不应当)")


def formal_owner(t, focus):
    """Return direct 由-agent or a chained consequence using an unbroken shared cue."""
    region = dec.around(t, focus, dec.BLOCK)
    candidates = [m for m in BY.finditer(t, region[0], region[1])
                  if m.end() <= focus[0] and not re.search(r"[。.!?！？\n]", t[m.end():focus[0]])]
    if not candidates:
        return None
    m = candidates[-1]
    gap = t[m.end():focus[0]]
    if gap:
        if "由" in gap or not (PUNITIVE.search(focus[2]) and re.match(r"责令|没收|吊销|撤销|处以|给予", gap)):
            return None
        if re.search(r"(?:应当|必须|不得|主管部门|其他单位|另一|另行|分别由|(?<!管)机关)", gap):
            return None
        # Do not span a change of speaker or a fresh explicit actor.
        suffix = re.split("[，,；;]", gap)[-1]
        if suffix and not re.fullmatch(r"(?:并|另|并可|同时|可以|给予|并给予|可|应当|依法|并依法|按照规定)", suffix):
            return None
    return dict(span=ctx.span(t, m, 1), trigger=ctx.span(t, m),
                type="by_chain" if gap else "by_agent")


def header(t, c, focus, actor):
    """A numbered member inherits only a governing header, not a peer member."""
    for g in c["groups"]:
        if any(i != "multiple_sentences" for i in g["issues"]) or not any(
                dec.contains(v, focus) for v in g["members"]):
            continue
        stop = g["members"][0][0]
        if actor[1] > stop:
            continue
        gap = t[actor[1]:stop]
        cue = re.search(r"(?:应当|必须|可以|不得)", gap)
        if not cue or re.search("[。；;]", gap) or not re.search(
                r"(下列|如下|以下)[^：:\n]{0,24}[：:]\s*[（(][aA一1１][）)]\s*$", gap):
            continue
        start = actor[0]
        end = actor[1] + cue.end()
        return sg.span(t, start, end, t[start:end])
    return None


def references(t, pairs):
    result = []
    for lo, hi in pairs:
        mark = None
        between = t[hi[1]:lo[0]]
        if re.fullmatch(r"[（(]以下简称[“「]?", between):
            mark = "introduced_alias"
        elif lo[2].startswith(("该", "这些", "此")) and hi[2].endswith(
                re.sub(r"^(?:这些|此|该)", "", lo[2])) and re.fullmatch(r"[。，,；;\s]*", between):
            mark = "preceding_nominal"
        elif lo[2] == "其" and re.match(r"应当|必须|可以|不得", between) and (
                len(list(dec.END.finditer(between))) == 1 and between.rstrip().endswith("。")):
            mark = "possessive_candidate"
        result.append(dict(mention=lo, antecedent=hi, link=mark or "abbreviation_or_scope_uncertain",
                           state="candidate" if mark else "inspect"))
    return result


def classify(t, c, h, subjects, via, old, blind):
    """Keep where a proposed subject came from, even when it must be removed from the actor slot."""
    problems, changes = set(), set()
    owners, topics, evidence = [], [], []
    direct = formal_owner(t, h)
    if direct:
        if subjects and subjects != [direct["span"]]:
            problems.add("agent_mismatch")
            changes.add("agent_replaced")
        if not subjects:
            changes.add("by_agent_found")
        owners = [direct["span"]]
        evidence.append(direct)
    else:
        local = dec.around(t, h)
        for s in subjects:
            if s[1] > h[0]:
                problems.add("subject_after_action")
                continue
            if BAD_GLYPH.search(s[2]):
                problems.add("title_or_ocr_in_subject")
                continue
            if via == "技术" or TECH.search(s[2]) or TECH_MID.search(s[2]) or s[2] in ("投诉", "实习飞行"):
                topics.append(s)
                evidence.append(dict(type="described_object", span=s))
                continue
            if s[2].startswith(("该", "其")):
                problems.add("qualified_reference")
            if any(dec.contains(v, s) for v in old.get("recipients", [])) and not any(
                    dec.overlaps(v, s) for v in old.get("actors", [])):
                problems.add("potential_role_reversal")
                continue
            if pre := header(t, c, h, s):
                kind, trigger = "list_header", pre
                if re.search(r"(?:对|向)[^，。；]{1,22}(培训|告知|要求|通知)[，,]$", t[:h[0]]):
                    problems.add("embedded_actor_switch")
                    evidence.append(dict(type="header_ambiguous", span=s, trigger=pre))
                    continue
            elif dec.contains(local, s):
                kind, trigger = "same_sentence", s
                if re.search(r"[，,]$", t[s[1]:h[0]]) and not re.search(
                        r"应当|必须|不得|可以|负责|由", t[s[1]:h[0]]):
                    problems.add("subject_inside_condition")
            else:
                latest = dec.around(t, s)
                # Do not borrow across another clause or an unrelated preceding subject.
                current = local[2].lstrip()
                bridge = t[latest[1]:local[0]]
                if not re.fullmatch(r"[。；;.\s]*", bridge):
                    problems.add("distant_subject")
                    continue
                if not SHARED.match(current):
                    problems.add("cross_sentence_unconfirmed")
                    evidence.append(dict(type="topic_only", span=s))
                    continue
                if not any(dec.overlaps(s, x) for x in blind + old.get("actors", [])):
                    problems.add("unconfirmed_carry")
                    continue
                kind, trigger = "parallel_sentence", latest
            owners.append(s)
            evidence.append(dict(type=kind, span=s, trigger=trigger))
    if not owners and not topics:
        problems.add("actor_unresolved")
    if topics and not owners:
        changes.add("topic_separated")
    if not old.get("actors") and owners and old:
        changes.add("previously_empty_actor")
    return dict(owners=unique(owners), topics=unique(topics), proposed=subjects, basis=evidence,
                problems=sorted(problems), changes=sorted(changes))

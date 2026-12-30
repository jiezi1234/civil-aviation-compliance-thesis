"""Stable subclauses for comparison. Only positions inside the freshly verified read are usable."""

from dataclasses import dataclass
import re

from caac_source_graph import ensure

from . import answer, condition_lists, references, scope
from .comparison_plan import EARLY, LATE

# Do not split an alternative, a limit or an ordinary comma in a list of actions.
# Quotations keep punctuation and offsets in the original, including full-width text.
BOUNDARY = re.compile(
    r"[。；;\n]+|(?<![0-9０-９])[.．](?=[(（\n])|"
    r"(?<=负责)[,，](?=[^,，；;。\n]{2,44}负责)|"
    r"[,，](?=\s*(?:逾期|拒不|未按期|经责令|但(?:当|是|有|在|对|符合)|"
    r"情节(?:较重|严重)的|并对(?:其|该)|对(?:该|其)?[^，,；;。]{1,14}处以?|"
    r"[^，,；;。\n]{2,18}(?:应当|由[^，,；;。]{2,15}承担)|"
    r"[^，,；;。\n]{2,18}每个字的字高))"
)
CORRECTION = re.compile(
    r"^(?:逾期(?:仍)?[未不]|未按期)(改正|整改|设置|报送|提交|办理|补正|履行|补缴|拆除|恢复)"
)
SERIOUS = re.compile(r"^情节(?:较重|严重)的")
EARLY_WORD = re.compile(
    r"初犯|首次违法|初次违法|免罚|不罚|已经改|已改|主动|(?<!未)按(?:期|时)|未到期|拒不|拒缴|再犯|从轻"
)
OUTCOME = re.compile(r"罚款|警告|停业|吊销|暂扣|撤销|处罚|没收|罚金|停产|取消")
PRESERVE = re.compile(r"^必要时|^但是|^同时还|^另有规定|^前款所称|^有下列情形除外")
# One sentence may cover sequential responsibilities and separate clocks.
# Split when the next actor takes over, never after a comma in a list of
# recipients. A cross-actor deadline must not become evidence for both.
DURATION = re.compile(
    r"(?:[一二三四五六七八九十百千零两半\d]+个?(?:日历|自然|工作)?(?:日|天|小时|年|月|周|分钟)|"
    r"立即|即时|当场|当日)"
)
NEXT_ACTOR = re.compile(
    r"^(?:由[^,，；;。]{2,23}(?:注销|登记|吊销|办理|签发|作出|决定|负责|核准|颁发|组织|审查|受理|审批)"
    r"|[^,，；;。]{1,16}(?:机关|部门|单位|局|企业|申请人|机构)(?:应当|应|须)?(?:在|自|于|收到))"
)

MAX_CHUNKS = 260
MAX_CHARS = 14000


@dataclass(frozen=True)
class Part:
    number: int
    ref: str
    start: int
    end: int
    raw: str

    @property
    def text(self):
        return scope.compact(self.raw).rstrip(";:")

    def address(self):
        return dict(ref=self.ref, start=self.start, end=self.end)


def _offsets(row):
    body = row["span"][2]
    groups = condition_lists.groups(row)
    # A heading and a closed list of grounds form one indivisible proof.
    boundaries = {0, len(body)}
    for match in BOUNDARY.finditer(body):
        end = match.end()
        # Keep an explicit condition with its following result even when "对…" follows.
        if match[0] in {",", "，"} and re.search(
            r"(?:逾期|未按期|情节|拒不|经责令)[^,，;；。]{1,28}的$", body[max(0, end - 34) : end - 1]
        ):
            continue
        if not any(g.start < end < g.end for g in groups):
            boundaries.add(end)
    for comma in re.finditer(r"[,，]", body):
        end = comma.end()
        if not NEXT_ACTOR.match(scope.compact(body[end : end + 48])):
            continue
        prior = re.split(r"[。；;\n]", body[max(0, end - 90) : end])[-1]
        if DURATION.search(scope.compact(prior)) and not any(g.start < end < g.end for g in groups):
            boundaries.add(end)
    # Keep each duration next to its own qualifier. The opening sentence
    # still supplies the common requirement to both excerpts.
    time = r"(?:至少|不少于|不超过)?\s*\d+\s*(?:分钟|小时|天|日|年|个月)"
    for m in re.finditer(
        time + r"(?:[（(][^()（）]{2,12}[)）]|[^。；;\n]{0,29}?[，,])(?=或者" + time + ")", body
    ):
        if not any(g.start < m.end() < g.end for g in groups):
            boundaries.add(m.end())
    for group in groups:
        boundaries.update((group.start, group.end))
    points = sorted(boundaries)
    for a, b in zip(points, points[1:]):
        raw = body[a:b]
        if not raw.strip():
            continue
        a += len(raw) - len(raw.lstrip())
        b -= len(raw) - len(raw.rstrip())
        if any(x <= a < b <= y for x, y in row.get("selection_ranges", [(0, len(body))])):
            yield a, b


def catalog(sources):
    answer.segments(sources)
    items = {}
    used = 0
    for ref, row in sources.items():
        ensure(references.REFERENCE.fullmatch(ref) and row["doc_version_id"], "Unknown source")
        for a, b in _offsets(row):
            raw = row["span"][2][a:b]
            used += len(raw)
            if used > MAX_CHARS or len(items) >= MAX_CHUNKS:
                return {}
            i = len(items) + 1
            items[i] = Part(i, ref, a, b, raw)
    return items


def prompt_data(items, sources):
    return [
        dict(
            title=row["title"],
            label=row["label"],
            source=ref,
            parts=[[k, x.raw] for k, x in items.items() if x.ref == ref],
        )
        for ref, row in sources.items()
    ]


def adjacent(left, right):
    return left.ref == right.ref and left.number + 1 == right.number


def stages(items):
    """An actual order and a conditional consequence for the very same act."""
    for a, b in zip(items.values(), list(items.values())[1:]):
        condition = CORRECTION.match(b.text)
        if not condition or not adjacent(a, b) or not OUTCOME.search(b.text):
            continue
        act = condition[1]
        verb = "(?:改正|整改)" if act in {"改正", "整改"} else act
        if re.search(r"责令[^;。:]{0,27}?(?:限期)?" + verb, a.text):
            yield a, b


BASE_STEP = re.compile(r"责令|限期(?:改正|整改|设置|办理)|初始|最初|基础处理|一般处理|基本处理")
AMOUNT = re.compile(r"罚款(?:幅度|标准|上限|下限|金额)?(?:又|分别|各)?(?:是|为|有|多|几)|罚多少|罚几")


def pair_stages(plan, question, proofs, common, items):
    """An informal initial-stage question can be shown the preceding order, never assumed as fact.

    Require a *verified assignment* of the later branch first. No first-offence
    exception, compliance, deadline length or exemption can be inferred.
    """
    if len(plan.targets) < 2 or len(plan.targets) != len(proofs):
        return False
    labels = plan.targets
    early = [
        i
        for i, s in enumerate(labels)
        if (EARLY.search(s) or BASE_STEP.search(s)) and not EARLY_WORD.search(s) and not LATE.search(s)
    ]
    later = [i for i, s in enumerate(labels) if LATE.search(s) and not EARLY_WORD.search(s)]
    if len(early) != 1 or len(later) != 1 or early == later:
        return False
    i, j = early[0], later[0]
    pairs = [(a, b) for a, b in stages(items) if b in proofs[j]]
    if len(pairs) != 1:
        return False
    a, b = pairs[0]
    if (proofs[i] and a not in proofs[i]) or (not proofs[i] and not EARLY.search(labels[i])):
        return False
    if AMOUNT.search(question) and "罚款" not in a.text:
        # An order alone does not prove the amount or absence of an initial fine.
        proofs[i] = []
        return False
    extras = set(proofs[i] + proofs[j]) - {a, b}
    # In "有下列情形之一的，…；逾期…：（一）…", the listed cause
    # applies to both sanctions. The second sanction is never the heading.
    for x in sorted(extras, key=lambda p: p.number):
        if x.ref == a.ref and (
            x.number < a.number or ("下列" in a.text and b.raw.endswith(("：", ":")) and _level(x))
        ):
            common.append(x)
            for k in (i, j):
                if x in proofs[k]:
                    proofs[k].remove(x)
    proofs[i] = [x for x in proofs[i] if x != b] or [a]
    proofs[j] = [x for x in proofs[j] if x != a]
    return True


ITEM = re.compile(r"^\((\d+|[一二三四五六七八九十]+|[a-z])\)")
SCOPE = re.compile(
    r"下列|如下|以下(?:各|情形|情况|条件|要求|规定|程序|类别|标准|项目|材料|方式)|分为|应当满足"
)


def _level(part):
    if marker := ITEM.match(part.text):
        return "number" if marker[1].isdecimal() else "letter" if marker[1].isascii() else "chinese"


def heading(part, items):
    """Only a continuous sibling list can lead back to a qualifying introduction."""
    level = _level(part)
    if not level:
        return None
    for number in range(part.number - 1, max(0, part.number - 22), -1):
        prior = items[number]
        if prior.ref != part.ref:
            break
        if prior.raw.endswith(("：", ":")):
            if (
                _level(prior) != level
                and SCOPE.search(prior.text)
                and not CORRECTION.match(prior.text)
                and not SERIOUS.match(prior.text)
            ):
                return prior
            break
        if _level(prior) != level:
            break
    return None


def include_headings(groups, common, items):
    """Keep 'if…' above a numbered value, without importing the next category."""
    used = {}
    for pos, group in enumerate(groups):
        for unit in group:
            if (parent := heading(unit, items)) is not None:
                used.setdefault(parent, set()).add(pos)
    for parent, positions in used.items():
        if any(parent in g and len(g) == 1 for g in groups):
            continue
        if len(positions) > 1:
            common.append(parent)
            for group in groups:
                if parent in group:
                    group.remove(parent)
        elif parent not in common:
            g = groups[next(iter(positions))]
            if parent not in g and not any(parent in other for other in groups):
                g.append(parent)
                g.sort(key=lambda x: x.number)


RECALL = re.compile(r"^\([0-9一二三四五六七八九十a-z]+\)(?:上述|前述|以上所列)")
CUMULATIVE = re.compile(r"(?:满足|符合|具备)(?:下列|以下)(?:各项|全部)?(?:条件|要求)[:：]$")


def include_prerequisites(groups, common, items):
    """Restore the antecedent of '上述…' under a cumulative list.

    A list of alternatives and a separate article do not establish a joint
    premise. An intervening example may explain a noun without changing it.
    """
    assigned = {part for group in groups for part in group}
    for unit in sorted(assigned, key=lambda p: p.number):
        if not RECALL.match(unit.text):
            continue
        earlier = []
        for i in range(unit.number - 1, max(0, unit.number - 12), -1):
            prev = items[i]
            if not adjacent(prev, items[i + 1]):
                break
            if CUMULATIVE.search(scope.compact(prev.raw)):
                if earlier and not re.search("下列情形之一|任一|或者其中", prev.text):
                    common.extend([prev, *reversed(earlier)])
                break
            if _level(prev) == _level(unit):
                earlier.append(prev)
            elif not re.search(r"主要包括[:：]|例如[:：]|^例如", prev.raw):
                break


def citations(sources, parts):
    # A single contiguous, re-readable citation per article, with narrower
    # offsets for each comparison item. Never fill a gap in a restricted read.
    check = {}
    for x in parts:
        check.setdefault(x.ref, []).append(x)
    if not 1 <= len(check) <= 3 or len(set(parts)) > 6:
        return []
    result = []
    for ref, row in sources.items():
        if ref not in check:
            continue
        selected = check[ref]
        a, b = min(x.start for x in selected), max(x.end for x in selected)
        if not any(lo <= a < b <= hi for lo, hi in row.get("selection_ranges", [(0, len(row["span"][2]))])):
            return []
        cite = references.excerpt(row, ref, a, b, origin="selection")
        ensure(all(cite["text"][x.start : x.end] == x.raw for x in selected), "Comparison span mismatch")
        result.append(cite)
    return result

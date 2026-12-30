"""Structural comparisons within a single article, independent of document titles."""

import re

from . import clarification, measurements, scope
from .condition_evidence import Branch, build, different, direct_label

NUMBER = measurements.NUMBER
LIMIT = re.compile(
    r"(?:不得|不能|不应)?(?:大于|小于|高于|低于|超过|不少于|不超过|至少|至多)"
    + NUMBER
    + r"(毫米|厘米|千米|公里|米|英尺|公斤|千克|克|吨|升|小时|分钟|秒|人|架|次|个|%|[A-Za-z]{1,5})"
)
KIND = re.compile(r"^(?:如|若|对|属于)?((?:有|无|未|不|使用|采用|适用)[\u3400-\u9fff]{2,14}?)(?:的)?[,：:]")
ENTITY = re.compile(r"^([\u3400-\u9fff]{3,22}?)(?:必须|应当|应符合|应保持|须|,)")
SUBHEAD = re.compile(r"(?:下列|以下)(?:各项)?(?:条件|限制|标准|要求|规定):$")
MEASURES = {
    "energy": "额定能量|能量值|电量",
    "mass": "起飞重量|空机重量|总重量|重量",
    "height": "飞行高度|高度",
    "distance": "距离|间距",
    "count": "座位数|人数|次数",
}


def suffix(a, b):
    n = 0
    for x, y in zip(reversed(a), reversed(b)):
        if x != y:
            break
        n += 1
    return a[-n:] if n else ""


def admits(labels, q):
    """Require the requested subject or the two explicit polarities of one property."""
    if len(labels) != 2:
        return False
    a, b = labels
    if {a[0], b[0]} == {"有", "无"} and a[1:] == b[1:]:
        return not re.search(r"(?:没有|有|无|不带|带有)" + re.escape(a[1:]), q)
    shared = suffix(a, b)
    return (
        len(shared) >= 2
        and shared in q
        and a != shared
        and b != shared
        and not re.search("与|以及|或者|除外|不含", a + b)
    )


def parallel_limits(q, parts):
    """Same metric, same units, different limits for two explicit subjects.

    A parent may license its first enumerated child. Never skip to an arbitrary
    later line or use the next paragraph just because it has another number.
    """
    if not re.search("上限|下限|多[少大]|限值|不大于|小于|低于|标准|最大|最小", q):
        return None
    groups = {}
    for i, parent in enumerate(parts):
        who = KIND.match(parent.text) or ENTITY.match(parent.text)
        if not who:
            continue
        field = parent
        if SUBHEAD.search(parent.text):
            if i + 1 >= len(parts):
                continue
            field = parts[i + 1]
            raw = field.row["span"][2][field.start : field.end]
            if not re.match(r"^\((?:一|1|a|i)\)", scope.compact(raw)):
                continue
        for value in LIMIT.finditer(field.text):
            # Require a shared named measured property directly before the bound.
            prefix = field.text[: value.start()]
            metric = next(
                (
                    prefix[-n:]
                    for n in range(min(12, len(prefix)), 1, -1)
                    if prefix[-n:] in q and re.fullmatch(r"[\u3400-\u9fff]+", prefix[-n:])
                ),
                None,
            )
            if not metric or metric in {"要求", "范围", "符合", "不得", "可以", "至少", "数量为"}:
                continue
            pair = groups.setdefault((metric, value[1]), {})
            if who[1] in pair:
                # One subject with competing limits is not a usable comparison.
                pair[who[1]] = None
            else:
                pair[who[1]] = Branch(field.row, who[1], value[0], parent.start, field.end)
    for pair in groups.values():
        if admits(list(pair), q) and all(pair.values()):
            result = build(q, "operation", list(pair.values()), reason="parallel_limits")
            if result:
                return result


def tiered_measure(q, parts):
    """Ask for an input value only when ranges and operative effects are both present."""
    if not re.search("需要|能不能|能否|可不可以|可以|是否|用不用|要不要", q):
        return None
    for kind, names in MEASURES.items():
        what = re.search(names, q)
        if not what or measurements.supplied(kind, q):
            continue
        bound = r"(?:不超过|超过|不高于|高于|低于|不低于)" + NUMBER + measurements.UNITS[kind]
        pattern = re.compile(re.escape(what[0]) + r"(一般)?(" + bound + r"(?:但" + bound + r")?)", re.I)
        options = []
        actions = set()
        for p in parts:
            m = pattern.search(p.text)
            if not m:
                continue
            before, after = p.text[: m.start()], p.text[m.end() :]
            obligation = re.search(
                r"(?:需经|须经|应当|必须|不得|禁止|严禁|可以|许可|不允许|允许)[^,;。]{1,25}", after
            )
            if obligation:
                effect = obligation[0]
                actions.add(effect)
            elif neg := re.search(r"禁止|严禁|不得|不允许", before):
                effect = neg[0]
                actions.add(effect)
            elif m[1]:
                # A stated general limit is a reference point and cannot itself
                # establish permission. Two operative effects are still required.
                effect = what[0] + m[1]
            else:
                continue
            options.append(p.branch(m[2], effect))
        if len(actions) >= 2 and any(
            any(x in b.condition for x in ("不超过", "不高于", "不低于")) for b in options
        ):
            prompt = build(
                q,
                "event",
                options,
                measure=kind,
                reason="measured_condition",
                lead="请补充" + what[0] + "的具体数值和单位。",
            )
            if prompt:
                return prompt


def presence(q, parts):
    """A result proportional to X and a separate rule explicitly for absence of X."""
    if not re.search("罚款|赔付|赔偿|补偿|费用|计费|收费", q):
        return None
    for left, right in zip(parts, parts[1:]):
        absent = re.match(r"((?:没有|无)([\u3400-\u9fff]{2,10}))的,([^,]{2,36})", right.text)
        if not absent:
            continue
        negative, fact, alternative = absent.groups()
        if (
            not direct_label(fact)
            or re.search(r"(?:有|无|没有|不存在|未取得)" + re.escape(fact), q)
            or measurements.supplied("amount", q)
        ):
            continue
        relative = re.search(re.escape(fact) + r"(?:的)?(" + NUMBER + r"(?:倍|%)[^,;]{0,25})", left.text)
        if not relative or not different([relative[1], alternative]):
            continue
        if not re.search(NUMBER + r"(?:元|倍|%)", alternative):
            continue
        # A multiplier in the first arm explicitly names its basis. The second
        # arm explicitly names its absence. Ask whether the basis exists.
        proofs = [left.branch(fact, relative[1]).bind(), right.branch(negative, alternative).bind()]
        if not all(proofs):
            continue
        options = ["有" + fact, negative]
        return clarification.prompt("event", "这次有没有" + fact + "？", options) | dict(
            binary=fact,
            basis="presence",
            version=left.row["doc_version_id"],
            support={label: [left.row["unit_id"]] for label in options},
            proofs=proofs,
        )


def qualification(q, parts):
    """An explicit prerequisite followed by a duty when it is absent."""
    if not re.search(r"还是|可以|必须|是否|能否", q):
        return None
    for first, second in zip(parts, parts[1:]):
        match = re.search(
            r"(不(?:具备|符合|满足))([\u3400-\u9fff]{2,16})(条件|资格|要求)的,((?:应当|必须|不得)[^,]{2,35})",
            second.text,
        )
        if not match:
            continue
        negative, subject, noun, duty = match.groups()
        prerequisite = subject + noun
        if not direct_label(prerequisite) or subject not in first.text or not scope.shared(q, subject):
            continue
        required = re.search(r"(?:应当|必须|须)(?:符合|具备|满足)[^,;。]{2,32}", first.text)
        if not required or not scope.shared(q, duty):
            continue
        if re.search(r"符合|具备|满足|没有资格", q):
            continue
        positive = negative[1:]
        labels = [positive + prerequisite, negative + prerequisite]
        proofs = [first.branch(subject, required[0]).bind(), second.branch(labels[1], duty).bind()]
        if all(proofs):
            return clarification.prompt("subject", "你们是否" + labels[0] + "？", labels) | dict(
                basis="eligibility",
                binary=positive,
                version=first.row["doc_version_id"],
                support={label: [first.row["unit_id"]] for label in labels},
                proofs=proofs,
            )


PARTICIPANT = re.compile(
    r"(?:[\u3400-\u9fff]{0,6}?(?:持有人|责任人|申请人|当事人|单位|经营人|承办人|机构|部门|持照人|管理局|公司|所有人|承运人|企业|机关))"
)
TARGET = re.compile(
    r"(?:向|到|交给|报送|报)([\u3400-\u9fff]{2,28}?)(?:重新注册|注册|提出申请|办理|备案|登记|报告|提交)"
)
FOCUS = re.compile(
    r"(?:我(?:们)?(?:是|作为|属于|指的是|说的是|问的是)|仅查询|只查|只问|只看|只核对|负责的是|问的是|作为)([^,。?]{2,24})"
)


def handoff(q, parts):
    """A sender can later be the receiver. A noun describing the matter isn't a role claim."""
    if not (re.search("一方", q) and re.search("哪个部门|谁|向哪|什么部门|办理机构|找哪", q)):
        return None
    roles = {}
    for p in parts:
        if not (verb := re.search(r"应当|必须", p.text)):
            continue
        before, after = p.text[: verb.start()], p.text[verb.end() :]
        destination = TARGET.search(after)
        if not destination or not re.search(r"部门|管理局|机关|机构|单位|局方|中心", destination[1]):
            continue
        # Restrict the quoted addressee to the actual head role ("接收…的…机构").
        actor = PARTICIPANT.match(before.rsplit("的", 1)[-1])
        if not actor:
            continue
        roles.setdefault(actor[0], p.branch(actor[0], destination[1]))
    if len(roles) != 2:
        return None
    focus = ",".join(FOCUS.findall(q))
    if any(re.search(re.escape(label) + "(?:本人|自己|这一方)", q) for label in roles):
        return None
    return build(focus, "subject", list(roles.values()), reason="handoff")


SEVERITY = re.compile(r"^(情节(?:严重|较重|特别严重)|后果严重)(?:的|时)?,")
LICENSE = re.compile(
    r"((?:已(?:经)?|没有|尚未|未)(?:取得|获得|拿到)([\u3400-\u9fff]{2,23}?(?:的批准|许可|同意|授权|资质|证书)))"
)


def documented_status(q, parts):
    """Ask about facts recorded by the authority. Never ask the user to decide severity."""
    if (
        re.search("处理决定|决定书|处罚通知|书面决定|裁决书", q)
        and re.search("档次|罚款|处罚|处理", q)
        and not re.search("情节|后果严重|认定为", q)
    ):
        for left, right in zip(parts, parts[1:]):
            severity = SEVERITY.match(right.text)
            first = re.search("警告|责令改正|罚款", left.text)
            further = re.search("罚款|吊销|暂扣|停产|停业", right.text)
            if not (severity and first and further and first[0] != further[0]):
                continue
            status = severity[1]
            extra = right.branch(status, further[0]).bind()
            if not extra:
                continue
            base = dict(
                unit=left.row["unit_id"],
                body=left.row["body_sha256"],
                when=[left.start, left.end],
                then=[left.start, left.end],
            )
            labels = ["已明确认定" + status, "已明确认定不属于" + status]
            msg = "有关文书是否明确认定“" + status + "”？如果文书没有写明，可以回复“不确定”。"
            return clarification.prompt("event", msg, labels) | dict(
                basis="aggravation",
                binary=status,
                version=left.row["doc_version_id"],
                support={label: [left.row["unit_id"]] for label in labels},
                proofs=[extra, base],
            )

    # Two explicit polarities of *the same* authorization must entail
    # different instructions. A statement of absent permission alone is not a pair.
    if not re.search("谁|向哪|怎么办|如何|什么|是否", q):
        return None
    groups = {}
    for part in parts:
        match = LICENSE.search(part.text)
        if not match or not direct_label(match[2].removesuffix("的批准")):
            continue
        effect = re.search(
            r"(?:应当|必须|不得|可以)(?:通知|向|报送|提交|办理|报告|申请|转交)[^,;。]{2,27}",
            part.text[match.end() :],
        )
        if effect:
            groups.setdefault(match[2], {})[match[1].startswith("已")] = part.branch(match[1], effect[0])
    for name, states in groups.items():
        if len(states) != 2 or name in q or LICENSE.search(q):
            continue
        pair = [states[True], states[False]]
        proofs = [b.bind() for b in pair]
        if all(proofs) and different([b.effect for b in pair]):
            labels = [b.condition for b in pair]
            return clarification.prompt("event", "是否已经取得" + name + "？", labels) | dict(
                basis="authorization",
                binary=name,
                version=pair[0].row["doc_version_id"],
                support={b.condition: [b.row["unit_id"]] for b in pair},
                proofs=proofs,
            )


ISSUER = re.compile(r"([^,]{2,20}?)由([^,]{2,28}?)(颁发|签发|批准|核发|审批|审定)")
ORGANIZER = re.compile(r"([^,]{2,28}?)负责((?:组织|具体|统一)办理.{2,25}?(?:具体事宜|相关事宜|有关事项))")
DIMENSION = re.compile(
    r"(?:^|,)([\u3400-\u9fff、]{2,20}?)(?:上|处|部位)(?:每个字的|的)?"
    r"(字高|字宽|高度|宽度|间距|长度|尺寸)((?:不小于|不低于|不超过|至少为|不得大于)\d+(?:\.\d+)?(?:厘米|毫米|米))"
)


def responsibilities(q, parts):
    """A formal issuer and the office organizing the same transaction can be distinct."""
    if not re.search(r"谁|哪个(?:单位|机构|部门)|哪一方|谁负责", q):
        return None
    for a, b in zip(parts, parts[1:]):
        issue = ISSUER.fullmatch(a.text)
        org = ORGANIZER.fullmatch(b.text)
        if not issue or not org or issue[1]+issue[3] not in org[2] or issue[3] not in q:
            continue
        if issue[1] not in q or org[1] == issue[2]:
            continue
        return build(q, "phase", [a.branch(issue[3], issue[2]), b.branch(org[2], org[1])],
                     reason="responsibility")
    return None


def position_limits(q, parts):
    """Compare parallel location-specific bounds of the same quantity in one sentence."""
    for part in parts:
        found = list(DIMENSION.finditer(part.text))
        if not 2 <= len(found) <= 3 or len({m[2] for m in found}) != 1 or found[0][2] not in q:
            continue
        if len({re.search(r"[毫厘]?米$",m[3])[0] for m in found}) != 1:
            continue
        labels = [m[1].rsplit("在",1)[-1] for m in found]
        if any("除" in label or label.endswith("外") for label in labels):
            continue
        return build(q, "location", [part.branch(label,m[3]) for label,m in zip(labels,found,strict=True)],
                     lead="你指的是哪个部位？", reason="position_limit")
    return None

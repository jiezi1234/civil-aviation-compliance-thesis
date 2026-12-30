"""Recognize a fact that switches between a general statement and its exception."""

import re

from . import clarification, scope
from .condition_evidence import build, different, direct_label

WORD = r"[\u3400-\u9fff]"
# The negative arm is checked against the literal complement of BOTH terms.
JOINT = re.compile(
    r"(?:对于|对|如果|如|若)(" + WORD + r"{2,14}?)(齐全|完整|合格|真实|有效|完备|充分)(?:且|并且|并)"
    r"((?:符合|满足|达到)" + WORD + r"{2,12}?)的?,((?:应当|必须|可以|予以)[^,]{2,26})"
)
APPLIES = re.compile(
    r"(?:原则上|一般|通常)由(" + WORD + r"{2,14}?)(承担|负担|支付|办理|受理|审批|负责|组织|决定),"
    r"(" + WORD + r"{3,14}?)由(" + WORD + r"{2,14}?)\2(?=,|$)"
)
PURPOSE = re.compile(
    r"(?:但|但是)(?:如|若|当)?("
    + WORD
    + r"{2,22}?)不(以"
    + WORD
    + r"{2,12}为目的)(?:的|时)?,((?:应当|须|必须|不得)[^,]{2,45})"
)


def verified(pair, basis, prompt, labels, flag, **extra):
    first, second = pair
    row = first.row
    if (
        row is not second.row
        or row.get("selection_ranges")
        or not row.get("doc_version_id")
        or not different([first.effect, second.effect])
        or not all(map(direct_label, labels))
    ):
        return None
    proofs = [first.bind(), second.bind()]
    if not all(proofs):
        return None
    return clarification.prompt("event", prompt, labels) | dict(
        version=row["doc_version_id"],
        basis=basis,
        binary=flag,
        proofs=proofs,
        support={s: [row["unit_id"]] for s in labels},
        **extra,
    )


def paired_requirements(q, parts):
    """Ask about one yes/no test. Do not infer a conjunction from a single positive fact."""
    for first, second in zip(parts, parts[1:]):
        m = JOINT.search(first.text)
        if not m:
            continue
        subject, a, b, result = m.groups()
        if subject not in q or not scope.shared(q, first.text):
            continue
        negative = subject + "不" + a
        opposite = re.match(
            r"(?:对于|对|如果|如|若)("
            + re.escape(negative)
            + r"或者?不"
            + re.escape(b)
            + r")的?,((?:应当|必须|可以|不予|不得)[^,]{2,36})",
            second.text,
        )
        if not opposite:
            continue
        state, terms = scope.requirement_check(q, [a, b])
        if state is not None or any(v in q for v in terms):
            continue
        positive = first.text[m.start(1) : m.end(3)]
        pair = [first.branch(positive, result), second.branch(opposite[1], opposite[2])]
        return verified(
            pair,
            "joint_requirements",
            subject + "是否" + "且".join(terms) + "？",
            [positive, opposite[1]],
            subject,
            terms=terms,
        )


def special_case(q, parts):
    """A named subcategory can never be offered as an alternative to its parent."""
    for p in parts:
        match = APPLIES.search(p.text)
        if not match:
            continue
        normal, act, specific, other = match.groups()
        if specific in q or normal == other or not direct_label(specific):
            continue
        # Identify a shared object of the query and both arms. Scope the general branch
        # before the exception, otherwise its quote may bind to the subtype itself.
        intro = p.text[: match.start()]
        parent = specific[-2:]
        if parent not in intro or parent not in q or not scope.shared(q, intro):
            continue
        if not scope.shared(q, intro.replace(parent, "")) and act not in q:
            continue
        general = p.branch(parent, normal + act)
        exception = p.branch(specific, other + act)
        usual, override = general.bind(), exception.bind()
        if not usual or not override or usual["then"][1] > override["when"][0]:
            continue
        return verified(
            [exception, general],
            "subtype",
            "这次是否属于“" + specific + "”？",
            ["属于" + specific, "不属于" + specific],
            specific,
        )


def stated_purpose(q, parts):
    """An explicit non-purpose qualification and a documented general permission."""
    for p in parts:
        match = PURPOSE.search(p.text)
        if not match or "为目的" in q:
            continue
        topic, positive, exception = match.groups()
        before = p.text[: match.start()]
        permission = re.search(r"(?:可以|可)(?:包括|包含|开展|进行|实施|办理)[^,]{2,32}", before)
        known = scope.shared(q, topic) & scope.shared(topic, before)
        if not permission or len(known) < 2 or not direct_label(positive):
            continue
        # General eligibility is not a finding that an applicant qualifies.
        general = p.branch(before[: permission.start()].rsplit(",", 1)[-1], permission[0])
        negative = "不" + positive
        return verified(
            [general, p.branch(negative, exception)],
            "purpose_test",
            "这次是否" + positive + "？",
            [positive, negative],
            positive,
        )


ACTIVITY = re.compile(
    r"^((?:从事|办理|承担|负责|参加|开展)"
    + WORD
    + r"{2,22}?)的("
    + WORD
    + r"{0,8}?(?:人员|单位|机构|部门|企业|员|人))(?=分为|应当|必须|应|除)"
)


def additional_duty(q, parts):
    """Recognize a duty added for the same role in another line of work."""
    if not re.search(r"增加|增设|额外|还需|另行|另需|另加|另外", q):
        return None
    for first, second in zip(parts, parts[1:]):
        a, b = ACTIVITY.match(first.text), ACTIVITY.match(second.text)
        if not (a and b) or a[2] != b[2] or a[2] not in q or a[1] == b[1]:
            continue
        base = first.text[a.end() :]
        if not re.fullmatch(r"(?:分为|应当|必须|应)[^,;。]{2,56}", base):
            continue
        added = re.match(
            r"除(?:上述|以上|前述|前款)[^,]{0,14}外,?((?:还|另)?(?:应当|必须|应|须)(?:增加|增设|加设|另行|另外)[^,]{2,36})",
            second.text[b.end() :],
        )
        if not added or not scope.shared(q, added[1]):
            continue
        return build(
            q,
            "operation",
            [first.branch(a[1], base), second.branch(b[1], added[1])],
            lead="你们承担的是哪一类工作？",
            reason="additional_duty",
        )


SUBJECT = re.compile(
    r"^((?:各|相关|有关)?" + WORD + r"{1,14}?(?:组|部门|单位|机构|委员会|中心))"
    r"(?:将|应当|负责|必须|应|须)"
)
DEST = re.compile(
    r"(?:通报|上报|报送|报|提交|通知)(?!会|告|文|表|单)("
    + WORD
    + r"{2,13}?(?:小组|组|部门|单位|机构|委员会|中心))(?:及[^,]{2,8})?$"
)


def successive_senders(q, parts):
    """In A → B → C only A and B can answer a question about which sender the user is."""
    if not re.search(r"报给谁|通报谁|报谁|提交给谁|通知谁", q):
        return None
    for first, second in zip(parts, parts[1:]):
        a, b = SUBJECT.match(first.text), SUBJECT.match(second.text)
        x, y = DEST.search(first.text), DEST.search(second.text)
        if not (a and b and x and y) or x[1] != b[1] or a[1] == b[1] or y[1] in (a[1], b[1]):
            continue
        if not scope.shared(q, first.text) & scope.shared(q, second.text):
            continue
        if any(actor[1].removeprefix("各") in q for actor in (a, b)):
            continue
        return build(
            q,
            "subject",
            [first.branch(a[1], x[1]), second.branch(b[1], y[1])],
            lead="你代表哪一方报送或通报？",
            reason="successive_senders",
        )

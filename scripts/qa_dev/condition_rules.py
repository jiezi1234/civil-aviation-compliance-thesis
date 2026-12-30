"""Extract comparable branches from verified clauses. Match patterns, never specific question IDs."""

from dataclasses import dataclass
import re

from . import clarification, condition_lists, measurements, scope
from .condition_evidence import Branch, build, case_text, different, relevant
from .condition_patterns import (
    documented_status,
    handoff,
    parallel_limits,
    position_limits,
    presence,
    responsibilities,
    qualification,
    tiered_measure,
)

from .condition_predicates import (
    additional_duty,
    paired_requirements,
    special_case,
    stated_purpose,
    successive_senders,
)

NUM = measurements.NUMBER
TIME = re.compile(NUM + r"个?(?:工作|日历|自然)?(?:年|个月|月|日|天|小时|分钟|学时|周)")
TITLE = re.compile(r"^(?:第[〇一二三四五六七八九十百千万零\d.]+条|\([一二三四五六七八九十百a-z\d]+\))+")
PHRASE = re.compile(r"[^。\n;；]+")
PERSON = r"[\u3400-\u9fff]{0,12}?(?:管理局|经营人|承运人|运营人|持有人|申请人|经营者|申请者|制造商|生产商|销售商|单位|机构|中心|企业|部门|公司|机关|人员|责任人|负责人|管理人|局方|民航局|机场)"
ACTOR = re.compile(r"(?:^|,)(" + PERSON + r")(?:收到[^。;]{2,42}?(?:后|时),)?(?:应当|负责|必须|应|须)")
HANDOFF = r"报告|报送|通报|申报|递交|提交|发送|广播|传送|交回|上报|备案"
SEND = re.compile(r"向([\u3400-\u9fff]{2,27}?)(" + HANDOFF + r")")
RECIPIENT = re.compile(
    r"(" + HANDOFF + r")([\u3400-\u9fff]{2,24}?(?:机构|管理局|民航局|局方|部门|中心|单位|机场|机关))$"
)
PHASE = re.compile(r"(?:哪|这|那|某)一?(?:个)?(?:步|环节|阶段)|一个环节|当前环节|所处阶段")
STEP = re.compile(
    HANDOFF
    + r"|公告|公布|办理|发布|更[新换]|重新发布|修订|转发|补报|续期|送达|通知|变更|注销|核发|返还|退还|完成审核"
)
PENALTY = re.compile(r"罚款|处罚|受罚|处理|罚金|罚多少|罚多重")
CORRECTION = re.compile(
    r"(?:拒不|逾期(?:仍)?[未不]|经责令(?:限期)?改正后仍不|未按期)(改正|整改|设置|报送|提交|办理|补正|履行|补缴|拆除|恢复)"
)


@dataclass(frozen=True)
class Piece:
    row: dict
    text: str
    start: int
    end: int

    def branch(self, condition, outcome):
        return Branch(self.row, condition, outcome, self.start, self.end)


def pieces(row):
    raw = row["span"][2]
    for part in PHRASE.finditer(raw):
        for match in re.finditer(r"(?:[^.．]|(?<=\d)[.．](?=\d))+", part[0]):
            start = part.start() + match.start()
            body = TITLE.sub("", scope.compact(match[0]))
            if body:
                yield Piece(row, body, start, start + len(match[0]))


def timing(q, parts):
    """Compare like deadlines, including different clocks for the same length of time."""
    if re.search(r"起算|算起|从哪|从何时|什么时候开始|从什么时间", q):
        clocks = {}
        for p in parts:
            for m in re.finditer(r"自([^,。;]{2,16}?)之?日起(" + TIME.pattern + r")", p.text):
                clocks.setdefault(m[2], {})[m[1]] = p
        for length, options in clocks.items():
            if len(options) != 2 or (TIME.search(q) and length not in q):
                continue
            # Keep the event and its clock in the same source sentence.
            arms = []
            for trigger, p in options.items():
                condition = re.search(r"(?:超过期限|逾期)(?:未|不)[\u3400-\u9fff]{1,8}(?=,|的,)", p.text)
                label = condition[0].removesuffix("的") if condition and "届满" in trigger else trigger
                arms.append(p.branch(label, "日起" + length))
            # Only this rule has proved distinct origins of the same period.
            return build(q, "phase", arms, lead="请确认你遇到的是哪种情况。", reason="start_event")
    if not PHASE.search(q) or not re.search("时间|内|时限|多久|什么时候|期限|几天|何时|多长|频次", q):
        return None
    actions = {}
    for p in parts:
        times = list(TIME.finditer(p.text))
        if len(times) != 1:
            continue
        clock = times[0]
        rest = p.text[clock.end() :]
        verbs = list(STEP.finditer(rest))
        if not verbs:
            continue
        verb = verbs[0][0]
        # An earlier event used to start a clock isn't itself the timed action.
        timing = p.text[max(0, clock.start() - 2) : clock.start()]
        prefix = re.search(r"每|提前|至少|不迟于|最迟", timing)
        effect = (prefix[0] if prefix and prefix.end() == len(timing) else "") + clock[0]
        item = re.search(r"将([\u3400-\u9fff]{2,15})$", rest[: verbs[0].start()])
        label = item[0] + verb if item and verb in {"交回", "送达", "退还", "返还"} else verb
        actions.setdefault(verb, p.branch(label, effect))
    if len(actions) == 2 and not any(x in q for x in actions):
        return build(q, "phase", list(actions.values()), reason="process_step")


def parties(q, parts):
    """Different parties can perform the same requested act with different recipients."""
    if not re.search(r"向谁|交给谁|向哪|哪个机构|由哪|哪一级|哪个部门|哪一方|谁负责|谁来|谁监管", q):
        return None
    groups = {}
    for p in parts:
        match = ACTOR.search(p.text)
        if not match:
            continue
        actor = match[1]
        rest = p.text[match.end() :]
        if re.search(r"监管|监督|管理|管辖|负责", q):
            reach = re.search(r"(?:对|管理|监督|负责)(全国|辖区内|本地区|本辖区|本行政区域内|本区域内)", rest)
            if reach and re.search(r"管理|监管|监督|管辖", rest):
                groups.setdefault("area", {}).setdefault(reach[1], p.branch(reach[1], actor))
        result = SEND.search(rest)
        if result:
            target, act = result.groups()
        elif result := RECIPIENT.search(rest):
            act, target = result.groups()
        else:
            continue
        if act in q and target not in q and not re.search(r"一个|几个|哪些", target):
            groups.setdefault(act, {}).setdefault(actor, p.branch(actor, target))
    for group, pairs in groups.items():
        if len(pairs) != 2:
            continue
        if group == "area":
            question = build(q, "location", list(pairs.values()), reason="territory")
        elif re.search(r"我们|我是|这一方|这一步|所属|我所在|所在的", q):
            question = build(
                q,
                "subject",
                list(pairs.values()),
                lead="你要查的是哪一方的" + group + "要求？",
                reason="responsible_party",
            )
        else:
            continue
        if question:
            return question


def escalation_pairs(parts):
    """A second stage may start after a comma as well as a full stop or semicolon."""
    for part in parts:
        raw = part.row["span"][2]
        for separator in re.compile(r"[,，]\s*(?=逾期|拒不|未按期|经责令)").finditer(
            raw, part.start, part.end
        ):
            left = scope.compact(raw[part.start : separator.start()])
            right = scope.compact(raw[separator.end() : part.end])
            yield (
                Piece(part.row, left, part.start, separator.start()),
                Piece(part.row, right, separator.end(), part.end),
            )
    yield from zip(parts, parts[1:])


def sanctions(q, parts):
    # Learning of a problem today does not establish when an order was
    # issued or whether it was carried out. Ask only after proving both stages.
    picking = bool(re.search("刚(?:刚)?(?:发现|查出|得知|知道)", q)
                   and re.search("选哪|属于哪|是哪种情况|适用哪|处在哪", q))
    if not PENALTY.search(q) and not picking:
        return None
    fines = []
    for p in parts:
        amounts = list(
            re.finditer(
                NUM + r"(?:万|亿)?元(?:以上(?:" + NUM + r"(?:万|亿)?元)?)?(?:以下)?(?:的)?罚款", p.text
            )
        )
        if amounts:
            fines.extend((p, a) for a in amounts)
    if (
        len(fines) >= 2
        and re.search(r"罚款|受罚|处罚对象|主体", q)
        and re.search("哪一方|这一方|一个对象|受罚对象|其中一方|我关心的|我们这一方", q)
    ):
        first, second = fines[:2]
        targets = []
        for p, fine in (first, second):
            before = p.text[: fine.start()]
            people = re.search(
                r"对(?:其|该)?([\u3400-\u9fff]{0,24}?(?:人员|负责人|机长|个人|责任人|职工|驾驶员))(?:给予警告,)?处(?:以)?$",
                before,
            )
            party = re.search(
                r"对(?:该)?([\u3400-\u9fff]{0,16}?(?:单位|机构|企业|承租人|所有人|经营人))(?:给予警告,)?处(?:以)?$",
                before,
            )
            org = re.findall(r"[\u3400-\u9fff]{0,6}?(?:单位|企业|机构)(?=违反)", before)
            label = (people or party)[1] if people or party else (org[-1] if org else "")
            if label:
                label = re.sub(r"^(?:其他|及其他|有关)+", "", label)
                targets.append(p.branch(label, fine[0]))
        if len(targets) == 2:
            if re.search(r"主管人员|责任人员|负责人|责任人|机长|单位本身|对单位|本单位|我们单位|公司本身", q):
                return None
            # The actor that committed the violation need not be the requested addressee.
            focus = re.split(r"[,。]", q)
            requested = "".join(s for s in focus if PENALTY.search(s))
            prompt = build(
                requested, "subject", targets, lead="你要核对哪一方的处罚？", reason="sanction_target"
            )
            if prompt:
                return prompt
    if not picking and not re.search("这一步|阶段|现在|目前|现状|这次|现时", q):
        return None
    if re.search("责令|警告|拒不|逾期|整改|改正|已改|首次|初次|未到期", q):
        return None
    for left, right in escalation_pairs(parts):
        condition = CORRECTION.match(right.text)
        if not condition:
            continue
        act = condition[1]
        if scope.deadline_state(q, act) is not None:
            return None
        order = re.search(
            r"责令[^,;。:]{0,28}?(?:限期)?" + (r"(?:改正|整改)" if act in {"改正", "整改"} else act),
            left.text,
        )
        if not order or (act not in {"改正", "整改"} and "限期" not in order[0]):
            continue
        consequence = re.search(r"罚款|停产|停业|吊销|撤销|暂扣", right.text)
        if not consequence:
            continue
        action = condition[0]
        if "逾期" in action:
            msg = f"已经被要求限期{act}，且超过期限仍未{act}吗？"
        else:
            msg = f"是否已被要求{act}，并出现了“{action}”的情况？"
        # Ask about the observed precondition. A "no" does not certify compliance.
        choices = ["已被要求" + act + "且" + action, "尚未进入" + action + "阶段"]
        later = right.branch(action, consequence[0]).bind()
        if not later:
            continue
        # The initial stage is witnessed by the whole preceding order, not
        # an invented affirmative ("has complied") or an assumed exemption.
        earlier = dict(
            unit=left.row["unit_id"],
            body=left.row["body_sha256"],
            when=[left.start, left.end],
            then=[left.start, left.end],
        )
        return clarification.prompt("phase", msg, choices) | dict(
            binary=action,
            ordered_action=act,
            basis="escalation",
            version=right.row["doc_version_id"],
            support={label: [proof["unit"]] for label, proof in zip(choices, (later, earlier), strict=True)},
            proofs=[later, earlier],
        )


def capacity(q, parts):
    """The same asset or credential can have different obligations for different holders."""
    if not re.search("应当|必须|义务", q) or not re.search("可以|自愿|许可", q):
        return None
    for i, p in enumerate(parts[:-2]):
        rule = re.fullmatch(
            r"([\u3400-\u9fff]{2,24})的([\u3400-\u9fff]{2,14})(应当|必须)([^,。]{2,32})", p.text
        )
        if (
            not rule
            or rule[2] not in q
            or rule[1] in q
            or not re.search(r"航空器|飞机|设备|资产|房屋|器材|车辆|无人机|设施", rule[2])
        ):
            continue
        prefix = "下列" + rule[2] + "可以" + rule[4]
        if parts[i + 1].text.rstrip(":") != prefix:
            continue
        # One permission governs the following enumerated categories. Its heading
        # alone does not establish that the user's holder is in the list.
        branches = [p.branch(rule[1], rule[3] + rule[4])]
        for item in parts[i + 2 :]:
            label = item.text.removesuffix("的" + rule[2])
            if label == item.text or not 2 <= len(label) <= 28 or re.search("其他|除外|另有|不适用", label):
                break
            branches.append(Branch(item.row, label, "可以" + rule[4], parts[i + 1].start, item.end))
        if len(branches) in (2, 3):
            if re.search(r"属于|所有人是|归[\u3400-\u9fff]{2,28}所有|由.{2,14}持有", q):
                return None
            return build(
                q,
                "subject",
                branches,
                lead="这"
                + ("架" if rule[2].endswith(("航空器", "飞机", "无人机")) else "项")
                + rule[2]
                + "归哪类主体所有？",
                reason="holder",
            )


REQUESTED_UNIT = re.compile(r"(?:多少|几)(?:个)?(工作日|小时|日|天|月|年|分钟|学时|秒|米|次|人|元)")
PAIR = re.compile(r"([A-Za-z0-9\u3400-\u9fff-]{2,16})和([A-Za-z0-9\u3400-\u9fff-]{2,16})")


def value_pairs(q, parts):
    """Split matching predicates, not arbitrary distinct numbers found in the same rule."""
    request = REQUESTED_UNIT.search(q)
    if not request:
        return
    unit = request[1]
    amount = re.compile(NUM + unit)
    combined = {}
    for p in parts:
        hits = list(amount.finditer(p.text))
        if len(hits) == 2 and re.search("或者|或是", p.text[hits[0].end() : hits[1].start()]):
            left, right = hits
            first = p.text[left.end() : right.start()].split("或")[0].rstrip(",")
            second = p.text[right.end() :]
            # Repeated wording after the value isolates a category. Require the
            # same verb and a common object, not just an overlapping noun.
            context = re.compile(r"^(在|从事|参加|使用)([^,]{2,22}?)(上|中|内)([^,]{2,26})$")
            a, b = context.match(first), context.match(second)
            if (
                a
                and b
                and a[1] == b[1]
                and a.groups()[2:] == b.groups()[2:]
                and scope.shared(q, a[4])
                and a[2] != b[2]
                and different([left[0], right[0]])
            ):
                yield [p.branch(a[2], left[0]), p.branch(b[2], right[0])]
        if len(hits) != 1 or "为" not in p.text:
            continue
        # Consider only ordered pairs explicitly enumerated in the clause.
        # One member must be fixed *in the question* in every candidate.
        prefix = p.text[: hits[0].start()]
        left, _, after = prefix.rpartition("为")
        pairs, comma, goal = after.partition(",")
        target = frozenset(scope.shared(q, goal))
        if not comma or not target or "、" not in pairs:
            continue
        labels = [PAIR.fullmatch(s) for s in pairs.split("、")]
        if not all(labels) or "前后" not in left:
            continue
        for pair in labels:
            for known, missing in ((2, 1), (1, 2)):
                side = "后" if known == 2 else "前"
                if not re.search(
                    side
                    + r"(?:一|面|方|一架|一段)?[\u3400-\u9fff]{0,3}?(?:是|为|属于)"
                    + re.escape(pair[known]),
                    q,
                ):
                    continue
                group = combined.setdefault((known, pair[known], unit, target), {})
                if (
                    pair[missing] in group
                    and group[pair[missing]]
                    and group[pair[missing]].effect != hits[0][0]
                ):
                    group[pair[missing]] = None
                else:
                    group.setdefault(pair[missing], p.branch(pair[missing], hits[0][0]))
    for group in combined.values():
        if len(group) == 2 and all(group.values()) and different([x.effect for x in group.values()]):
            yield list(group.values())


def category_for_value(q, parts):
    for pair in value_pairs(q, parts):
        prompt = build(q, "operation", pair, reason="quantity_category")
        if prompt:
            return prompt


PARENTHETICAL = re.compile(
    r"(" + NUM + r"(工作日|日历日|天|小时|分钟|学时|秒|千米|米|千克|人|元))"
    r"\(([\u3400-\u9fff]{2,14})\)"
)


def paired_values(q, parts):
    """Two alternative values can carry their condition in trailing parentheses."""
    for p in parts:
        matches = list(PARENTHETICAL.finditer(p.text))
        if len(matches) != 2:
            continue
        a, b = matches
        if (
            a[2] != b[2]
            or a[2] not in q
            or p.text[a.end() : b.start()] not in {"或者", "或", "、"}
            or len(scope.shared(q, p.text)) < 2
            or any(m[3] in q for m in matches)
        ):
            continue
        if any(
            re.search(r"包括|不含|含本|除外|见|注|附|以内|以上|以下|不少于|不超过", m[3]) for m in matches
        ):
            continue
        return build(q, "event", [p.branch(m[3], m[1]) for m in matches], reason="paired_values")


def quantity(q, parts):
    """Ask for an actual value only when the text uses that value as a condition."""
    if "损失" in q and re.search("分级|级别|哪一?级|等级|档次", q):
        levels = []
        for p in parts:
            when = re.search(
                r"(" + NUM + r"元以上(?:\(含\))?(?:" + NUM + r"元以下)?(?:直接)?(?:经济|财产)?损失)", p.text
            )
            label = re.match(r"([\u3400-\u9fff]{2,20})[,是]", p.text)
            if when and label:
                levels.append(p.branch(when[0], label[1]))
        if len(levels) >= 2:
            return build(
                q,
                "event",
                levels[:4],
                measure="amount",
                lead="这次的"
                + ("直接经济损失" if "直接经济损失" in q else "损失金额")
                + "是多少？请注明单位。",
                reason="value_band",
            )
    # Complementary bounds must refer to the same threshold and the same quantity.
    if re.search("间隔|重新|中断|再次", q):
        pairs = {}
        for p in parts:
            m = re.search(r"间隔(不超过|超过|不满|达到)(" + TIME.pattern + r"),([^;。]+)", p.text)
            if not m:
                continue
            effect = m[3].split(",")[-1]
            pairs.setdefault(m[2], {})[m[1]] = p.branch("间隔" + m[1] + m[2], effect)
        for bands in pairs.values():
            if set(bands) in ({"不超过", "超过"}, {"不满", "达到"}):
                return build(q, "event", list(bands.values()), measure="duration", reason="interval")
    if re.search("高度|海拔", q) and not re.search("什么高度|多少米|高度是多少|高度限制", q):
        bands = {}
        for p in parts:
            m = re.search(
                r"(" + NUM + r"(?:米|英尺|千米))(?:\(含\))?(以上|以下)的?(?:高度层|高度|空域)", p.text
            )
            if m and "," in p.text[m.end() :]:
                bands.setdefault(m[1], {})[m[2]] = p.branch(m[0], p.text.split(",")[-1])
        for choices in bands.values():
            if len(choices) == 2:
                return build(q, "location", list(choices.values()), measure="height", reason="threshold")
    # Identical counts can have different effects if accumulated or incurred at once.
    if not re.search("累计|累积|单次|一次(?:就|性|扣|达到)|一回", q):
        for value in re.findall(NUM + r"(?:分|次|件|人)", q):
            labels = {}
            for p in parts:
                m = re.search(
                    r"((?:[^,;]{2,9}后,)?(?:累计|累积)[\u3400-\u9fff]{0,7}|"
                    r"[\u3400-\u9fff]{0,5}(?:一次|单次)[\u3400-\u9fff]{0,5})" + re.escape(value),
                    p.text,
                )
                if m and (result := TIME.search(p.text, m.end())):
                    labels["累计" in m[1] or "累积" in m[1]] = p.branch(m[0], result[0])
            if len(labels) == 2:
                return build(
                    q, "event", list(labels.values()), lead="这次属于哪一种情形？", reason="accumulation"
                )


def discover(question, rows):
    q = case_text(question)
    sections = [list(pieces(r)) for r in rows if relevant(question, r)]
    for group in sections:
        if group and (listing := condition_lists.discover(q, group[0].row)):
            return listing
        for find in (
            responsibilities,
            position_limits,
            quantity,
            documented_status,
            additional_duty,
            paired_requirements,
            special_case,
            stated_purpose,
            successive_senders,
            sanctions,
            timing,
            capacity,
            presence,
            parallel_limits,
            tiered_measure,
            qualification,
            handoff,
            paired_values,
            category_for_value,
        ):
            if found := find(q, group):
                return found
    return parties(q, [p for group in sections for p in group])

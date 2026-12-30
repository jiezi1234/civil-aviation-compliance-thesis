"""Ask for one missing quantity. Never calculate the user's band or infer a unit."""

from decimal import Decimal
import re

from caac_quality import number as article_number

from . import scope

NUMBER = r"(?:\d+(?:\.\d+)?(?:万|亿)?|[零〇一二两三四五六七八九十百千万亿半]+)"
UNITS = {
    "amount": r"(?:亿|万|千)?元(?:人民币)?",
    "energy": r"(?:千瓦时|瓦特小时|瓦时|kwh|wh|焦耳)(?![A-Za-z/])",
    "mass": r"(?:公斤|千克|克|吨|磅|kg|g|t|lb)(?![A-Za-z/])",
    "duration": r"(?:个)?(?:完整的?)?(?:工作|日历|自然)?(?:年|月|天|日|周|小时|分钟|秒)",
    "height": r"(?:千米|公里|海拔米|英尺|米|ft|km|m)(?![/米秒a-z])",
    "distance": r"(?:千米|公里|海里|米|km|m)(?![/米秒a-z])",
    "count": r"(?:人|名|次|架|座|件|个|台|班|份|天)",
}
QUANTITY = {kind: re.compile(NUMBER + unit, re.I) for kind, unit in UNITS.items()}
QUESTIONS = {
    "amount": "请补充这次涉及的金额和单位。",
    "energy": "标注的能量是多少？请带上单位。",
    "mass": "实际重量是多少？请带上单位。",
    "duration": "两次之间实际间隔了多长时间？请带上单位。",
    "height": "你指的高度是多少？请带上单位。",
    "distance": "实际距离是多少？请带上单位。",
    "count": "这次涉及的数量是多少？请带上计量单位。",
}
RANGE = re.compile(NUMBER + r"[-至到~或及、]" + NUMBER)
BARE = re.compile(r"(?:是|约|大约|共|一共|合计|大概|有|为|大概是|金额是|高度为|间隔了)?" + NUMBER)
INCOMPLETE = re.compile(
    r"不是|并非|可能|拿不准|或|[~～]|[+-]\d|(?:^|从|^约)[至到]\d|负\d|大概|约有|左右|差不多"
)
DATE = re.compile(r"\d{4}年|\d+月\d+日|第" + NUMBER + r"(?:年|天|月|日)")


def reply(pending, message):
    """Units must come from the reply. Keep the user's words, including any inequality."""
    kind = pending.get("measure")
    text = scope.compact(message)
    if (
        kind not in QUANTITY
        or not text
        or len(text) > 88
        or scope.COMMANDS.search(text)
        or scope.INTERROGATIVE.search(text)
        or scope.NEW_GOAL.match(text)
        or "《" in text
        or re.search(r"第[\d零一二三四五六七八九十百]+条|[?？]|换个问题|另外", message)
    ):
        return None
    if scope.UNCERTAIN.search(text):
        return "unknown", ""
    matches = list(QUANTITY[kind].finditer(text))
    if not matches:
        if (
            BARE.fullmatch(text)
            or re.search(UNITS[kind] + r"$", text, re.I)
            or any(rx.fullmatch(text) for rx in QUANTITY.values())
        ):
            return "unclear", ""
        return None
    if (
        len(matches) != 1
        or RANGE.search(text)
        or scope.CHOICE_CONFLICT.search(text)
        or INCOMPLETE.search(text)
        or kind == "duration"
        and DATE.search(text)
        or re.search(r"(?:约|近|[0-9]+[,，])$", text[: matches[0].start()])
    ):
        return "unclear", ""
    if kind == "amount" and re.search(r"票价|票款|机票|账单|房租|工资", text) and "损失" not in text:
        return "unclear", ""
    return "refine", text


def remind(pending, message):
    """Keep the original question available after an answer with no units."""
    if BARE.fullmatch(scope.compact(message)):
        return pending | dict(question="这个数值还缺单位，请把数值和单位一起发来。")
    return pending


def magnitude(token):
    """Only for checking whether passages differ or include the relevant threshold."""
    if not token or len(token) > 20:
        return None
    factor = {"万": 10000, "亿": 100000000}.get(token[-1], 1)
    base = token[:-1] if factor != 1 else token
    if re.fullmatch(r"\d+(?:\.\d+)?", base):
        return Decimal(base) * factor
    if not re.fullmatch(r"[零〇一二两三四五六七八九十百千]+", base):
        return None
    n = article_number("第" + base.replace("两", "二") + "条")
    return n * factor if n is not None else None


COMPARATOR = re.compile(
    r"(不超过|不高于|不多于|不大于|不满|不低于|不少于|不小于|"
    r"超过|达到|高于|低于|大于|小于|至少|至多)$"
)
UPPER = {"不超过", "不高于", "不多于", "不大于", "不满", "低于", "小于", "至多"}


def required(kind, value, conditions):
    """Discard only provably disjoint bands. Unknown units and endpoints need both sides.

    This is a citation check, not an answer generator. No calendar conversion,
    currency conversion or inferred inclusion of an endpoint is permitted.
    """
    pattern = re.compile(r"(" + NUMBER + r")(" + UNITS[kind] + r")", re.I)
    item = pattern.search(scope.compact(value))
    all_bands = set(range(len(conditions)))
    if (
        not item
        or magnitude(item[1]) is None
        or re.search(
            r"以上|以下|高于|低于|超过|不满|至少|至多|多于|少于|以内|不到|大于|小于|达到|及其|不及", value
        )
    ):
        return all_bands

    def unit(word):
        symbol = word.lower().removesuffix("人民币").removeprefix("个").removeprefix("完整的")
        return {"瓦时": "wh", "瓦特小时": "wh", "千瓦时": "kwh", "公斤": "kg", "千克": "kg", "克": "g"}.get(
            symbol, symbol
        )

    actual = magnitude(item[1])
    needed = set()
    for index, condition in enumerate(conditions):
        label = scope.compact(condition)
        limits = list(pattern.finditer(label))
        if not limits:
            return all_bands
        for limit in limits:
            threshold = magnitude(limit[1])
            if threshold is None or unit(limit[2]) != unit(item[2]):
                return all_bands
            op = COMPARATOR.search(label[: limit.start()])
            suffix = label[limit.end() :].removeprefix("(含)")
            if op and suffix.startswith(("以上", "以下")):
                return all_bands
            if op:
                upper = op[0] in UPPER
            elif suffix.startswith(("以上", "以下")):
                upper = suffix.startswith("以下")
            else:
                return all_bands
            if upper and actual > threshold or not upper and actual < threshold:
                break
        else:
            needed.add(index)
    return needed or all_bands


def supplied(kind, text):
    return bool(QUANTITY[kind].search(text))


def infer(labels, query):
    """Infer the type only if every condition describes a bound on the same requested quantity."""
    pattern = r"(?:不超过|超过|不满|不低于|高于|低于|大于|小于|以上|以下|以内|外|至少|至多)"
    if not all(re.search(pattern, x) for x in labels):
        return None
    for name, signals in (
        ("amount", "损失|金额|数额|价款|金额分级|价值"),
        ("energy", "额定能量|能量值|电量"),
        ("mass", "重量|质量限额|重量限额"),
        ("duration", "中断|间隔|相隔|时长|重新|再次"),
        ("height", "高度|海拔"),
        ("distance", "距离|间距"),
        ("count", "人数|数量|次数|座位"),
    ):
        if re.search(signals, query) and all(supplied(name, x) for x in labels):
            return name
    return None

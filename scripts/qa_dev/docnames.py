"""Parse explicit publication selectors without turning dates in a case into versions."""

import re
from datetime import date

from . import clarification as cl
from .cross_index import LABEL, normalized


YEAR = r"(?:19|20)\d{2}"
DAY = rf"{YEAR}年\d{{1,2}}月\d{{1,2}}日"
EDITION = re.compile(
    rf"(?P<day>{DAY})(?P<effective>(?:起)?(?:施行|实施|生效))?(?:的?(?:版本?|那一版))?"
    rf"|(?P<year>{YEAR})年?(?:修订|施行)?的?(?:版本?|那一?版)"
)
CODE = re.compile(
    r"(?<![A-Z0-9-])(?:CCAR|AP|AC|MD|WM|IB)(?:-[A-Z0-9]+)+(?![A-Z0-9-])"
    r"|(?:中华人民共和国主席令|国务院、中央军委令|国务院令|国令|民航局令|民航总局)第[〇零一二三四五六七八九十百千0-9]+号令?"
    r"|(?:参作|国发|民航规)[\[〔]\d{4}[\]〕]\d+号",
    re.I,
)
REVISION = re.compile(r"(?<![A-Z0-9-])R\d+(?![A-Z0-9-])", re.I)
PREFIX = re.compile(r"^(?:就查|给我|按|依|列出|现行|最新|版的|版|的|文件|文号|[(:,])")
AFTER = re.compile(r"^(?:中的?|里的?|的|[,。?!:])?$")
BARE = re.compile(r"^(?:对|有何|关于|如何|怎么|是否|哪|规定|中|里|的|依据|要求|[,.。!?:]|$)")
DOC_REPLY = re.compile(r"^(?:文件(?:名)?是|就查|就选|选|这份是|是指|我指的是|我说的是|查的文件是)")
DETAIL = re.compile(
    r"^(?:我(?:们)?(?:说|指|问|要查)的是|问的是|具体是|我只问|我想问的是|补充一下|是指).{2,50}$"
)
CORRECT = re.compile(r"^(?:请|我想|我要)?(?:换成|改成|改查|改为|更正为|换到|改看|换查)(.+)$")


def fold(value):
    return re.sub("[‐‑‒–—−]", "-", normalized(value))


def day_key(value):
    try:
        return date(*map(int, re.findall(r"\d+", value))).isoformat()
    except ValueError:
        return ""


def unframe(text):
    return text.strip("()，,。?！!: ")


def prefix(value):
    """Require the entire leading text to be a request, not arbitrary words ending in a title."""
    text = EDITION.sub("", CODE.sub("", value))
    while text:
        rest = PREFIX.sub("", cl.REQUEST_PREFIX.sub("", text))
        if rest == text:
            break
        text = rest
    return not text


def marked(question, names):
    text = fold(question)
    # Try the full outer name first. A 改…决定 may itself contain 《…》.
    labels = list(re.finditer(LABEL, text))
    for title in names:
        if title not in text:
            continue
        before, _, after = text.partition(title)
        if "《" in before or not prefix(before):
            continue
        tail = EDITION.sub("", CODE.sub("", after)).replace("()", "")
        if len(labels) == 1:
            if not AFTER.fullmatch(re.split(LABEL, tail, 1)[0]):
                continue
        elif len(labels) > 1 or len(title) < 5 and title != "民航法" or not BARE.match(tail):
            continue
        return before + "《" + title + "》" + after
    return text


def selectors(text):
    """Only explicit version words and dates linked to a publication can narrow a search."""
    rest = cl.NAMES.sub("《》", text)
    codes = [m[0].upper() for m in CODE.finditer(rest)]
    rest = CODE.sub("", rest)
    revisions = [m[0].upper() for m in REVISION.finditer(rest)]
    dates = [
        ("year", m[1])
        for m in re.finditer(rf"({YEAR})年?(?:和|与|、|或|还是|到|至)(?={YEAR}年?(?:修订)?版)", rest)
    ]
    for m in EDITION.finditer(rest):
        if m["year"]:
            dates.append(("year", m["year"]))
        elif (
            m["effective"]
            or m[0].endswith(("版", "版本"))
            or re.search(r"(?:目录日期|发布于|《》\()$", rest[: m.start()])
        ):
            dates.append(("effective" if m["effective"] else "day", day_key(m["day"])))
    return codes, revisions, dates


def negated_selector(text):
    return bool(
        re.search(
            r"(?:不查|不要|不是|并非|排除|除去|不看)(?:《|(?:19|20)\d{2}年?版|(?:CCAR|AC|AP|MD|WM|IB)-|R\d+)",
            text,
            re.I,
        )
    )


def quoted_background(text):
    """'材料中引用了《…》第…条，想看原文' requests the text, not the outgoing edges."""
    m = cl.NAMES.search(text)
    if not m or not re.search(r"(?:引用|援引)了?$", text[: m.start()]):
        return False
    return bool(
        re.fullmatch(
            r"(?:的)?" + LABEL + r"[,。:]?(?:我|想|要|请|给我|看|查|核对|给出|提供|的|整条)*"
            r"(?:原文|全文|完整条文)(?:好吗|可以吗|吗)?[?。]*",
            text[m.end() :],
        )
    )


def graph_text(message, base):
    """Normalize a navigation address for the path parser only. Binding rechecks the full input."""
    text = fold(message)
    if quoted_background(text):
        return None
    if not getattr(base, "directory", None):
        return message
    marked_text = marked(message, base.directory.names)
    if not cl.NAMES.search(marked_text) and (code := CODE.search(marked_text)):
        # The literal code is just a syntactic placeholder. Only the directory can grant an ID.
        marked_text = marked_text[: code.start()] + "《" + code[0] + "》" + marked_text[code.end() :]
    qualifier = r"(?:" + CODE.pattern + "|" + REVISION.pattern + "|" + EDITION.pattern + ")"
    text = re.sub(
        r"(?<=》)(?P<bracket>\()?" + qualifier + r"(?(bracket)\))(?=第)", "", marked_text, flags=re.I
    )
    if text == fold(message):
        return message
    return text


def bare_request(text):
    """Strip only address syntax. Any remaining substantive question must still be answered."""
    if quoted_background(text):
        return "原文"
    text = re.sub(cl.NAMES.pattern + r"(?:中的|里的|里|中|的)?", "", text)
    text = EDITION.sub("", CODE.sub("", text))
    text = REVISION.sub("", re.sub(LABEL, "", text)).replace("()", "")
    return cl.REQUEST_PREFIX.sub("", text).strip("。，,?!！？")


def file_reply(text, explicit):
    if re.search(LABEL, text):
        return None
    name = cl.REQUEST_PREFIX.sub("", DOC_REPLY.sub("", text))
    name = re.sub(r"(?:里的|中的|这份(?:文件)?|那份(?:文件)?|这个文件|这部|那部)$", "", name)
    if cl.NAMES.fullmatch(name):
        return "refine", name
    if (token := cl.NAMES.match(name)) and (
        EDITION.fullmatch(unframe(name[token.end() :])) or CODE.fullmatch(unframe(name[token.end() :]))
    ):
        return "refine", name
    if re.search(r"什么|多久|哪|怎么|如何|是否|谁|吗$|[《》]", name):
        return None
    if CODE.fullmatch(name):
        return "refine", name
    if 2 <= len(name) <= 160 and (
        name.endswith(
            (
                "法",
                "条例",
                "办法",
                "规则",
                "规定",
                "标准",
                "细则",
                "通知",
                "规章",
                "规范",
                "要求",
                "决定",
                "指南",
                "规程",
                "办法(试行)",
            )
        )
        or explicit
    ):
        return "refine", "《" + name + "》"
    return None


def matches(meta, kind, value):
    if not value:
        return False
    if kind == "code":
        return meta["code"] == value
    if kind == "revision":
        return meta["code"].endswith(value)
    if kind == "day":
        return value in (meta["listed"], meta["effective"])
    return meta[kind] == value


def is_detail(text):
    return (
        DETAIL.fullmatch(text)
        and not re.search(r"哪|如何|怎么|是否|什么|吗|《|版|年|[?!]|不是|不查", text)
        and not cl.UNSAFE.search(text)
        and not CODE.search(text)
    )


def split_supplement(message):
    """A single version and one short, explicit statement may arrive in either order."""
    text = fold(message).strip("。?!,")
    parts = re.split(r"[,。;]", text)
    if len(parts) == 2:
        for selector, detail in (parts, parts[::-1]):
            if is_detail(detail) and (
                CODE.fullmatch(selector)
                or REVISION.fullmatch(selector)
                or re.search(YEAR, selector)
                or cl.NUMBER.fullmatch(selector)
            ):
                return selector, detail
    return text, ""


def version_reply(pending, message):
    text, detail = split_supplement(message)
    if detail and cl.NUMBER.fullmatch(text):
        return cl.resolve(pending, text)
    if re.search(LABEL, text):
        return None
    options = pending["options"]
    publications = pending["publications"]
    for label in options:
        if fold(label) == text:
            return "refine", label
    if negated_selector(text) or any(len(set(parts)) > 1 for parts in selectors(text)):
        return "unclear", ""
    if re.search(r"最新|现行|现在|当前|有效|旧版|新版|修订前|修订后", text) and not cl.NAMES.search(text):
        return "unverified_version", ""
    value = re.sub(
        r"^(?:就|我|想|选择|选|查的是|查|看|要|是|用|年份|版本|指的是|说的是|按|请|文号|目录日期)+", "", text
    )
    value = unframe(value)
    if m := re.fullmatch(f"({YEAR})年?(?:修订|施行)?(?:的|版|版本|那版|那一版|的版本|的那一版|年版)?", value):
        kind, key = "year", m[1]
    elif m := re.fullmatch(f"({DAY})((?:起)?(?:施行|实施|生效))?(?:的?(?:版|版本|那一版|那版))?", value):
        kind, key = ("effective" if m[2] else "day"), day_key(m[1])
    elif re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", value):
        kind, key = "day", day_key(value)
    elif CODE.fullmatch(value):
        kind, key = "code", value.upper()
    elif REVISION.fullmatch(value):
        kind, key = "revision", value.upper()
    elif cl.NAMES.fullmatch(value) or any(p["title"] == value for p in publications):
        name = value.removeprefix("《").removesuffix("》")
        if not any(p["title"] == name for p in publications):
            return None
        kind, key = "title", name
    elif is_detail(text):
        return "detail", text
    else:
        return None
    found = [o for o, p in zip(options, publications, strict=True) if matches(p, kind, key)]
    if len(found) == 1:
        return "refine", found[0]
    return ("unclear" if found else "version_not_found"), ""

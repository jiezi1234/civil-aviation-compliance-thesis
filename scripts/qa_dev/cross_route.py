"""Resolve an explicit article address before embedding. Never generate a graph query from text."""
from functools import lru_cache
from caac_quality import number as article_number
import re

from .cross_index import Catalog, KINDS, LABEL
from .cross_search import ADDRESS, Explorer, PathRequest, canonical_scope, read_suffix


@lru_cache(maxsize=1)
def active_catalog():
    return Catalog.build()


def live(settings):
    return Explorer(active_catalog(),settings)


NUMBER = r"[0-9零〇一二三四五六七八九十两]+"
DEPTH = re.compile(rf"({NUMBER})\s*跳")
INTENT = re.compile(r"跨条|追溯|多跳|引用|援引|关系链|路径|关联|什么关系|有关系|几跳|[0-9一二三四五六七八九十两]\s*跳")
REVERSE = re.compile(r"被[^，。？！?]{0,30}(?:引用|援引)|反向(?:查询|追溯|查找)?|"
                     r"(?:谁|哪些(?:规定|法规|条款|条文|文件)?|哪一?条(?:款|文)?)"
                     r"[^，。？！?]{0,6}?(?:引用|援引)(?!链|路径|关系|顺序|过程)")
SHORT_END = re.compile(rf"(?:到|至|通往|和|与|指向|引用了?|援引了?|→)\s*({LABEL})")
BRANCH = re.compile(rf"(?:切换到|选择|看看|查看|看|换到|选)?第?({NUMBER})(?:条|个)?(?:路径|分支)")
EXTEND = re.compile(r"(?:沿(?:这条|当前)路径)?(?:再|继续)(?:往下|追溯|追|走|查|向下)?(?:一|1)跳")
FROM_REF = re.compile(rf"(?:请)?(?:从|以)(E[1-5])(?:为起点|开始)?(?:跨条)?(?:追溯|查|走)({NUMBER})跳",re.I)
FILTERS = {"仅看明文引用":["REFERS_TO"], "仅看业务关联":list(KINDS[1:]),"所有关系":list(KINDS)}
LIMIT = "暂时只支持 1 到 3 跳。请调整跳数再试。"


class InvalidRequest(ValueError):
    pass


def number(text):
    if text.isdecimal():
        return int(text)
    if text=="两":
        return 2
    return article_number("第"+text+"条") or -1


def depth(question, default):
    depths = {number(v) for v in DEPTH.findall(question)}
    if len(depths)>1 or depths-{1,2,3}:
        raise InvalidRequest(LIMIT)
    return next(iter(depths),default)


def parse(message, default=2, *, base=None):
    if not INTENT.search(message):
        return None
    from .docnames import graph_text
    message = graph_text(message,base)
    if not message:
        return None
    message = canonical_scope(message)
    names = list(ADDRESS.finditer(message))
    if not names:
        if re.search(LABEL,message) and "《" not in message:
            raise InvalidRequest("请用《文件全名》第几条指定追溯起点。")
        return None
    # One explicit short endpoint may reuse the first title. Never silently
    # discard a third address, even when the first two are fully qualified.
    others = [m for m in re.finditer(LABEL,message)
              if not any(n.start()<=m.start()<n.end() for n in names)]
    if len(names)+len(others)>2:
        raise InvalidRequest("请一次指定一个起点和至多一个终点。")
    if REVERSE.search(ADDRESS.sub("该条",message)):
        raise InvalidRequest("当前只沿原文指向查询。请以写出引用的条款为起点。")
    def with_item(match):
        try:
            return match[0]+read_suffix(message[match.end():])
        except ValueError:
            raise InvalidRequest("暂时只支持整条或一个编号项，请核对起止条款的限定范围。") from None
    start = with_item(names[0])
    end = with_item(names[1]) if len(names)==2 else None
    if not end:
        short = SHORT_END.search(message,names[0].end())
        if others and not short:
            raise InvalidRequest("请明确从哪个条款追溯到哪个终点。")
        if short:
            try:
                end = "《"+names[0][1]+"》"+short[1]+read_suffix(message[short.end():])
            except ValueError:
                raise InvalidRequest("请限定一个终点条款或编号项。") from None
    if max(len(start),len(end or ""))>220:
        raise InvalidRequest("请缩短文件名并核对条号。")
    extra = substantive(message)
    navigation = message.removesuffix(extra) if extra and extra!=message else message
    focus = re.search(r"(?:关注|聚焦|关键词为?|重点看)[：:\s]*([^，。！？,?；]+)", message)
    literal = "引用" in message or "援引" in message
    direct = literal and not re.search("引用链|援引链|间接引用|多跳|追溯|几跳",message)
    if direct:
        default = 1
    elif end and not DEPTH.search(message):
        default = 3
    relations = next((r for t,r in FILTERS.items() if t in message),["REFERS_TO"] if literal else list(KINDS))
    bounded = "以内" in message or "至多" in message or (end and not direct and not DEPTH.search(message))
    return PathRequest(start=start,end=end,hops=depth(message,default),relations=relations,
                       exact=not bounded,
                       list_all=bool(re.search(r"哪些|哪几|逐一|分别列|所有(?:的)?(?:引用|条|路径)|全部|列全",navigation)),
                       focus=focus[1][:100] if focus else "")


NODE = r"(?:起点|起始条款|首条|终点|最后一条|末条|中间(?:条款|条文|节点|一条|那条)|沿途|逐条|每一?条(?:款|文)?|各(?:个节点|条款|条文))"
CONTENT = re.compile(
    rf"(?:请)?(?:看看|看|给出|说明|列出|展示|核对|查阅|查)?(?:分别|具体|路径上的?)?{NODE}"
    r"(?:的|条款|条文|都|具体|各自|分别|主要|完整|原文|正文|内容|是|有|规定|写|什么|了|怎么|怎样){1,16}[?？。！!]*$"
)
SUBJECT_ASK = re.compile(
    r"谁|多久|多少|几(?:日|天|小时|年|次|个月|份)|何时|多长时间|如何(?:办理|处理|申请|报告|提交)|怎么办|"
    r"可否|是否(?:适用|需要|应当|允许|可以)|"
    r"哪(?:些|种|个)(?:材料|条件|要求|情形|部门|主体|单位|信息|记录|资料|文件内容|事项|程序|手续|人员|义务|责任)|"
    r"(?:提交|提供|具备|满足|需要|保存|保留|规定了|载明了|写了)什么|"
    r"(?:主体|时限|期限|义务|条件|材料|要求|内容|情形|责任|程序|规定)(?:是什么|有哪些|分别|为何|是指)"
)
BOUNDARY = re.compile(r"(?:[，,。？！?；;]\s*)?(?:并且?|同时|另外)(?:请)?(?:说明|回答|给出|核对|解释|告诉我)|[，,。？！?；;]\s*")


def substantive(message):
    """Keep conditions next to the business question, even across another comma."""
    def asks(text):
        return SUBJECT_ASK.search(ADDRESS.sub("",text)) or CONTENT.fullmatch(text)
    for boundary in BOUNDARY.finditer(message):
        lead,tail = message[:boundary.start()],message[boundary.end():].strip()
        if not tail or not INTENT.search(lead):
            continue
        # A preliminary navigation request ("列出路径，并说明...") isn't
        # part of the business question. Skip it, but never discard conditions.
        first = BOUNDARY.split(tail,maxsplit=1)[0]
        if INTENT.search(first) and not asks(first) and not re.search(NODE,first):
            continue
        if asks(tail) or (re.search(NODE,tail) and re.search(r"什么|如何|哪[些种个]|有哪些|应当|能否",tail)):
            return tail
    return message if asks(message) else ""


def command(message):
    """Follow-up commands only apply to the active graph topic."""
    text = re.sub(r"[\s！？?!。]","",message)
    if EXTEND.fullmatch(text):
        return "extend",1
    if text in {"下一组路径","继续列出路径","继续查看剩余路径"}:
        return "next",None
    if text=="上一组路径":
        return "previous",None
    branch = BRANCH.fullmatch(text)
    if branch:
        return "branch",number(branch[1])
    if re.fullmatch(rf"(?:查看|改为|改成|重新查|追溯|查|看)?{NUMBER}跳(?:路径)?",text):
        return "depth",depth(text,2)
    if text in FILTERS:
        return "filter",FILTERS[text]
    if text in {"重新查询","重试","刷新路径"}:
        return "retry",None


def bind_publication(path, question, publication, directory, catalog):
    """Resolve both ends using the same edition for a short endpoint. Never drop an item qualifier."""
    from . import clarification, docnames
    from .cross_search import locate
    first = ADDRESS.match(path.start)
    if not first:
        return path, None  # A previously verified E reference is already bound by its ID.
    marked = docnames.marked(canonical_scope(question),directory.names)
    if clarification.CURRENT.search(marked):
        return path, "unverified_version"
    separate = path.end and (last := ADDRESS.match(path.end)) and last[1]!=first[1]
    if separate and (publication or any(docnames.selectors(marked))):
        return path, "multiple_addresses"
    updates = {}
    for field in ("start","end"):
        value = getattr(path,field)
        if not value or not (match := ADDRESS.match(value)):
            continue
        if separate:
            query = match[0]
        else:
            # The only other label is the path endpoint. It is resolved below, never ignored.
            query = re.sub(LABEL,lambda _:match[2],marked)
        result = directory.locate(query, publication)
        if result.pending:
            if separate or result.pending["slot"]!="version":
                return path, "multiple_addresses"
            return path, result.pending
        if result.state:
            return path, result.state
        if len(result.uids)!=1:
            return path, "empty"
        uid = result.uids[0]
        current, suffix = locate(catalog,value)
        if current==[uid]:
            continue
        if suffix:
            return path, "unsupported_scope"
        if uid not in catalog.members:
            return path, "insufficient_path"
        updates[field] = uid
    return path.model_copy(update=updates), None


def adjust(previous, change):
    data = dict(previous["path"])
    prefix = list(previous.get("prefix",[]))
    if change:
        kind,value = change
        if kind=="extend":
            prefix = previous.get("path_keys",[])
            if not prefix:
                raise InvalidRequest("当前没有已核对的路径可以延伸。")
            if len(prefix)>=3:
                raise InvalidRequest(LIMIT)
            data.update(hops=len(prefix)+1,option=1,offset=0,exact=True,end=None,list_all=False)
        elif kind in {"next","previous"}:
            offsets = previous.get("previous_offsets",[])
            offset = previous.get("next_offset") if kind=="next" else (offsets[-1] if offsets else None)
            if offset is None:
                raise InvalidRequest("当前没有可切换的路径组。")
            data.update(option=1,list_all=True,offset=offset)
        elif kind=="branch":
            value -= data.get("offset",0)
            if not 1<=value<=data["max_paths"]:
                raise InvalidRequest("请选择已列出的路径编号。")
            data.update(option=value,list_all=False)
        elif kind=="depth":
            data.update(hops=value,option=1,offset=0,exact=True)
            prefix = []
        elif kind=="filter":
            data.update(relations=value,option=1,offset=0)
            prefix = []
    return PathRequest(**data),prefix

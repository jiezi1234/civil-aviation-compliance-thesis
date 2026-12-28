"""Resolve an explicit article address before embedding. Never generate a graph query from text."""
from functools import lru_cache
import re

from .cross_index import Catalog, KINDS, LABEL
from .cross_reply import error, query
from .cross_search import ADDRESS, Explorer, PathRequest, read_suffix


@lru_cache(maxsize=1)
def active_catalog():
    return Catalog.build()


def live(settings):
    return Explorer(active_catalog(),settings)


NUMBER = r"[0-9零〇一二三四五六七八九十两]+"
DEPTH = re.compile(rf"({NUMBER})\s*跳")
INTENT = re.compile(r"跨条|追溯|多跳|引用|关系链|路径|关联|什么关系|有关系|几跳|[0-9一二三四五六七八九十两]\s*跳")
REVERSE = re.compile(r"(?:谁|哪些(?:规定|法规|条款|条文|文件)?|哪一条|哪条).{0,5}引用|被.{0,12}引用|反向(?:查询|追溯)")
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
    return "零一二三四五六七八九十".find(text) if len(text)==1 else -1


def depth(question, default):
    depths = {number(v) for v in DEPTH.findall(question)}
    if len(depths)>1 or depths-{1,2,3}:
        raise InvalidRequest(LIMIT)
    return next(iter(depths),default)


def parse(message, default=2):
    if not INTENT.search(message):
        return None
    names = list(ADDRESS.finditer(message))
    if not names:
        if re.search(LABEL,message) and "《" not in message:
            raise InvalidRequest("请用《文件全名》第几条指定追溯起点。")
        return None
    if len(names)>2:
        raise InvalidRequest("请一次指定一个起点和至多一个终点。")
    if REVERSE.search(message):
        raise InvalidRequest("当前只沿原文指向查询。请以写出引用的条款为起点。")
    def with_item(match):
        try:
            return match[0]+read_suffix(message[match.end():])
        except ValueError:
            raise InvalidRequest("暂时只支持整条或一个编号项，请核对起止条款的限定范围。") from None
    start = with_item(names[0])
    end = with_item(names[1]) if len(names)==2 else None
    if not end:
        short = re.compile(rf"(?:到|至|通往|和|与)\s*({LABEL})").search(message,names[0].end())
        if short:
            try:
                end = "《"+names[0][1]+"》"+short[1]+read_suffix(message[short.end():])
            except ValueError:
                raise InvalidRequest("请限定一个终点条款或编号项。") from None
    if max(len(start),len(end or ""))>220:
        raise InvalidRequest("请缩短文件名并核对条号。")
    focus = re.search(r"(?:关注|聚焦|关键词为?|重点看)[：:\s]*([^，。！？,?；]+)", message)
    literal = "引用" in message
    direct = literal and not re.search("引用链|间接引用|多跳|追溯|几跳",message)
    if direct:
        default = 1
    elif end and not DEPTH.search(message):
        default = 3
    relations = next((r for t,r in FILTERS.items() if t in message),["REFERS_TO"] if literal else list(KINDS))
    bounded = "以内" in message or "至多" in message or (end and not direct and not DEPTH.search(message))
    return PathRequest(start=start,end=end,hops=depth(message,default),relations=relations,
                       exact=not bounded,
                       focus=focus[1][:100] if focus else "")


def command(message):
    """Follow-up commands only apply to the active graph topic."""
    text = re.sub(r"[\s！？?!。]","",message)
    if EXTEND.fullmatch(text):
        return "extend",1
    branch = BRANCH.fullmatch(text)
    if branch:
        return "branch",number(branch[1])
    if re.fullmatch(rf"(?:查看|改为|改成|重新查|追溯|查|看)?{NUMBER}跳(?:路径)?",text):
        return "depth",depth(text,2)
    if text in FILTERS:
        return "filter",FILTERS[text]
    if text in {"重新查询","重试","刷新路径"}:
        return "retry",None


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
            data.update(hops=len(prefix)+1,option=1,exact=True,end=None)
        elif kind=="branch":
            if not 1<=value<=data["max_paths"]:
                raise InvalidRequest("请选择已列出的路径编号。")
            data["option"] = value
        elif kind=="depth":
            data.update(hops=value,option=1,exact=True)
            prefix = []
        elif kind=="filter":
            data.update(relations=value,option=1)
            prefix = []
    return PathRequest(**data),prefix


def single(explorer, request, parsed):
    allowed = [r for r in parsed.relations if r in request.relations]
    if "hops" in request.model_fields_set and parsed.hops>request.hops and not parsed.exact:
        parsed = parsed.model_copy(update={"hops":request.hops})
    if (not allowed or request.top_k<2 or
            ("hops" in request.model_fields_set and parsed.hops>request.hops)):
        return error("insufficient_path")
    plan = parsed.model_copy(update=dict(relations=allowed,max_paths=request.max_paths,facts=request.facts))
    out = query(explorer,plan,max_evidence=request.top_k)
    if out["status"]=="source_only" and "报告时限" in request.question:
        if not any(s["relation"]=="SPECIFIES_DEADLINE" for s in out["paths"][0]["steps"]):
            return error("insufficient_path")
    return out

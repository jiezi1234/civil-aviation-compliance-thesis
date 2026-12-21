"""Shared entry points for the offline pipeline and the registered experiment."""
import re
import caac_clause_audit as audit
import caac_clause_reading as reading
from caac_whole_tasks import sg, ensure

schema=reading.schema
tree=schema.tree


def target(c):
    ensure(isinstance(c,dict) and isinstance(c.get("T"),dict) and isinstance(c.get("context"),dict)
           and isinstance(c.get("links"),list),"Incomplete evidence packet")
    for item in (c["T"],*c["context"].values()):
        ensure(isinstance(item,dict) and type(item.get("span")) is list and len(item["span"])==3
               and type(item["span"][2]) is str and all(isinstance(item.get(k),str) and item[k].strip()
               for k in ("title","unit_id","doc_version_id","body_sha256","file_sha256"))
               and re.fullmatch("[a-f0-9]{64}",item["file_sha256"]),"Invalid source reference")
        schema.source_text({"T":item})
    text=schema.source_text(c)
    ensure(0<len(text)<=6000 and len(tree.build(text)["leaves"])<=200,"Target exceeds single-read capacity")
    return text


def job(c,sid,channel,ids=None):
    ensure(isinstance(sid,str) and re.fullmatch(r"[\w.:/-]{1,160}",sid),"Bad sample key")
    prefix="check-" if channel=="local" else "v2-"
    return schema.job(c,prefix+sid,channel,ids)


def channel(t,index,c,sid,k,raw,ids=None):
    request=job(c,sid,k,ids)
    bound=isinstance(raw,dict) and "id" in raw
    if bound:
        ensure(raw["id"]==request["id"],"Reply belongs to another request or scope")
    elif isinstance(raw,str):
        raw=dict(text=raw,usage=dict(finish="stop"))
    elif isinstance(raw,dict) and "parts" in raw:
        raw=dict(text=sg.pack(raw),usage=dict(finish="stop"))
    result=reading.read(t,index,raw,ids)
    result.update(request=request["id"],request_bound=bound,provider=request["provider"])
    return result


def prepare(c,sid,whole,blind=None,local=None):
    t=target(c)
    index=tree.build(t)
    shape=audit.geometry(t,index)
    attrs=audit.attributes(t,index,shape)
    reads={"whole":channel(t,index,c,sid,"whole",whole)}
    if blind is not None:
        reads["blind"]=channel(t,index,c,sid,"blind",blind)
    scope=audit.plan(index,attrs,reads)
    if local is not None:
        ensure(blind is not None and scope,"Unexpected local reply")
        reads["local"]=channel(t,index,c,sid,"local",local,[x["i"] for x in scope])
    # String keys on all maps that cross the JSON boundary.
    shape["by_piece"]={str(k):v for k,v in shape["by_piece"].items()}
    return dict(tree=index,structure=shape,attributes={str(k):v for k,v in attrs.items()},
                readings=reads,recheck=scope)


def raw_pair(replies,sid):
    return tuple(replies[k]["v2-"+sid] for k in ("whole","blind"))

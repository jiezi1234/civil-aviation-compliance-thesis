"""Recover independently verified role edges from complete but locally invalid replies."""
from collections import defaultdict
from contextlib import closing
from copy import deepcopy
import json
import re

import caac_role_run as rr
from caac_evidence_links import check

BOUNDARY=re.compile(r"[。！？；;\r\n]")
FUNCTION=re.compile(r"(?:(?:应当|应|须|必须|不得|禁止|可以|可|方可|有权|依法)(?:通过|采用|按照|根据)?|在|由|通过|予以)")


def reason(job,inv,edge):
    h=inv["slots"][edge["slot"]]
    seg=rr.p.targets(job)[edge["target"]]
    t,off=seg["text"],seg["start"]
    if not (off<=h["start"]<h["end"]<=seg["end"] and
            t[h["start"]-off:h["end"]-off]==h["verb"]):
        return "anchor_mismatch"
    word=edge["text"]
    if not word.strip() or FUNCTION.fullmatch(word):
        return "function_word"
    if edge["role"] in ("接收","被处理","对象","执行") and word.endswith(("方式","途径","方法")):
        return "method_as_entity"
    if BOUNDARY.search(t[min(edge["start"],h["start"])-off:max(edge["end"],h["end"])-off]):
        return "different_sentence"
    if h["start"]<edge["end"] and edge["start"]<h["end"]:
        return "overlapping_predicate"
    return None


def isolate(job,inv,raw):
    """Split the target array before validation. Reuse the normal typed selector checks."""
    try:
        obj=json.loads(raw,object_pairs_hook=rr.prior.unique_keys)
    except (ValueError,TypeError,RecursionError):
        return dict(state="blocked",reason="invalid_json",entries=[])
    if (not isinstance(obj,dict) or set(obj)-{"links","pending"} or
            not isinstance(obj.get("links"),list) or not isinstance(obj.get("pending",[]),list)):
        return dict(state="blocked",reason="invalid_envelope",entries=[])
    entries=[]
    seen=defaultdict(list)
    for section in ("links","pending"):
        for n,row in enumerate(obj.get(section,[])):
            base=dict(section=section,row=n,status="invalid")
            if not isinstance(row,list) or len(row)!=3 or not isinstance(row[2],list) or not row[2]:
                entries.append(dict(base,reason="shape"))
                continue
            cid,role,slots=row
            # A literal must not be interpreted relative to several different targets.
            targets={inv["slots"][i]["target"] for i in slots if type(i) is int and i in inv["slots"]}
            for k,slot in enumerate(slots):
                entry=dict(base,index=k,cid=cid,role=role,slot=slot)
                entries.append(entry)
                if isinstance(cid,str) and (not cid.strip() or len(targets)>1):
                    entry["reason"]="ambiguous_literal"
                    continue
                single={"links":[]}
                single[section]=[[cid,role,[slot]]]
                values,errors=rr.parse(job,inv,json.dumps(single,ensure_ascii=False))
                if errors:
                    entry["reason"]=errors[0].split(":")[-1]
                    continue
                edge=values[0]
                entry.update(edge=edge,status="eligible",reason="validated")
                seen[(slot,edge["start"],edge["end"])].append(entry)
    for group in seen.values():
        roles={x["role"] for x in group}
        pending=any(x["edge"]["pending"] for x in group)
        for i,entry in enumerate(group):
            issue=("role_conflict" if len(roles)>1 else "pending" if pending else
                   "duplicate" if i else reason(job,inv,entry["edge"]))
            if issue:
                entry.update(status="withheld",reason=issue)
    return dict(state="partial" if any(x["status"]=="eligible" for x in entries) else "blocked",
                entries=entries,rows=sum(len(obj.get(k,[])) for k in ("links","pending")))


def archived_reply(db,job,sid,inv,record):
    """Reproduce the prompt key and terminal errors. Reject incomplete or foreign responses."""
    check(record["job_id"]==job["job_id"] and record["sample_id"]==sid and
          record["signature"]==rr.batch.fingerprint(inv) and record["review_status"]=="pending"
          and record["state"]=="invalid" and record["issues"] and not record["links"],"inventory_mismatch")
    saved=db.execute("SELECT record FROM results WHERE sample=?",(sid,)).fetchone()
    check(saved and json.loads(saved["record"])==record,"record_mismatch")
    rounds=record["rounds"]
    check([r["step"] for r in rounds] in (["roles"],["roles","review"]),"invalid_rounds")
    errors=[]
    for r in rounds:
        payload=rr.flash.payload(rr.messages(job,inv,errors),1900)
        key=rr.batch.fingerprint([rr.flash.URL,sid,r["step"],payload])
        check(r["key"]==key,"request_mismatch")
        row=db.execute("SELECT * FROM calls WHERE id=? AND sample=? AND step=?",(key,sid,r["step"])).fetchone()
        check(row and row["state"]=="success" and json.loads(row["usage"])==r["usage"]
              and r["usage"]["finish"]=="stop" and isinstance(row["reply"],str),"incomplete_reply")
        raw=row["reply"]
        _,errors=rr.parse(job,inv,raw)
        check(errors and errors==r["issues"],"replay_mismatch")
    check(errors==record["issues"],"issue_mismatch")
    return raw


def prepare(plan,base,records,ledger):
    """Pass only the eligible subset through the existing scope engine, preserving the failed log."""
    by_id={r["sample_id"]:r for r in records}
    check(len(records)==len(by_id) and set(by_id)=={s for _,s in plan},"Missing or duplicate role record")
    if not any(r["state"]=="invalid" for r in records):
        return records,{}
    jobs=rr.by_job(base)
    audits={}
    with closing(rr.read_db(ledger)) as db:
        for job,sid in plan:
            rec=by_id[sid]
            if rec["state"]!="invalid":
                continue
            inv=rr.rc.inventory(job,jobs[job["job_id"]])
            try:
                raw=archived_reply(db,job,sid,inv,rec)
            except (ValueError,KeyError,TypeError,RecursionError) as exc:
                audits[sid]=dict(state="blocked",reason=str(exc),entries=[],issues=rec["issues"])
                continue
            audit=isolate(job,inv,raw)
            audit.update(issues=rec["issues"],source_state=rec["state"],signature=rec["signature"],
                         key=rec["rounds"][-1]["key"],reply_sha256=rr.p.sha(raw.encode("utf8")),
                         slots=deepcopy(inv["slots"]))
            audits[sid]=audit
            if audit["state"]=="partial":
                subset=[v["edge"] for v in audit["entries"] if v["status"]=="eligible"]
                by_id[sid]=dict(rec,state="success",issues=[],links=subset)
    return [by_id[sid] for _,sid in plan],audits

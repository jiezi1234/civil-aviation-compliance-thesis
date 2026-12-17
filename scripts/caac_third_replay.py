"""Lossless offline compatibility for optional source_span in held, unlocated quotes.

The frozen role pass indexes source_span during its final equality check. A missing
span must compare equal to a missing span without creating a synthetic location.
No field is inserted, even in memory. Membership, iteration and JSON are unchanged.
"""
import asyncio
import json
from copy import deepcopy

import caac_third_eval as frozen


class UnlocatedFact(dict):
    def __missing__(self,key):
        if key=="source_span":
            return None
        raise KeyError(key)


def adapt(base):
    wrapped=deepcopy(base)
    count=0
    for f in wrapped["facts"]:
        if "source_span" in f["fact"]:
            continue
        frozen.require(f["status"]=="hold" and not f.get("action") and "unlocated_quote" in f["remaining"],
                       "Missing source on an eligible action")
        f["fact"]=UnlocatedFact(f["fact"])
        count+=1
    frozen.require(json.dumps(base,sort_keys=True)==json.dumps(wrapped,sort_keys=True),"Changed source")
    return wrapped,count


def restore_held(bundle,base,unavailable):
    """Restore metadata omitted when failed jobs were appended after preview generation."""
    ids={f["action"]["action_id"] for f in bundle["facts"] if f.get("action") and
         f["sample_id"] in unavailable and f["status"]=="hold"}
    required={key for f in bundle["facts"] for key in f.get("action",{}).get("group_ids",[])}
    missing=sorted(required-bundle["groups"].keys())
    for key in missing:
        src=base["groups"][key]
        frozen.require(set(src["members"])<=ids,"Not an unavailable action group")
        bundle["groups"][key]=deepcopy(src)
    return missing


def complete_evidence(report,base):
    # Keep every scored prediction and all graph data as returned by the frozen code.
    read=lambda name:json.loads((frozen.v.OUT/(name+".json")).read_bytes())
    prior=read("分阶段评分")
    labels=json.loads(frozen.v.LABELS.read_bytes())
    for name,k in (("旧版角色证据","roles"),("作用范围证据","scope")):
        bundle=read(name)
        restored=restore_held(bundle,base,report["unavailable"])
        recalculated=frozen.score.evaluate(labels,bundle)
        frozen.require(json.loads(json.dumps(recalculated))==prior[k],"Score drift")
        if k=="scope":
            frozen.audit.verify(bundle,read("候选子图"))
        if restored:
            frozen.run.b.write_json(frozen.v.OUT/(name+".json"),bundle)
        print(k,"restored held groups",len(restored))


def main():
    plan,base,actions,roles,usage=asyncio.run(frozen.run.run())
    wrapped,n=adapt(base)
    report=frozen.analyze(plan,wrapped,actions,roles,usage)
    complete_evidence(report,base)
    frozen.require(json.loads((frozen.v.OUT/"动作证据.json").read_bytes())==json.loads(json.dumps(base)),
                   "Source evidence mutated")
    print("Optional missing spans:",n)
    for k,r in report["stats"].items():
        print(k,[r[field]["f1"] for field in ("action","relation","complete")])
    print(report["paired"]["roles_to_scope"])


if __name__=="__main__":
    main()

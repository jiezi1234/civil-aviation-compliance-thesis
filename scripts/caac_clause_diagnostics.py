"""Post hoc diagnostics only. Leave groups and unchanged-predicate role counts never change official grades."""
import argparse
from collections import Counter
import caac_clause_study as study
from caac_whole_tasks import ctx,sg,ensure

METRICS=study.METRICS
K=study.ge.ROLES


def predicates(events):
    result={(e["kind"],tuple(e["focus"])):e for e in events}
    ensure(len(result)==len(events),"Compare only unique anchors")
    return result


def roles(e):
    return {(field,tuple(v))for field in K for v in e[field]}


def counts(y,z):
    return Counter(tp=len(y&z),fp=len(z-y),fn=len(y-z))


def prf(c):
    den=2*c["tp"]+c["fp"]+c["fn"]
    return dict(tp=c["tp"],fp=c["fp"],fn=c["fn"],f1=round(2*c["tp"]/den,6) if den else None)


def matched(y,u,v):
    a,b,c=map(predicates,(y,u,v))
    shared=sorted(set(a)&set(b)&set(c))
    same={k:[roles(a[k]),roles(b[k]),roles(c[k])] for k in shared}
    return [(k,sets)for k,sets in same.items()]


def calculate(tag):
    p,lab=study.paths(tag)
    grades=ctx.read(study.file(tag,"配对评估"))["grades"]
    archive=ctx.read(study.file(tag,"逐片候选"))
    original=archive["baseline"]
    cases=archive["results"]
    expected={r["sample_id"]:r["reference"] for r in ctx.read(lab)["samples"]}
    group={m["id"]:m["family"]for m in ctx.read(p)["entries"]}
    by_clause={}
    total=Counter()
    errors=[]
    sames=Counter()
    for sid,rec in sorted(cases.items()):
        new=rec["stages"]["final"]
        same=matched(expected[sid],original[sid],new)
        total["shared"]+=len(same)
        previous=Counter()
        revised=Counter()
        for (kind,h),(ref,old,now) in same:
            previous.update(counts(ref,old))
            revised.update(counts(ref,now))
            total["old_complete"]+=int(old==ref)
            total["new_complete"]+=int(now==ref)
            if old==ref and now!=ref:
                errors.append(dict(sid=sid,focus=list(h),kind=kind,
                    missing=[list(r)for r in sorted(ref-now)],extra=[list(r)for r in sorted(now-ref)]))
        for label,stat in (("old",previous),("new",revised)):
            for k,v in stat.items():
                total[label+"_"+k]+=v
        for name in ("primary","dual"):
            if study.audit.bag({sid:new},"action")==study.audit.bag({sid:rec["stages"][name]},"action"):
                sames[name+"_same_action"]+=1
            if study.audit.bag({sid:new},"strict_mode")==study.audit.bag({sid:rec["stages"][name]},"strict_mode"):
                sames[name+"_same_strict"]+=1
        by_clause[sid]=dict(shared=len(same),before=prf(previous),after=prf(revised))
    leave={}
    for fid in sorted(set(group.values())):
        remaining=[sid for sid in group if group[sid]!=fid]
        row={}
        for metric in METRICS:
            f1={}
            for name in ("baseline","final"):
                c=Counter()
                for sid in remaining:
                    entry=grades["cases"][sid][name][metric]
                    c.update({k:entry[k] for k in ("tp","fp","fn")})
                f1[name]=prf(c)["f1"]
            row[metric]=dict(f1,delta=round(f1["final"]-f1["baseline"],6))
        leave[fid]=dict(removed=sorted(set(group)-set(remaining)),scores=row)
    result={k:prf(Counter({v:total[k+"_"+v]for v in ("tp","fp","fn")}))for k in ("old","new")}
    return dict(tag=tag,official=False,issued=0,description="首测后的诊断。只比较两版同时正确识别的参考动作上的角色，另逐族去除并重算。",
        shared=dict(anchors=total["shared"],old_complete=total["old_complete"],new_complete=total["new_complete"],
                    lost_full=errors,roles=result,per=by_clause),
        stages=dict(sames),leave_one_family_out=leave)


def generate(save=False):
    for tag in ("G","H"):
        x=calculate(tag)
        p=study.file(tag,"冻结后诊断")
        if save:
            ctx.freeze(p,x)
        ensure(sg.pack(x)==sg.pack(ctx.read(p)),"Changed diagnostics")
        y=x["shared"]
        print(tag,y["anchors"],y["old_complete"],y["new_complete"],y["roles"],x["stages"])
        rows=sorted((v["scores"]["action"]["delta"],v["removed"][0])for v in x["leave_one_family_out"].values())
        print("action leave one out",rows[0],rows[-1])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save",action="store_true")
    generate(parser.parse_args().save)

"""Report unseen W using the program locked before the first answer."""
from contextlib import closing
import caac_whole_transfer as w
import caac_whole_transfer_labels as labels
import caac_whole_cost as costs
import caac_whole_review as rv
import caac_whole_metrics as metrics
import caac_whole_decode as dec
import caac_whole_fuse as fu
import caac_whole_roles as typed
import caac_whole_structure as structure
from caac_whole_tasks import ctx, sg, ensure, ROOT

TRIAL = ROOT / "迁移验证首次结果.json"
SEALS = {
    w.JOURNAL: "a04bdd5190da5c1a34703cbda94e838fddd5fa60be9f2395b1ad91c338fb6de3",
    w.SECOND: "e11497eb348708f22cd7768bbc762c7b0e2211793dfe1ee14bf779ca3774e09f",
    w.STUDY: labels.STUDY, w.CONTEXT: labels.PACKETS,
    w.LABELS: "66e260064491717e2080c2ae90f82cd7e96384266ec469033a53f8358bde13de",
    w.LOCK: "456757f1310aeade02955303f6546777acee2efbf2ba01b1905e884a3a4f94cd",
    w.RAW: "b8dcd2a854699639b73866a511046cb1cb035e68d0d297ecb79ab394b47a848c",
    w.REVIEW: "81e9102ce4f1cd488c6ef64a5b818d28fc23f4c85dfaa870acf7e794c769e116",
}


def generate():
    for p, sha in SEALS.items():
        ensure(sg.file_sha(p) == sha, "Transfer artifact changed: " + p.name)
    previous, jobs, _, _, mapping = w.prepare(True)
    with closing(sg.readonly(w.JOURNAL)) as db:
        w.verify(db, previous, jobs, True)
        cost = costs.audit(db, previous + jobs, SEALS[w.JOURNAL])
        record = w.run.snapshot(db, jobs, w.REVIEW)
        ensure(record == ctx.read(w.SECOND), "Changed transfer review")
    cases, raw = ctx.read(w.CONTEXT), ctx.read(w.RAW)
    decoded = dec.build(cases, raw)
    votes = record["replies"]["inspect"]
    group = {s: x for s, x in votes.items() if "/" not in s}
    atomic = {s: x for s, x in votes.items() if "/" in s}
    first = rv.first_review(cases, raw, group, {s: {} for s in cases})
    second = rv.second_review(cases, atomic, mapping)
    report = dict(round1=first, round2=second, groups=rv.counts(first["votes"], "rule"),
                  acts=rv.counts(second["votes"], "act"))
    merged, final = {}, {}
    for sid, source in cases.items():
        base = fu.clause(source, decoded["runs"]["whole"][sid], decoded["runs"]["blind"][sid], [],
                         first["votes"][sid], second["votes"][sid])
        merged[sid], final[sid] = base, typed.retype(base)
    proposed = structure.process_all(cases, final, decoded["runs"]["whole"])
    ensure(ctx.read(w.LABELS) == labels.build(), "W prelabels changed")
    refs = metrics.reference(w.LABELS, SEALS[w.LABELS], cases)
    grades = metrics.score(refs, dict(whole=metrics.events(decoded, "whole"), blind=metrics.events(decoded, "blind"),
                                    merged={s: metrics.projection(x) for s,x in merged.items()},
                                    typed={s: metrics.projection(x) for s,x in final.items()},
                                    structured={s: metrics.projection(x) for s,x in proposed.items()}))
    return dict(program=labels.STUDY, sources=labels.PACKETS, predictions=decoded, checks=report, before=merged,
                typed=final, first=proposed, grades=grades, reference=SEALS[w.LABELS],
                approved=0, independent_files=True, reference_authority="assistant_only"), cost


if __name__ == "__main__":
    data, cost = generate()
    ctx.freeze(TRIAL, data)
    ctx.freeze(costs.REPORT, cost)
    print(sg.file_sha(TRIAL))
    metrics.short(data["grades"])
    print(data["checks"]["groups"], data["checks"]["acts"])
    print({k:v for k,v in cost.items() if k!="routes"})

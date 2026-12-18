"""Reconcile the final cumulative journal once. All snapshots overlap and must never be added."""
from collections import Counter, defaultdict
import re
import caac_whole_transfer as w
from caac_whole_tasks import ctx, sg, ensure, ROOT, SCALE, CAP, reserve

REPORT = ROOT / "全程调用核算.json"


def audit(db, jobs, digest):
    records = w.run.verified(db, jobs)
    paid, held = w.run.flash.totals(db)
    models, finishes, tokens, split = Counter(), Counter(), Counter(), defaultdict(Counter)
    times = []
    for job in jobs:
        row = db.execute("SELECT * FROM calls WHERE id=?", (job["id"],)).fetchone()
        receipt = records[job["id"]]
        u = receipt["usage"]
        sid, step = job["sid"], job["step"]
        group = (sid[0] if sid[0] in "VW" else "Q_U") + "/" + step + ("_atom" if "/" in sid else "")
        split[group].update(calls=1, spent=row["spent"], input=u["input"], output=u["output"], hits=u["hits"])
        models[u["model"]] += 1
        finishes[u["finish"]] += 1
        tokens.update({k: u[k] for k in ("input","output","hits")})
        bound = reserve(job)
        times += [(row["start"], bound), (row["start"] + row["elapsed"] + .001, row["spent"] - bound)]
        ensure(not re.search(r"sk-[A-Za-z0-9_-]{16,}", sg.pack([receipt, job, row["response_id"]])),
               "Credential-shaped string in artifact")
    live, peak = 0, 0
    for _, delta in sorted(times, key=lambda x:(x[0], -x[1])):
        live += delta
        peak = max(live, peak)
    ensure(live == paid == sum(x["spent"] for x in split.values()) and peak <= CAP and not held,
           "Budget overrun or duplicate request")
    return dict(calls=len(jobs), models=dict(models), routes=dict(split), paid=paid, held=held, scale=SCALE,
                inputs=tokens["input"], outputs=tokens["output"], hits=tokens["hits"], finish=dict(finishes),
                limit=CAP, estimated_peak=peak, ledger=digest, pricing_basis="project_rates_not_vendor_invoice")

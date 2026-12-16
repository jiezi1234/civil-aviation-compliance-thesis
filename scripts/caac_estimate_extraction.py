"""Size CAAC extraction offline. No network, credentials, database writes or budget changes."""
import argparse
from collections import Counter
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING
import json
import sqlite3

import caac_plan_inputs as planner
import caac_prompt_pilot as pilot

OUTPUT = pilot.KG / "09-百炼费用试算.json"
# Beijing, qwen-plus, non-thinking online chat, at most 128K input per request.
RATES = {"input": "0.8", "output": "2"}
MILLION = Decimal(1_000_000)
CASES = (
    ("D32.json", "06-分任务抽取提示词.json", ["direct"]),
    ("D21-v0.2.json", "06-分任务抽取提示词-v0.2.json", ["split", "enrich", "review"]),
)


def require(test, message):
    if not test:
        raise ValueError(message)


def observations():
    by_step = {}
    for name, template, expected in CASES:
        raw = (pilot.OUT / name).read_bytes()
        record = json.loads(raw)
        require(record["model"] == "qwen-plus" and
                record["prompt_sha256"] == pilot.sha((pilot.KG / template).read_bytes()),
                "Check archived prompt and model")
        require([r["step"] for r in record["rounds"]] == expected, "Unexpected step history")
        for r in record["rounds"]:
            use = r["usage"]
            require(use["finish"] == "stop" and all(use[k] > 0 for k in ["input", "output", "seconds"]),
                    "Incomplete call")
            by_step[r["step"]] = dict(source=name, sha256=pilot.sha(raw), **use)
    return by_step


def identity(job):
    return [(t["unit_id"], t["start"], t["end"], t["body_sha256"]) for t in job["targets"]]


def count_plan(jobs):
    routes = Counter(pilot.route(j) for j in jobs)
    ready, held = set(), set()
    for j in jobs:
        (held if j["review"] else ready).update(t["unit_id"] for t in j["targets"])
    d, s = routes["direct"], routes["split"]
    require(d + s + routes["hold"] == len(jobs), "Unknown route")
    return dict(articles=len(ready | held), windows=len(jobs), direct=d, split=s, hold=routes["hold"],
                partial_articles=len(held & ready), held_articles=len(held), ready_windows=d+s,
                fully_ready_articles=len(ready-held), normal_calls=d+2*s, max_content_calls=2*d+3*s)


def plans():
    if not __debug__:
        raise RuntimeError("Planner audit requires Python without -O")
    with closing(sqlite3.connect(planner.DB.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute("SELECT * FROM units ORDER BY doc_version_id, unit_id")]
    source = {r["unit_id"]: r for r in rows}
    require(len(source) == len(rows) and all(pilot.sha(r["body_text"].encode()) == r["body_sha256"]
                                             for r in rows), "Corpus changed")
    jobs = list(planner.plan(rows, planner.index(rows)))
    audited = planner.audit(rows, jobs, source)
    saved = json.loads((planner.OUT / "离线统计.json").read_bytes())["corpus"]
    # JSON serializes integer keys in batches_by_size as strings.
    audited["batches_by_size"] = {str(k): v for k, v in audited["batches_by_size"].items()}
    require(all(v == saved[k] for k, v in audited.items()), "Review updated plan")
    dev, _ = pilot.load_jobs()
    full = count_plan(jobs)
    require(full["held_articles"] == saved["flagged_articles"], "Review held articles")
    keys = {j["job_id"]: identity(j) for j in jobs}
    collisions = sum(j["job_id"] in keys and keys[j["job_id"]] != identity(j) for j in dev)
    return {"development": count_plan(dev), "corpus": full}, collisions


def cost(tokens):
    return sum(Decimal(RATES[k]) * Decimal(tokens[k]) for k in RATES) / MILLION


def forecast(plan, observed, review_pct, usage_factor=1, workers=4, utilization="0.8"):
    pct, factor, util = map(lambda x: Decimal(str(x)), (review_pct, usage_factor, utilization))
    require(all(x.is_finite() for x in (pct, factor, util)) and 0 <= pct <= 100 and factor > 0
            and 0 < util <= 1 and isinstance(workers, int) and workers >= 1, "Invalid scenario")
    reviews = int((plan["ready_windows"] * pct / 100).to_integral_value(rounding=ROUND_HALF_UP))
    calls = dict(direct=plan["direct"], split=plan["split"], enrich=plan["split"], review=reviews)
    # All split jobs reach enrich in this scenario. An early review may skip enrich in practice.
    tokens = {k: int((factor * sum(n * observed[s][k] for s, n in calls.items()))
                     .to_integral_value(rounding=ROUND_CEILING)) for k in RATES}
    seconds = sum(n * Decimal(str(observed[s]["seconds"])) for s, n in calls.items())
    return dict(review_pct=str(pct), usage_factor=str(factor), calls=sum(calls.values()), by_step=calls,
                tokens=tokens, estimated_yuan=str(cost(tokens)), workers=workers,
                assumed_utilization=str(util), hours_at_sample_latency=str(round(seconds/(3600*workers*util), 3)))


def report(pct, factor, workers):
    sizes, collisions = plans()
    observed = observations()
    result = dict(date="2026-12-16", model="qwen-plus", region="北京", enable_thinking=False,
                  prices_yuan_per_million=RATES, price_source="https://help.aliyun.com/zh/model-studio/qwen-plus",
                  scope="仅第一阶段可发单元。未扣缓存，无网络重试、补跑和跨条推理费用。每个步骤只取一次历史观测。",
                  job_id_collisions=collisions, plans=sizes, observations=observed, estimates={})
    for key, size in sizes.items():
        result["estimates"][key] = {
            "no_review": forecast(size, observed, 0),
            "example": forecast(size, observed, 20),
            "higher_usage": forecast(size, observed, 40, "1.5"),
            "review_all": forecast(size, observed, 100),
            "custom": forecast(size, observed, pct, factor, workers),
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review-pct", default="20", help="Percent of ready windows sent for one review")
    parser.add_argument("--usage-factor", default="1", help="Scale token counts only, not latency")
    parser.add_argument("--workers", default=8, type=int)
    parser.add_argument("--save", action="store_true", help="Regenerate the archived default scenarios")
    args = parser.parse_args()
    if args.save and (args.review_pct, args.usage_factor, args.workers) != ("20", "1", 8):
        parser.error("--save only writes the documented default scenarios")
    data = report(args.review_pct, args.usage_factor, args.workers)
    if args.save:
        OUTPUT.write_bytes((json.dumps(data, ensure_ascii=False, indent=2)+"\n").encode())
    for name, scenarios in data["estimates"].items():
        print(name, data["plans"][name])
        for label, row in scenarios.items():
            print(label, row["calls"], "calls", row["estimated_yuan"], "CNY",
                  row["hours_at_sample_latency"], "hours at", row["workers"], "workers")


if __name__ == "__main__":
    main()

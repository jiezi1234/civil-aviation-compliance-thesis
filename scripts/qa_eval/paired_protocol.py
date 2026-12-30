"""Frozen definitions for the second, paired development-set study. Standard library only."""
from .protocol import ARCHIVE, COUNTS, REPEAT, check, fingerprint, load, messages, sha

REPORT = ARCHIVE.parent / "15-第二轮独立评估"
COMMITS = {"before": "9600e999651a5e27d469f40e8b327f60278ba9d6",
           "after": "a6cc9e159e71cfd921dfd9f5d99582745d6a89dc"}
SEED = "caac-qa-paired-02-20261230"
PARTS = ("main1", "main2", "main3", "main4", "main5", "main6", "control", "repeat", "stress")
BUDGET = 845  # maximum model/embedding stages per arm (including checks for failed attempts)
SUPPORT = ("paired_protocol.py", "paired_run.py", "paired_lock.py", "run.py", "judge.py",
           "metrics.py", "protocol.py", "freeze.py", "link_regression.py", "scope_regression.py")


def design(cases, extra):
    """Shuffle first, then alternate which arm receives a block first. Controls never replace a main item."""
    check([c["id"] for c in cases] == [f"{g}{i:02d}" for g, count in COUNTS.items()
                                     for i in range(1, count+1)], "Unexpected primary strata")
    check([c["id"] for c in extra] == [f"K{i:02}" for i in range(1,17)], "Stress strata")
    main = {c["id"]: messages(c) for c in cases}
    controls = {"S"+c["id"][1:]: messages(c, True) for c in cases if c.get("standalone")}
    def mix(batch):
        return [{"key": k, "messages": batch[k]} for k in sorted(batch, key=lambda k: sha(SEED+k))]
    tasks = mix(main)
    parts = {f"main{p+1}": tasks[20*p:20*(p+1)] for p in range(6)}
    parts["control"] = mix(controls)
    parts["repeat"] = mix({"R"+k: main[k] for k in REPEAT})
    parts["stress"] = mix({c["id"]: messages(c) for c in extra})
    check([sum(len(t["messages"]) for t in batch) for batch in
           (tasks, parts["control"], parts["repeat"], parts["stress"])] == [142,14,20,16],
          "Session composition changed")
    return parts


def order():
    return [(arm,p) for i,p in enumerate(PARTS)
            for arm in (list(COMMITS) if i % 2 == 0 else list(COMMITS)[::-1])]


def check_lock(lock, parts):
    check(lock["commits"] == COMMITS and lock["budget"] == BUDGET and
          lock["parts"] == fingerprint(parts) and lock["order"] == [list(p) for p in order()],
          "Wrong pair design")
    check(set(parts) == set(PARTS), "Missing part")
    for group in parts.values():
        for t in group:
            check(set(t)=={"key","messages"} and 0 < len(t["messages"]) <= 2 and
                  all(isinstance(m,str) and 0<len(m)<=500 for m in t["messages"]),
                  "Unexpected data in blind payload")


def locked():
    data = {k: load(REPORT/(k+".json")) for k in ("cases","extra","isolation","freeze")}
    lock = data["freeze"]
    for key in ("cases","extra","isolation"):
        check(fingerprint(data[key]) == lock[key], "Modified "+key)
    check(sha((REPORT/"rubric.md").read_text("utf8")) == lock["rubric"], "Rubric drift")
    groups = design(data["cases"], data["extra"])
    check_lock(lock,groups)
    return data,groups

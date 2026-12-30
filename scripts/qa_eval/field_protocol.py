"""Preregistered third paired evaluation. No live-service import or gold data in a blind task."""

from .protocol import ARCHIVE, ROOT, check, fingerprint, load, sha

REPORT = ARCHIVE.parent / "19-无定位与多轮综合评估"
WORK = ROOT / ".dev/qa-independent-19"
FIXED = "84f6c294f47992e6174c070ec6932b3a894d3645e98d9d16d98544facf78a29c"
ARMS = ("before", "after")
MAIN = "NMLCTIDU"
PARTS = tuple(f"main{i}" for i in range(1, 7)) + ("B", "S", "R", "V", "G")
ORDER = [(a, p) for i, p in enumerate(PARTS) for a in (ARMS if i % 2 == 0 else ARMS[::-1])]
SUPPORT = (
    "field_protocol",
    "field_run",
    "field_lock",
    "field_score",
    "condition_audit",
    "comparison_score",
    "run",
    "protocol",
    "link_regression",
    "scope_regression",
    "paired_run",
    "judge",
    "paired_data",
    "paired_lock",
)


def fixed(directory=REPORT):
    obj = load(directory / "freeze.json")
    check(
        fingerprint(obj) == FIXED and sha((directory / "rubric.md").read_text("utf8")) == obj["rubric"],
        "Study protocol changed",
    )
    return obj


def experiment(cases, protocol):
    """Generate counterfactual sessions by removing only the interruption. Never reorder turns."""
    primary = {c["key"]: c["turns"] for c in cases if c["key"][0] in MAIN}
    check(
        len(primary) == 120
        and set(primary) == {f"{g}{i:02}" for g, n in protocol["main"].items() for i in range(1, n + 1)},
        "Main quota",
    )
    extras = {c["key"]: c["turns"] for c in cases if c["key"][0] in "VG"}
    check(
        len(cases) == 132
        and set(extras) == {f"{g}{i:02}" for g, n in (("V", 8), ("G", 4)) for i in range(1, n + 1)},
        "Extra quota",
    )
    clean = {
        "B" + k[1:]: [t for t in ts if t["kind"] != "social"] for k, ts in primary.items() if k[0] == "I"
    }
    single = {
        "S" + c["key"][1:]: [c["turns"][-1] | {"message": c["full"]}] for c in cases if c["key"][0] == "C"
    }

    def shuffle(keys):
        return sorted(keys, key=lambda k: sha(protocol["seed"] + k))

    repeat = {"R" + k: primary[k] for g in MAIN for k in shuffle(x for x in primary if x[0] == g)[:2]}
    plan = primary | clean | single | repeat | extras

    def blind(keys):
        return [{"key": k, "messages": [t["message"] for t in plan[k]]} for k in keys]

    tasks = shuffle(primary)
    parts = {f"main{i + 1}": blind(tasks[20 * i : 20 * i + 20]) for i in range(6)}
    for g in PARTS[6:]:
        parts[g] = blind(shuffle(k for k in plan if k[0] == g))
    check(len(plan) == 184 and sum(map(len, parts.values())) == 184, "Extra composition")
    return plan, parts


def instruments():
    from pathlib import Path
    import qa_eval

    def read(name):
        path = Path(__file__).with_name(name + ".py")
        if not path.is_file():
            path = Path(qa_eval.__file__).with_name(name + ".py")
        return sha(path.read_text("utf8"))

    return {name: read(name) for name in SUPPORT}

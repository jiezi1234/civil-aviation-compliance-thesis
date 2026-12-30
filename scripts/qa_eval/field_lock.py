"""Reproduce exposure exclusions and inspect every reference before either arm runs."""

from collections import Counter
from contextlib import closing
import io
import re
import subprocess
import tarfile
from pathlib import Path

import caac_holdout as ho
from caac_qa_reserve import near
from qa_dev.corpus import RESERVE
from .field_protocol import MAIN, ORDER, experiment, fixed, instruments
from .paired_lock import clean
from .protocol import ARCHIVE, ROOT, check, fingerprint, load, norm, now, save_new, sha

PREVIOUS = ARCHIVE.parent / "15-第二轮独立评估"
UID = re.compile(r"caac-[a-z]+-[\d_]+:[\w.-]+:[a-f0-9]+:U\d+")
FILES = re.compile(r"^scripts/((?:.*(?:qa|agent|dialogue|chat|caac_ask|session)).*)|^docs/思路总结/问答系统/")


def git(*args):
    return subprocess.check_output(["git", "-c", "core.quotepath=false", *args], cwd=ROOT)


def normalized(data):
    return data.decode("utf-8-sig").replace("\r\n", "\n")


def inventory():
    """Keep prior revisions of overwritten files, including tests and the earlier exposure inventory."""
    cfg = fixed()
    first, last = [cfg["commits"][a] for a in ("before", "after")]
    old = load(PREVIOUS / "prior.json")
    revs = [first] + git("rev-list", "--first-parent", "--reverse", first + ".." + last).decode().split()
    check(len(revs) == 4 and revs[-1] == last, "Unexpected comparison history")
    sources = {}
    for rev in revs:
        archive = git("archive", "--format=tar", rev, "--", "scripts", "docs/思路总结/问答系统")
        with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
            for member in tree:
                name = member.name
                if not (
                    member.isfile()
                    and FILES.search(name)
                    and Path(name).suffix in (".json", ".jsonl", ".py", ".html", ".md", ".js", ".cjs", ".txt")
                ):
                    continue
                text = normalized(tree.extractfile(member).read())
                digest = sha(text)
                if rev == first and name in old:
                    check(digest == old.pop(name), "Prior git record changed: " + name)
                sources.setdefault((name, digest), (rev, text))
    for name, digest in old.items():
        path = (ROOT / name).resolve()
        check(path.is_relative_to(ROOT), "Invalid inventory path")
        text = normalized(path.read_bytes())
        check(sha(text) == digest, "Unversioned source changed: " + name)
        sources[(name, digest)] = ("local", text)
    manifest = [dict(file=f, sha256=h, revision=r) for (f, h), (r, _) in sorted(sources.items())]
    return manifest, [txt for _, txt in sources.values()]


def exposure(rows):
    manifest, texts = inventory()
    earlier = "\n".join(texts)
    seen = set(UID.findall(earlier)) & rows.keys()
    old = "|".join(map(clean, texts))
    docs = {r["doc_version_id"]: r for r in rows.values()}
    sources = set(re.findall(r"caac-[a-z]+-[\d_]+", earlier))
    known = [
        r
        for r in docs.values()
        if r["title"] in earlier or r["source_id"] in sources or r["file_sha256"] in earlier
    ]
    families = {ho.family(r["title"]) for r in known}
    prior = load(ARCHIVE / "freeze.json")["isolation"]
    exposed = set(prior["excluded"]) | {
        k for k, r in docs.items() if any(near(ho.family(r["title"]), f) for f in families)
    }
    copies = {ho.article(rows[k]["body_text"]) for k in seen}
    pool = [u for u, r in rows.items() if u not in seen and ho.article(r["body_text"]) not in copies]
    reserve = load(RESERVE)
    check(
        len(reserve["entries"]) == 120 and fingerprint(reserve) == prior["protected"], "Reserved set changed"
    )
    numbers = dict(
        files=len(manifest),
        paths=len({x["file"] for x in manifest}),
        historical_units=len(seen),
        excluded_copies=len(rows) - len(seen) - len(pool),
        prior=fingerprint(manifest),
        historical_digest=fingerprint(sorted(seen)),
        protected=fingerprint(reserve),
        unseen_versions=sorted(set(docs) - exposed),
        candidate_count=len(pool),
        pool=fingerprint(sorted(pool)),
    )
    return manifest, numbers, sorted(pool), old


def development():
    import caac_source_graph as sg
    from qa_dev.cross_index import eligible

    cfg = fixed()
    with closing(sg.readonly()) as conn:
        rows, _ = eligible(conn)
    path = ROOT / "data/caac/qa-development-v1" / cfg["runtime"]["release_id"]
    check(
        len(rows) == cfg["runtime"]["clauses"]
        and sg.SNAPSHOT == cfg["articles"]
        and fingerprint(load(next(path.glob("caac-*.json")))) == cfg["index"],
        "Data release changed",
    )
    return rows


def audit(cases, rows):
    import caac_holdout as ho
    from .field_protocol import ARMS

    cfg = fixed()
    for arm in ARMS:
        rev = cfg["commits"][arm]
        check(
            git("rev-parse", rev + ":scripts/qa_dev").decode().strip() == cfg["tree"][arm],
            "Serving tree changed",
        )
    manifest, info, pool, old = exposure(rows)
    pool = set(pool)
    labels = {clean(r["title"]) for r in rows.values()}
    plan, parts = experiment(cases, cfg)
    prompts = []
    owner = {}
    owners = {}
    bodies = {}
    kinds = Counter()
    held = load(RESERVE)["entries"]
    blocked = {
        f: {x[f] for x in held}
        for f in ("body_sha256", "file_sha256", "source_id", "doc_version_id", "unit_id")
    }
    families = {x["family_sha256"] for x in held}
    for c in cases:
        key = c["key"]
        g = key[0]
        ts = c["turns"]
        check(ts and len(ts) <= 5, key)
        if g == "I":
            check(
                [t["kind"] for t in ts]
                in [
                    [("ask" if int(key[1:]) <= 8 else "answer")] + ["social"] * n + ["answer"] for n in (1, 2)
                ],
                key,
            )
        if g == "C":
            check([t["kind"] for t in ts] == ["ask", "answer"] and c["full"], key)
        if g == "T":
            check(len(ts) >= 3 and all(t["kind"] == "answer" for t in ts), key)
        if g == "D":
            check(ts[0]["kind"] == "social" and (ts[-1]["kind"] == "answer") == (int(key[1:]) > 8), key)
        if g in MAIN:
            kinds.update(t["kind"] for t in ts)
            prompts.extend([t["message"] for t in ts if t["kind"] != "social"][:1])
            if g == "C":
                prompts.append(c["full"])
        for t in ts:
            check(
                t["message"].strip()
                and t["want"].strip()
                and bool(t["goal"]) == (t["kind"] not in ("social", "version")),
                key,
            )
            for goal in t["goal"]:
                u = goal["unit"]
                row = rows[u]
                check(u in goal["accepted"] and sha(row["body_text"]) == row["body_sha256"], u)
                if t["kind"] in ("answer", "partial"):
                    check(
                        goal["anchors"]
                        and all(a and norm(a) in norm(row["body_text"]) for a in goal["anchors"]),
                        key,
                    )
                if g in MAIN:
                    check(
                        owner.setdefault(u, key) == key
                        and bodies.setdefault(ho.article(row["body_text"]), key) == key,
                        "Reused source " + key,
                    )
                for v in goal["accepted"]:
                    r = rows[v]
                    check(
                        ho.article(r["body_text"]) == ho.article(row["body_text"])
                        and ho.family(r["title"]) == ho.family(row["title"]),
                        v,
                    )
                    check(
                        not any(r[f] in bad for f, bad in blocked.items())
                        and ho.digest(ho.family(r["title"])) not in families,
                        v,
                    )
                    if g not in MAIN:
                        continue
                    if v not in owners:
                        check(
                            v in pool and clean(r["body_text"])[len(clean(r["label"])) :] not in old,
                            "Exposed " + v,
                        )
                    check(owners.setdefault(v, key) == key, v)
    check(len(set(map(clean, prompts))) == len(prompts), "Duplicate stem")
    for s in prompts:
        check(clean(s) not in old, "Previously visible stem: " + s)
    for k, ts in plan.items():
        if k[0] not in "VG":
            for t in ts:
                s = t["message"]
                check(
                    not re.search(r"《|》|第[\d.一二三四五六七八九十百零〇]+条|CCAR|AP-", s, re.I)
                    and not any(title and title in clean(s) for title in labels),
                    "Explicit locator: " + s,
                )
    check(kinds == {"ask": 20, "social": 52, "answer": 152, "partial": 4, "unknown": 4}, "Main turn quota")
    extra = {
        c["key"]: [x["unit"] for t in c["turns"] for x in t["goal"] if x["unit"] not in pool]
        for c in cases
        if c["key"][0] in "VG"
    }
    info.update(
        rows=fingerprint(rows),
        targets=len(owner),
        accepted=len(owners),
        turns=dict(kinds),
        extra_seen=extra,
        stems=len(prompts),
        versions=len({rows[u]["doc_version_id"] for u in owner}),
        families=len({ho.family(rows[u]["title"]) for u in owner}),
        sections=dict(Counter(rows[u]["section"] for u in owner)),
        repeats=[t["key"] for t in parts["R"]],
        messages={p: sum(len(t["messages"]) for t in tasks) for p, tasks in parts.items()},
    )
    return manifest, info, parts


def prepare(path, rows):
    """Pre-register locally. For submission copy only freeze, rubric, lock, instruments and blind.json."""
    cases = load(path / "cases.json")
    manifest, info, parts = audit(cases, rows)
    base = dict(
        freeze=fingerprint(fixed()),
        cases=fingerprint(cases),
        inventory=fingerprint(manifest),
        isolation=fingerprint(info),
        blind=fingerprint(parts),
        order=[list(t) for t in ORDER],
        instruments=instruments(),
        registered=now(),
    )
    for name, value in (("prior", manifest), ("isolation", info), ("blind", parts), ("lock", base)):
        save_new(path / (name + ".json"), value)
    return fingerprint(base)

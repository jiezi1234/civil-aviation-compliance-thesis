"""Exhaustively check document addresses against the admitted, versioned clause index."""

from collections import Counter
from types import SimpleNamespace

from qa_dev import documents, local_lookup
from qa_dev.cross_index import article, normalized
from qa_eval.protocol import check, fingerprint


def scan(rows):
    base = SimpleNamespace(rows=rows, addresses={})
    directory = base.directory = documents.Directory(base)
    numbers = {}
    for uid, row in rows.items():
        key = (normalized(row["title"]), article(row["label"]))
        numbers.setdefault(key, []).append(uid)
    stats = Counter(
        rows=len(rows),
        addresses=len(numbers),
        titles=len({t for t, _ in numbers}),
        carriers=len({r["doc_version_id"] for r in rows.values()}),
        sources=len({r["source_id"] for r in rows.values()}),
        publications=len(directory.publications),
        codes=len(directory.codes),
    )
    check(all(p.meta["listed"] for p in directory.publications), "Publication dates not verified")
    exceptions = {}
    for (title, number), ids in sorted(numbers.items()):
        question = f"《{title}》{number}原文"
        plain = "请查" + title + number + "原文"
        result = directory.locate(question)
        check(directory.locate(plain) == result, "Unquoted title mismatch: " + plain)
        check(local_lookup.original_request(plain, base), "Original misrouted: " + plain)
        label = "multiple" if len(ids) > 1 else "single"
        if result.pending:
            prompt = result.pending
            check(prompt["slot"] == "version" and not result.uids, "Unexpected ambiguity: " + question)
            pubs = prompt["publications"]
            check(len({p["source"] for p in pubs}) == len(pubs) >= 2, "Ambiguous source keys")
            expected = {rows[i]["source_id"]: i for i in ids}
            check(set(expected) <= {p["source"] for p in pubs}, "Missing option")
            for meta in pubs:
                address = "《" + meta["title"] + "》" + number + "原文"
                follow = directory.locate(address, meta["source"])
                target = expected.get(meta["source"])
                # An undated base title can have a separate dated amendment with the same number.
                if not target and meta["title"] != title:
                    target = next(iter(numbers.get((meta["title"], number), [])), None)
                if not target:
                    check(
                        not follow.uids and follow.state == "empty",
                        "Missing label fell back to another edition",
                    )
                    stats["absent_label_blocked"] += 1
                    continue
                check(follow.uids == [target], "Publication choice returned a different clause")
                stats["choice_verified"] += 1
                if meta["code"]:
                    coded = directory.locate("《" + meta["title"] + "》（" + meta["code"] + "）" + number)
                    check(coded.uids == [target], "Wrong code constraint")
                    stats["coded_choice"] += 1
            stats[label + "_version"] += 1
        elif result.state == "conflicting_sources":
            check(
                set(result.variants) == set(ids) and len(ids) > 1 and not result.uids,
                "Incomplete text disagreement",
            )
            stats[label + "_conflict"] += 1
            exceptions[title + number] = sorted(ids)
        else:
            check(len(result.uids) == 1 and result.uids[0] in ids, "Unbound answer: " + question)
            stats[label + "_direct"] += 1
            if len(ids) > 1:
                check(len({documents.same_text(rows[u]) for u in ids}) == 1, "Distinct texts merged")
                check(
                    len({(rows[u]["catalog_code"], directory.units[u].meta["listed"]) for u in ids}) == 1,
                    "Different publications silently merged",
                )
    for code, pubs in directory.codes.items():
        check(len(pubs) == 1, "Expected a unique catalog code")
        for number, ids in pubs[0].labels.items():
            result = directory.locate(code.lower() + " " + number + "原文")
            if number in pubs[0].conflicts:
                check(result.state == "conflicting_sources", "Code erased a conflict")
            else:
                check(len(result.uids) == 1 and result.uids[0] in ids, "Code-only match failed")
            stats["code_address"] += 1
    return dict(
        stats=dict(stats),
        conflicts=exceptions,
        admitted=fingerprint(
            sorted([u, r["body_sha256"], r["file_sha256"], r["doc_version_id"]] for u, r in rows.items())
        ),
        catalog=documents.CATALOG,
    )

"""Post-study input substitution at the clarification router only. No retrieval or model calls."""
from .protocol import check, fingerprint
from .scope_regression import source_hashes


def probe(cases, runs, lock):
    from qa_dev.clarification import resolve
    from qa_dev.facts import Turn
    from qa_dev.routing import decide

    version = fingerprint(source_hashes())
    check(version == lock["runtime"]["after"], "Run input probes with the frozen newer service")
    observations = {}
    for k, c in cases.items():
        if not k.startswith("D") and k not in {"C02", "C06"}:
            continue
        first, second = runs["after"][k]
        pending = first["clarification"]
        context = dict(root=c["question"], topic="query", facts={}, basis={}, refs=[],
                       pending=[], clarification=pending)
        if k.startswith("D"):
            replacement = "《"+c["sources"][0]["title"]+"》"
        else:
            replacement = {"C02":"辖区内", "C06":"未对机场运行安全造成影响"}[k]
            check(replacement in pending["options"], "Missing literal branch")

        def route(message):
            result = decide(context, Turn(revision=1, message=message))
            reply = resolve(pending, message)
            return dict(message=message, route=result.kind, refinement=list(result.refinement or []),
                        interpretation=list(reply or []))

        trial = route(c["reply"])
        check(trial["route"]==second["action"], "Minimal replay did not reproduce the observed route")
        observations[k] = dict(observed=trial, replacement=route(replacement), slot=pending["slot"],
                               second=fingerprint(second))
    return dict(runtime=version, trials=observations, level="routing_only")


def audit(probes, cases, runs, lock):
    check(probes["level"]=="routing_only" and probes["runtime"]==lock["runtime"]["after"],
          "Wrong probe snapshot")
    trials = probes["trials"]
    docs = sorted(k for k in cases if k.startswith("D"))
    check(set(trials)==set(docs+["C02", "C06"]), "Unexpected probe set")
    for k, t in trials.items():
        first, second = runs["after"][k]
        raw, alt = t["observed"], t["replacement"]
        check(t["second"]==fingerprint(second) and second["action"]==raw["route"]
              and cases[k]["reply"]==raw["message"] and first["clarification"]["slot"]==t["slot"],
              "Invalid routing control")
        if k.startswith("D"):
            check(alt["message"]=="《"+cases[k]["sources"][0]["title"]+"》", "Changed document")
        else:
            check(alt["message"] in first["clarification"]["options"], "Not a displayed option")
    return dict(n=len(docs), **{key: [k for k in docs if trials[k][key]["refinement"][:1]==["refine"]]
                               for key in ("observed", "replacement")})

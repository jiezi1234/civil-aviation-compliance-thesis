"""Read-only supplement for later panels. Never used in G inference or first-run scoring."""
import argparse
from collections import defaultdict
from pathlib import Path
import re

import caac_general_sample as sample
from caac_general_lock import ROOT, ensure, ctx, sg

REGISTER = ROOT / "09-已接触文件与上下文.json"


def generate():
    _, corpus, _ = sample.src.collect()
    sources = ctx.read(sample.src.INDEX)["items"]
    picked = ctx.read(sample.BLOCK)
    entries = ctx.read(sample.PANEL)["entries"]
    packets = ctx.read(sample.PACKETS)
    exact = defaultdict(set)
    files = {}
    for key, doc in sorted(sources.items()):
        if doc.get("unavailable"):
            continue
        files[key] = dict(sha=doc["sha"], urls=sorted({doc["page"], doc["url"]}),
                          titles=sorted({doc["listed"], doc["name"]}),
                          normalized=sorted({sample.family(doc["listed"]), sample.family(doc["name"])}),
                          screened=picked["carriers"][key], cluster=picked["clusters"].get(key),
                          selected=picked["selected"].get(key))
        for row in corpus.get(key, ()):
            text = sample.article(row["body_text"])
            if text:
                exact[sg.digest(text)].add(key)
    seen = []
    for entry in entries:
        sid, key = entry["id"], entry["source"]
        case = packets[sid]
        ensure(files[key]["selected"] == sid and files[key]["sha"] == entry["file_sha"], "Source mismatch")
        for name, unit in {"T": case["T"], **case["context"]}.items():
            digest = sg.digest(sample.article(unit["span"][2]))
            ensure(key in exact[digest] and files[key]["sha"] == unit["file_sha256"], "Exposed evidence mismatch")
            seen.append(dict(sample=sid, slot=name, source=key, unit=unit["unit_id"],
                             body=unit["body_sha256"], normalized=digest))
    ensure(set(packets) == {e["id"] for e in entries}, "Missing selected file")
    return dict(status="posthoc_exposure_only", inputs={p.name: sg.file_sha(p) for p in
                (sample.src.INDEX, sample.BLOCK, sample.PANEL, sample.PACKETS)},
                files=files, packet_units=seen, parsed=sum(map(len, corpus.values())),
                exact_articles={k: sorted(v) for k, v in sorted(exact.items())})


class Exposure:
    """Flag source, version, exact parsed text or rephrased packet reuse in later experiments."""

    def __init__(self, register):
        self.register = register
        self.by_sha, self.by_url = defaultdict(set), defaultdict(set)
        self.names = []
        for key, f in register["files"].items():
            self.by_sha[f["sha"]].add(key)
            for u in f["urls"]:
                self.by_url[u].add(key)
            self.names.extend((key, name) for name in f["normalized"] if name)
        self.exposed = []
        packets = ctx.read(sample.PACKETS)
        for x in register["packet_units"]:
            c = packets[x["sample"]]
            unit = c["T"] if x["slot"] == "T" else c["context"][x["slot"]]
            text = sample.article(unit["span"][2])
            ensure(sg.digest(text) == x["normalized"], "Packet evidence changed")
            self.exposed.append((x["source"], text))

    def conflicts(self, sha, urls, titles, texts):
        evidence = defaultdict(set)
        ensure(re.fullmatch("[0-9a-f]{64}", sha) and urls and all(urls) and titles and all(titles)
               and texts and all(texts), "Missing document identity or text")
        if self.by_sha.get(sha):
            evidence["file"].update(self.by_sha[sha])
        for url in urls:
            if self.by_url.get(url):
                evidence["url"].update(self.by_url[url])
        for title in titles:
            name = sample.family(title)
            ensure(name, "Missing normalized title")
            for key, original in self.names:
                if sample.similar(name, original):
                    evidence["title"].add(key)
        for slot, value in texts.items():
            text = sample.article(value)
            ensure(text, "Empty normalized passage")
            exact = self.register["exact_articles"].get(sg.digest(text))
            if exact:
                evidence[slot + "_exact"].update(exact)
            for key, prior in self.exposed:
                if sample.similar(text, prior):
                    evidence[slot + "_seen"].add(key)
        return {k: sorted(v) for k, v in sorted(evidence.items())}

    def screen(self, panel, packets):
        entries = panel["entries"]
        ensure(len(entries) == len(packets) > 0 and set(packets) == {x["id"] for x in entries},
               "Expected one evidence packet per entry")
        alerts = {}
        for x in entries:
            sid = x["id"]
            c = packets[sid]
            ensure(set(c["context"]) == set(x["context"]) and "T" not in c["context"], "Context inventory")
            texts, names, urls = {}, {x["title"]}, {x["page"], x["url"]}
            for slot, unit in {"T": c["T"], **c["context"]}.items():
                text = unit["span"][2]
                ensure(unit["file_sha256"] == x["file_sha"] and unit["body_sha256"] == sg.digest(text),
                       "Invalid source hash")
                names.add(unit["title"])
                urls.add(unit["url"])
                texts[slot] = text
            hit = self.conflicts(x["file_sha"], urls, names, texts)
            if hit:
                alerts[sid] = hit
        return alerts


def verify():
    data = generate()
    ensure(data == ctx.read(REGISTER), "Exposure register changed")
    guard = Exposure(data)
    alerts = guard.screen(ctx.read(sample.PANEL), ctx.read(sample.PACKETS))
    ensure(len(alerts) == 30 and all({"file", "title", "url", "T_exact", "T_seen"} <= set(x)
                                    for x in alerts.values()), "An original would pass as fresh")
    ensure(sum(k.endswith("_seen") for x in alerts.values() for k in x) == len(data["packet_units"]),
           "Unscreened target or context")
    # A source renamed and re-encoded under a different URL must still be detected through context.
    other = ("f" * 64, {"https://example.invalid/inert"}, {"完全无关的隔离测试载体"})
    target = {"T": "隔离自测用句甲乙丙丁戊己庚辛壬癸，校正新旧识别误差。"}
    ensure(not guard.conflicts(*other, target), "Spurious match for an unrelated test")
    old = ctx.read(sample.PACKETS)["G01"]["T"]["span"][2]
    ensure("X1_seen" in guard.conflicts(*other, dict(target, X1=old + "补充。")), "Near copy escaped")
    return dict(screened=len(data["files"]), originals=len(guard.by_sha), parsed=data["parsed"],
                units=len(data["packet_units"]), blocked=len(alerts))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--panel", type=Path)
    cli.add_argument("--packets", type=Path)
    cli.add_argument("--register", action="store_true")
    args = cli.parse_args()
    if bool(args.panel) != bool(args.packets) or (args.panel and args.register):
        cli.error("Use a panel and packets together or just --register")
    if args.register:
        ctx.freeze(REGISTER, generate())
    summary = verify()
    if args.panel:
        hits = Exposure(ctx.read(REGISTER)).screen(ctx.read(args.panel), ctx.read(args.packets))
        print(sg.pack(dict(scope="G_exposure_only", conflicts=hits)))
        raise SystemExit(1 if hits else 0)
    print(summary)

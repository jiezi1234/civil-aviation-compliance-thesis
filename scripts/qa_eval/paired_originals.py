"""Resolve page-text alignment differences separately from the recorded answer grades."""
from collections import Counter
from difflib import SequenceMatcher
import re

from .originals import page_text, read_rows
from .protocol import check, norm, sha

HEADER = re.compile(r"[-—]?\d+[-—]?|AC-25-AA-2023-03-\d+-|\(CCAR-73\)\d+|"
                    r"涡轮发动机飞机燃油排泄和排气排出物规定\(民航总局令第108号\)CCAR—34—\d+—|"
                    r"交通运输部规章交通运输部发布-\d+-")


def differences(body, text):
    a, b = norm(body), norm(text)
    seq = SequenceMatcher(None, a, b, autojunk=False)
    return [(i, a[i:j], b[k:l]) for op,i,j,k,l in seq.get_opcodes()
            if op!="equal" and not (i==j and i in (0,len(a)))]


def align(rows, pages, cases):
    raw = read_rows({u for u,p in pages.items() if p["body_match"]!="normalized"})
    notes = {}
    for u,r in sorted(raw.items()):
        text = page_text(r)
        record = dict(page_text=sha(norm(text)), body=rows[u]["body_sha256"])
        if u==cases["D04"]["sources"][0]["unit_id"]:
            # The font map gives unrelated glyphs. This is a separate visual reading, not an OCR match.
            check(r["page_start"]==4 and r["label"]=="第七条", "Wrong page")
            notes[u]=record|dict(kind="font", note="已看第 4 页图像。基本技能 80 分（含）以上，岗位工作能力各项均为良（含）以上。文字层乱码。")
            continue
        headers = []
        commas = []
        for i,a,b in differences(r["body_text"],text):
            if a=="," and b=="9":
                commas.append(i)
            elif not a and HEADER.fullmatch(b):
                headers.append([i,b])
            else:
                raise ValueError("Unresolved original-file difference at "+u)
        check(headers or commas, "Empty discrepancy")
        note="已按页面图像核对，文字层的 9 对应逗号。" if commas else ""
        if headers:
            note+="跨页的页眉或页码中断连续匹配。"
        notes[u] = record|dict(kind="comma" if commas else "header", note=note,
                              headers=headers, commas=commas)
    return notes


def audit(rows, pages, cases, notes):
    check(notes.keys()=={u for u,p in pages.items() if p["body_match"]!="normalized"},
          "Page discrepancies need individual notes")
    for u,n in notes.items():
        check(n["body"]==rows[u]["body_sha256"] and n["note"] and len(n["page_text"])==64,
              "Missing page provenance")
        if n["kind"]=="font":
            check(u==cases["D04"]["sources"][0]["unit_id"],"Unknown font issue")
        else:
            body=norm(rows[u]["body_text"])
            check(all(body[i]=="," for i in n["commas"]) and
                  all(0<i<len(body) and HEADER.fullmatch(v) for i,v in n["headers"]),
                  "Unresolved symbols")
    return dict(total=len(pages), continuous=len(pages)-len(notes),
                partial=dict(Counter(n["kind"] for n in notes.values())),
                commas=sum(len(n.get("commas",[])) for n in notes.values()),
                focus=dict(Counter(e["match"] for p in pages.values() for e in p["excerpts"])))

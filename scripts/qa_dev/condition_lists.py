"""Keep each numbered cause with the statement governing its own list."""

from dataclasses import dataclass
import re

from . import answer, scope
from .condition_evidence import Branch, build, case_text, direct_label

HEAD = re.compile(
    r"(?:\([一二三四五六七八九十a-z0-9]+\))?(?:当|在)?(?:有|发生|出现|属于|遇到)?"
    r"下列(?:情况|情形|条件)之一(?:时|的)?,([^:；;。]{2,48}):$"
)
ENTRY = re.compile(r"([1-9])[.、](.+?)[。;]?$")


@dataclass(frozen=True)
class Group:
    effect: str
    start: int
    end: int
    items: list


def groups(row):
    """The heading and all child spans must be reachable under a single read."""
    if row.get("selection_ranges"):
        return []
    body = row["span"][2]
    lines = list(re.finditer(r"[^\n。]+。?", body))
    result = []
    for i, line in enumerate(lines):
        heading = HEAD.fullmatch(scope.compact(line[0]))
        if not heading:
            continue
        items = []
        for child in lines[i + 1 :]:
            item = ENTRY.fullmatch(scope.compact(child[0]))
            if not item:
                break
            if int(item[1]) != len(items) + 1 or not direct_label(item[2], listed=True):
                return []
            items.append(Branch(row, item[2], heading[1], line.start(), child.end()))
        if not items:
            return []
        result.append(Group(heading[1], line.start(), items[-1].end, items))
    if not 2 <= len(result) <= 3 or len({g.effect for g in result}) != len(result):
        return []
    return result


def discover(q, row):
    """Expose all causes, never choose three examples from a longer closed list."""
    if not re.search("还是|哪种|哪一|哪个|如何办理|该办|什么手续", q):
        return None
    lists = groups(row)
    if not lists or not all(len(scope.shared(q, g.effect)) >= 2 for g in lists):
        return None
    items = [item for g in lists for item in g.items]
    if len(items) > 6 or sum(len(b.condition) for b in items) > 108:
        return None
    return build(q, "event", items, reason="enumerated", lead="这次具体发生了哪种情况？")


def include_groups(question, sources, citations):
    """Complete an explicit comparison only inside the already cited article.

    The model must have cited both governing statements. Expansion stops at
    the last consecutive child and cannot grant access to another article.
    """
    if len(citations) != 1 or not re.search("分别|各自|逐项|列出|列举|全部", question):
        return citations
    citation = citations[0]
    row = sources[citation["ref"]]
    lists = groups(row)
    q = case_text(question)
    if (
        not lists
        or citation["end"] >= lists[-1].end
        or not all(
            citation["start"] <= g.start < citation["end"] and len(scope.shared(q, g.effect)) >= 2
            for g in lists
        )
    ):
        return citations
    raw = row["span"][2]
    if answer.digest(raw) != row["body_sha256"] or raw != citation["text"]:
        return citations
    end = lists[-1].end
    return [citation | dict(end=end, focus=raw[citation["start"] : end])]

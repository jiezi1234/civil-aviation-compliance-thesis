"""Conservative, original-offset boundaries for explicitly numbered subclauses."""
import re

import caac_quality as quality
from .cross_citations import (ARTICLE, LETTER_SCOPE, MARKER, NUM_ITEM, PAREN,
                              CN, DIGITS, normalized)


def number(label):
    return quality.number("第"+normalized(label)+"条")


def item_markers(text):
    # A wrapped reference such as “第（三）、\n（四）项” is not a new list item.
    return [m for m in MARKER.finditer(text)
            if not text[:m.start()].rstrip().endswith(("、","至","第","和","及","或者","或","与"))
            and not re.match(r"\s*[款项目](?:规定|所|的|要求)", text[m.end():])]


def _bounds(text, markers, position, cap):
    start = markers[position].start()
    end = markers[position+1].start() if position+1<len(markers) else cap
    # An unnumbered paragraph following a complete sentence cannot safely be
    # treated as part of the final item merely because no next marker exists.
    boundary = re.search(r"[。！？][ \t　]*\n(?=[ \t　]*[^（(\s])",text[start:end])
    return start, start+boundary.end() if boundary else end


def _letter_range(spec, text):
    wanted = normalized(spec[1])
    markers = item_markers(text)
    head = ARTICLE.match(text.lstrip())
    # Some sources join the heading and first (a) on one line. Require a
    # following (b) and do not reinterpret an inline reference as a heading.
    if head:
        stop = len(text)-len(text.lstrip())+head.end()
        first = re.compile(r"([（(]\s*[aａ]\s*[）)])").search(text,stop,stop+60)
        if (first and "\n" not in text[stop:first.start()]
                and not re.search(r"[第。；、]|[（(]",text[stop:first.start()])
                and any(normalized(m[1])=="(b)" for m in markers)):
            markers.insert(0,first)
    letters = [m for pos,m in enumerate(markers) if re.fullmatch(r"\([a-zA-Z]\)",normalized(m[1]))
               and not (normalized(m[1])=="(i)" and pos+1<len(markers)
                        and normalized(markers[pos+1][1])=="(ii)")]
    names = [normalized(m[1])[1:-1] for m in letters]
    if names.count(wanted)!=1 or not names or names[0].lower()!="a":
        return []
    i = names.index(wanted)
    # An out-of-order (i) may be a Roman numeral nested inside a numbered item.
    # Avoid crossing it, and never use the ambiguous marker itself as a parent.
    if any(ord(b)!=ord(a)+1 for a,b in zip(names[:i],names[1:i+1])):
        return []
    start,end = _bounds(text,letters,i,len(text))
    if not (spec[2] or spec[3]):
        return [(start,end)]
    children = [m for m in markers if start<m.start()<end and normalized(m[1])[1:-1].isdecimal()]
    indexes = [int(normalized(m[1])[1:-1]) for m in children]
    n = int(normalized(spec[2] or spec[3]))
    if indexes.count(n)!=1:
        return []
    return [_bounds(text,children,indexes.index(n),end)]


# Ranges, unnumbered 款 and complex combinations remain visible on the link.
# Only an unambiguous list of explicit item numbers may authorize another hop.
PART = rf"(?:第?(?:{PAREN})|第(?:{CN}|{DIGITS}))"
ITEMS = re.compile(rf"{PART}(?:(?:项)?(?:、|,|或者|或|及|和|与){PART})*项")


def item_scopes(qualifier, text):
    if not qualifier:
        return []
    if letter := LETTER_SCOPE.fullmatch(qualifier.strip()):
        return _letter_range(letter,text)
    spec = normalized(qualifier)
    single = NUM_ITEM.fullmatch(spec)
    if single:
        wanted = {number(single[1] or single[2])}
    elif ITEMS.fullmatch(spec):
        wanted = {number(re.sub(r"[第()]","",part)) for part in re.findall(PART,spec)}
    else:
        return []
    if not wanted or None in wanted:
        return []
    markers = item_markers(text)
    # A numeric child of a lettered paragraph needs its parent address too.
    if any(re.fullmatch(r"\([A-Za-z]+\)",normalized(m[1])) for m in markers):
        return []
    labels = [number(normalized(m[1])[1:-1]) for m in markers]
    if any(labels.count(k)!=1 for k in wanted):
        return []
    return [_bounds(text,markers,i,len(text)) for i,k in enumerate(labels) if k in wanted]


def introduction(text,ranges):
    """Return only the numbered list's own colon-terminated lead, never a sibling item."""
    if not ranges:
        return ""
    first,last = min(a for a,b in ranges),max(b for a,b in ranges)
    marks = item_markers(text)
    if first not in {m.start() for m in marks}:
        return ""
    start = 0
    # A digit at depth two requires a unique lettered parent. Its heading may
    # be inline with the article label. Never infer a subject from a prior item.
    if re.match(r"\s*[（(]\s*[0-9０-９]",text[first:]):
        options = {normalized(m[1]) for m in marks if m.start()<first
                   and re.fullmatch(r"\([a-zA-Z]\)",normalized(m[1]))}
        if re.search(r"[（(]\s*[aａ]\s*[）)]",text[:90]):
            options.add("(a)")
        parents = {(a,b) for label in options for a,b in item_scopes(label,text) if a<first and last<=b}
        if len(parents)!=1:
            return ""
        start = next(iter(parents))[0]
    child = next((m for m in marks if start<m.start()<=first),None)
    if not child or normalized(child[1]) not in {"(一)","(1)","(a)"}:
        return ""
    lead = text[start:child.start()].strip()
    if (not lead.endswith(("：",":")) or len(lead)>360 or re.search(r"[。；！？;!?]",lead)
            or lead.count("\n")>2 or text.count(lead)!=1):
        return ""
    return lead

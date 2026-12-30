"""Budgeted simple-path traversal over the persisted clause relationships."""
from collections import defaultdict
from dataclasses import dataclass, field
import re
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from .cross_citations import DECIMAL, LABEL, NUMBER, PAREN, SINGLE, EXTENSION
from .cross_index import KINDS, allows_next, article, normalized
from .cross_scope import item_scopes
from .cross_store import GraphReader, LimitReached
from .answer import FACT_NAMES

MAX_STATES = 1024
# Gazette titles often include the title of the amended instrument in nested book marks.
INNER = re.compile(rf"(第\s*{DECIMAL})((?:\s*{PAREN}){{1,3}})\s*条")
ADDRESS = re.compile(rf"《((?:[^《》\n]|《[^《》\n]+》)+)》\s*({LABEL})")
REMAINDER = re.compile(rf"\s*(?:(?:第\s*)?(?:[（(]|{NUMBER}\s*[款项目、])|"
                       rf"(?:、|至|或(?:者)?|和|以及|与|及)\s*(?:第\s*)?(?:[（(]|{NUMBER}(?!\s*条)[款项目]))")


class PathRequest(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    start: str = Field(min_length=2,max_length=220)
    end: str | None = Field(default=None,min_length=2,max_length=220)
    focus: str = Field(default="",max_length=100)
    hops: int = Field(default=2, ge=1,le=3,strict=True)
    exact: StrictBool = True
    list_all: StrictBool = False
    offset: int = Field(default=0,ge=0,lt=MAX_STATES,strict=True)
    max_paths: int = Field(default=5,ge=1,le=10,strict=True)
    option: int = Field(default=1,ge=1,le=10,strict=True)
    relations: list[str] = Field(default_factory=lambda:list(KINDS),min_length=1,max_length=3)
    facts: dict[str,StrictBool] = Field(default_factory=dict)
    timeout_ms: int = Field(default=4000,ge=100,le=5000,strict=True)

    @field_validator("relations")
    @classmethod
    def allowed(cls, v):
        if set(v)-set(KINDS) or len(set(v))!=len(v):
            raise ValueError("Unknown or repeated relation")
        return v

    @field_validator("facts")
    @classmethod
    def known(cls,v):
        if set(v)-(FACT_NAMES.keys()-{"scope_mismatch"}):
            raise ValueError("Unexpected condition")
        return v

    @model_validator(mode="after")
    def selection(self):
        if self.list_all and self.option!=1:
            raise ValueError("Choose either a page of paths or a single branch")
        if self.option>self.max_paths:
            raise ValueError("Option outside the candidate budget")
        return self


def canonical_scope(text):
    """Align intra-number notation in user input only. Evidence always retains the original."""
    return INNER.sub(r"\1条\2",text)


def address(catalog, text):
    if text in catalog.members:
        return [text]
    m = ADDRESS.fullmatch(text)
    if m:
        return catalog.titles.get((normalized(m[1]),article(m[2])),[])
    if re.fullmatch(LABEL,text):
        return [uid for (_,number),uids in catalog.titles.items() if number==article(text) for uid in uids]
    return []


def read_suffix(text):
    """Recognize one explicit item. Do not drop a paragraph, range or article extension."""
    match = SINGLE.match(text)
    stop = match.end() if match else 0
    if REMAINDER.match(text,stop) or EXTENSION.match(text,stop):
        raise ValueError("Unsupported scope")
    return text[:stop]


def locate(catalog,text):
    text = canonical_scope(text)
    name = ADDRESS.match(text)
    if not name or name.end()==len(text):
        return address(catalog,text),""
    tail = text[name.end():]
    if read_suffix(tail)!=tail:
        return [],""
    return address(catalog,name[0]),tail


def scope_range(catalog,uid,part):
    if not part:
        return None
    ranges = item_scopes(part,catalog.rows[uid]["body_text"])
    if len(ranges)!=1:
        raise ValueError("Missing or ambiguous item")
    return ranges[0]


def title(row):
    return f'《{row["title"]}》{row["label"]}'


def signature(path):
    return [e.key for e in path]


@dataclass
class Search:
    status: str = "insufficient_path"
    routes: list = field(default_factory=list)
    missing: set = field(default_factory=set)
    ambiguous: str = ""
    reached: int = 0
    queries: int = 0
    loops: int = 0
    out_of_scope: int = 0
    rejected: int = 0
    expanded: int = 0
    total: int = 0
    distinct: int = 0

    def metrics(self):
        return dict(reached=self.reached,queries=self.queries,cycles=self.loops,
                    scope_stops=self.out_of_scope,excluded_by_facts=self.rejected,
                    expanded=self.expanded,total=self.total,distinct=self.distinct)


def route_key(path):
    """Different occurrences of the same address are not different destinations."""
    return tuple((e.src,e.dst,e.kind,normalized(e.qualifier),e.requires) for e in path)


def clause_ids(chain):
    ids = [chain[0].src]+[edge.dst for edge in chain]
    ids.extend(p["unit_id"] for edge in chain for p in edge.evidence)
    return list(dict.fromkeys(ids))


@dataclass
class ReadPlan:
    choices: list = field(default_factory=list)
    units: list = field(default_factory=list)
    proofs: list = field(default_factory=list)


def readings(search, request, max_evidence):
    """Plan complete paths only. Agent and renderer must agree on the same proof budget."""
    plan = ReadPlan()
    seen = set()
    ordered = [request.option]+[n for n in range(1,len(search.routes)+1) if n!=request.option]
    for option in ordered:
        chain = search.routes[option-1]
        key = route_key(chain)
        if key in seen:
            continue
        units = list(dict.fromkeys(plan.units+clause_ids(chain)))
        proofs = list(dict.fromkeys(plan.proofs+[
            f"{e.key}:{i}" for e in chain for i in range(1,len(e.evidence)+1)]))
        if len(units)>max_evidence or len(proofs)>64:
            if not plan.choices:
                raise LimitReached
            # Pagination is contiguous. Never skip an expensive intermediate route.
            break
        plan.choices.append(option)
        plan.units,plan.proofs = units,proofs
        seen.add(key)
        if not request.list_all:
            break
    return plan


def rank(catalog, path, focus):
    """Search terms reorder existing routes only. No term ever creates a relationship."""
    words = re.findall(r"[\u4e00-\u9fff]{2,}",focus)
    pairs = {w[i:i+2] for w in words for i in range(len(w)-1)}
    target = catalog.rows[path[-1].dst]["body_text"]
    hit = sum(q in target for q in pairs)
    return (-hit,len(path),tuple((e.evidence[0]["span"][0],e.dst,e.key) for e in path))


class Explorer:
    def __init__(self, catalog, settings, *, reader=None):
        self.catalog = catalog
        self.reader = reader if reader is not None else GraphReader(catalog,settings)

    def search(self, request, *, prefix=()):
        result = Search()
        start = monotonic()
        budget = request.timeout_ms/1000
        try:
            seeds,left = locate(self.catalog,request.start)
            ends,right = locate(self.catalog,request.end) if request.end else ([],"")
        except ValueError:
            result.status = "unsupported_scope"
            return result
        if len(seeds)>1 or len(ends)>1:
            result.status = "clarify"
            result.ambiguous = "起点" if len(seeds)>1 else "终点"
            return result
        if not seeds or (request.end and not ends):
            result.status = "empty"
            return result
        seed, = seeds
        try:
            source_item = scope_range(self.catalog,seed,left)
            target_item = scope_range(self.catalog,ends[0],right) if ends else None
        except ValueError:
            result.status = "unsupported_scope"
            return result
        if seed in ends or seed not in self.catalog.outgoing:
            return result
        frontier = [(seed,(),frozenset([seed]))]
        found = []
        with self.reader.open(budget) as batch:
            for level in range(1,request.hops+1):
                if not frontier:
                    break
                if monotonic()-start>=budget:
                    raise TimeoutError
                edges = defaultdict(list)
                for link in batch({uid for uid,_,_ in frontier},request.relations):
                    edges[link.src].append(link)
                result.queries += 1
                further = []
                for uid,trail,seen in frontier:
                    for edge in edges[uid]:
                        result.expanded += 1
                        if result.expanded>MAX_STATES:
                            raise LimitReached
                        if monotonic()-start>=budget:
                            raise TimeoutError
                        if edge.kind not in request.relations:
                            continue
                        if len(prefix)>=level and prefix[level-1]!=edge.key:
                            continue
                        if edge.dst in seen:
                            result.loops += 1
                            continue
                        start_offset = edge.evidence[0]["span"][0]
                        if not trail and source_item and not source_item[0]<=start_offset<source_item[1]:
                            result.out_of_scope += 1
                            continue
                        if edge.dst in ends and target_item and not any(
                                p["unit_id"]==edge.dst and p["role"]=="被引项"
                                and tuple(p["span"][:2])==target_item for p in edge.evidence):
                            result.out_of_scope += 1
                            continue
                        if trail and not allows_next(trail[-1],self.catalog.rows[uid],
                                                     start_offset):
                            result.out_of_scope += 1
                            continue
                        if any(k in request.facts and request.facts[k]!=v for k,v in edge.requires):
                            result.rejected += 1
                            continue
                        missing = {k for k,_ in edge.requires if k not in request.facts}
                        if missing:
                            result.missing.update(missing)
                            continue
                        extended = trail+(edge,)
                        result.reached = level
                        if (level==request.hops or not request.exact) and (not ends or edge.dst in ends):
                            found.append(extended)
                        if edge.dst not in ends and level<request.hops:
                            further.append((edge.dst,extended,seen|{edge.dst}))
                frontier = further
        if monotonic()-start>=budget:
            raise TimeoutError
        found.sort(key=lambda p:rank(self.catalog,p,request.focus))
        result.total = len(found)
        first, repeats = {}, []
        for path in found:
            key = route_key(path)
            if key in first:
                repeats.append(path)
            else:
                first[key] = path
        result.distinct = len(first)
        # A repeated quote must not push a different answer out of the top k.
        # Repeated occurrences keep their own selectable offset and assertion.
        ranked = list(first.values())[request.offset:]
        if not request.offset:
            ranked.extend(repeats)
        result.routes = ranked[:request.max_paths]
        if request.offset and not result.routes:
            result.status = "option_unavailable"
        elif result.routes:
            result.status = "source_only" if len(result.routes)>=request.option else "option_unavailable"
        elif result.missing:
            result.status = "clarify"
        elif result.rejected:
            result.status = "scope_mismatch"
        return result

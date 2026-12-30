"""Request-local, read-only tool dispatcher. It grants IDs from observations, never from a prompt."""
from contextlib import nullcontext
from datetime import datetime
import sqlite3
from time import monotonic
from uuid import uuid4

from pydantic import ValidationError

import caac_source_graph as sg
from . import local_lookup, paths
from .agent_contract import REGISTRY, observed_hits, schema_issue
from .cross_business import TRIGGER
from .cross_index import KINDS, item_markers, normalized
from .cross_search import PathRequest, clause_ids, locate, title
from .cross_store import Offline, LimitReached
from .development_index import DevelopmentIndex, RetrievalOffline
from .keywords import query_terms
from .provider import ProviderError, reason
from .resilience import Budget
from .sessions import CHINA

PAYLOADS = {"search_clauses":"hits","lookup_entities":"entities",
            "find_clause_paths":"paths","get_clauses":"clauses"}
OUTCOMES = {"ok","empty","ambiguous","partial","unsupported_scope","option_unavailable"}


class Rejected(Exception):
    """A proposed action falls outside this request. No side effects."""

    def __init__(self, code, **metadata):
        super().__init__(code)
        self.issue = dict(code=code,**metadata)


def require(condition, code, **counts):
    if not condition:
        raise Rejected(code,**counts)


def in_scope(row,as_of):
    """A missing effective date is unknown. It never warrants a legal validity claim."""
    start,stop = row.get("effective_from"),row.get("effective_to")
    return (not start or start<=as_of) and (not stop or as_of<=stop)


def visible(row,as_of):
    sg.ensure(in_scope(row,as_of),"Evidence out of period")
    return dict(effective_from=row.get("effective_from"),effective_to=row.get("effective_to"),
                validity="bounded" if row.get("effective_from") and row.get("effective_to") else "unknown")


def entry(uid,row,kind,method,key=None,label=None):
    return dict(entity_id=key or uid,label=label or title(row),entity_type=kind,match_method=method,
                seed_clause_version_ids=[uid])


def excerpt_of(row):
    return row.get("body_text") or row["span"][2]


def matched_snippet(body, query):
    """Keep the planner's visible window near a query match, without rewriting the source."""
    terms = query_terms(query)
    if len(body) <= 105 or not terms:
        return body[:180]
    positions = [(body.find(t), len(t)) for t in terms if t in body]
    starts = {0} | {max(0, min(pos-24, len(body)-105)) for pos, _ in positions}
    best = max(starts, key=lambda a: (sum(n for pos,n in positions if a <= pos < a+105), -a))
    return body[best:best+180]


def piece_window(body, piece, *, expanded):
    """For short clauses keep the lead and the matched item together.

    The embedding includes the lead, which may identify the entity and total.
    The entire short clause fits in the planner's 105-character preview. Never
    splice distant pieces or change the eventual citation's offsets.
    """
    if expanded and len(body)<=105:
        return body
    return body[piece["start"]:piece["end"]]


def item_at(text,start,end):
    """Only attach an item if a single explicit numbered item contains the entire quote."""
    marks = item_markers(text)
    for i,m in enumerate(marks):
        boundary = marks[i+1].start() if i+1<len(marks) else len(text)
        if m.start()<=start<end<=boundary:
            return m[1]
    return None


class Toolset:
    """A fresh instance per turn. No model sees settings, database objects or a write tool."""

    def __init__(self,sources,index,settings,models,request,*,reader=paths.live_paths,as_of=None,
                 path=None,prefix=(),allow_local=False,call_limit=8,time_limit=None):
        self.sources,self.base,self.explorer = sources,sources.base,sources.explorer
        self.index,self.settings,self.models = index,settings,models
        self.reader,self.req = reader,request
        self.release = sources.release
        self.snapshot = self._snapshot()
        self.request_id = uuid4().hex
        self.as_of = as_of or datetime.now(CHINA).date().isoformat()
        self.started = monotonic()
        self.deadline = self.started + (time_limit if time_limit is not None else
                                        (90 if getattr(models,"live",False) else 12))
        budget = getattr(models,"budget",None)
        self.budget = budget if isinstance(budget,Budget) else None
        if self.budget:
            self.deadline = min(self.deadline,self.started+self.budget.remaining())
        self.limit = call_limit
        self.trace = []
        self.path,self.prefix = path,tuple(prefix)
        self.max_hops = path.hops if path else request.hops
        self.max_paths = min(request.max_paths,path.max_paths) if path else request.max_paths
        self.allowed = [r for r in (path.relations if path else KINDS) if r in request.relations]
        self.allow_local = allow_local
        self.force_lexical = False
        self.granted,self.seeds,self.proofs,self.read = set(),set(),{},{}
        self.hits,self.roles,self.mentions = [],[],[]
        self.anchors,self.results,self.root = [],[],None
        self.last_search,self.last_plan = None,None
        self.degraded,self.lookup_mode = None,None
        self.local_status = None
        self.graph_calls,self.path_count,self.depth = 0,0,0
        self.check_roles = False
        self.trusted_labels = {}

    def _snapshot(self):
        return (self.sources.release,self.base.release,
                self.explorer.catalog.release if self.explorer else None)

    def remaining(self):
        return dict(calls=max(0,self.limit-len(self.trace)),max_hops=self.max_hops,
                    paths=max(0,self.max_paths-self.path_count),
                    citations=max(0,self.req.top_k-len(self.read)),
                    time_ms=max(0,int((self.deadline-monotonic())*1000)))

    def check(self):
        sg.ensure(self._snapshot()==self.snapshot,"Release changed")
        if self.budget:
            self.budget.check()
        if monotonic()>=self.deadline:
            raise TimeoutError

    def invoke(self,name,arguments,*,by="policy"):
        if len(self.trace)>=self.limit:
            raise LimitReached
        start = monotonic()
        method,info = "none",{}
        try:
            self.check()
            require(isinstance(name,str) and name in REGISTRY,"tool_not_allowed")
            require(isinstance(arguments,dict),"arguments_not_object")
            require(self.req.mode!="vector" or name in {"search_clauses","get_clauses"},"tool_not_allowed")
            schema = REGISTRY[name][0]
            try:
                args = schema.model_validate(arguments)
            except ValidationError as exc:
                raise Rejected(**schema_issue(schema,exc)) from None
            with self.budget.tool(name) if self.budget else nullcontext():
                data = getattr(self,name)(args)
            if (not isinstance(data,dict) or data.get("status") not in OUTCOMES or
                    not isinstance(data.get(PAYLOADS[name]),list) or not isinstance(data.get("_trace"),dict)):
                raise RuntimeError("Malformed tool result")
            method = data.get("backend","none")
            info = data.pop("_trace",{})
            self.check()
        except Rejected as exc:
            info = dict(diagnostic=exc.issue)
            data = dict(status="invalid_args")
        except ProviderError as exc:
            data = dict(status="unavailable",error=reason(exc))
        except (Offline,paths.Unavailable):
            data = dict(status="unavailable",error="graph_unavailable")
        except TimeoutError:
            data = dict(status="timeout",error="tool_timeout")
        except LimitReached:
            data = dict(status="budget_exceeded")
        except (sg.Invalid,KeyError,ValueError):
            data = dict(status="invalid_evidence")
        except (RetrievalOffline,sqlite3.Error,OSError):
            code = "index_unavailable" if name=="search_clauses" else "source_unavailable"
            data = dict(status="unavailable",error=code)
        except Exception:
            # Never pass exception strings, driver settings or partial output to a planner.
            data = dict(status="unavailable",error="tool_error")
        elapsed = round((monotonic()-start)*1000,2)
        event = dict(order=len(self.trace)+1,tool=name if isinstance(name,str) and name in REGISTRY else "unknown",by=by,
                     status=data["status"],backend=method,elapsed_ms=elapsed,**info)
        if "error" in data:
            event["error"] = data["error"]
        if "diagnostic" in info:
            data["diagnostic"] = info["diagnostic"]
        self.trace.append(event)
        if self.budget and "error" in event:
            self.budget.runtime.count(event["error"])
        if self.budget and "degraded" in event:
            self.budget.runtime.count(event["degraded"])
        return dict(data,request_id=self.request_id,release_id=self.release,as_of=self.as_of,
                    elapsed_ms=elapsed,remaining=self.remaining())

    def _pilot_search(self, args):
        backend = "chroma"
        try:
            if self.index is None or self.models is None or self.force_lexical:
                raise ProviderError("cache_miss")
            vector = self.models.embed([args.query])[0]
            candidates = self.index.search(vector)
        except ProviderError as exc:
            if not self.allow_local or str(exc)!="cache_miss":
                raise
            backend = "lexical"
            uids,_,self.local_status = local_lookup.candidates(self.base,args.query,self.req._publication)
            candidates = [dict(unit_id=uid,score=None,chunk_id=None) for uid in uids]
        return candidates, backend, {}

    def _development_search(self, args):
        allowed = set(self.anchors) if self.anchors else None
        if args.document_ids:
            permitted = {uid for uid, r in self.base.rows.items() if r["source_id"] in args.document_ids}
            allowed = permitted if allowed is None else allowed & permitted
        hybrid = self.req.mode == "hybrid"
        local = self.force_lexical or self.models is None
        vector = None
        if not local:
            try:
                vector = self.models.embed([args.query])[0]
            except ProviderError as exc:
                if not hybrid:
                    raise
                if str(exc) == "cache_miss":
                    local = True
                else:
                    # The text index remains usable during a provider outage. Keep the
                    # original evidence-selection step when the chat model is online.
                    self.degraded = "vector_unavailable"
        self.check()
        if not hybrid and vector is None:
            raise ProviderError("cache_miss")
        query = args.query
        if (self.force_lexical and allowed and len(allowed)==1 and
                local_lookup.original_request(query,self.base)):
            # A catalog code may not occur in the text, and 第53条 may be indexed as 第五十三条.
            # Expand a verified singleton only, preserving the same UID constraint.
            row = self.base.rows[next(iter(allowed))]
            query = query+" "+row["title"]+" "+row["label"]
        hits, trace = self.index.retrieve(query, vector, allowed=allowed, hybrid=hybrid,limit=args.top_k)
        if local:
            self.local_status = "local"
        self.degraded = trace.get("degraded",self.degraded)
        if self.degraded:
            trace["degraded"] = self.degraded
        if vector is None or self.degraded=="vector_unavailable":
            backend = "fts5"
        else:
            backend = "chroma+fts5" if hybrid and not self.degraded else "chroma"
        return hits, backend, trace

    def search_clauses(self,args):
        # Both experiment arms use the original question. The pilot remains reproducible.
        require(args.query==self.req.question,"query_changed")
        expanded = isinstance(self.index, DevelopmentIndex)
        candidates, backend, trace = (self._development_search(args) if expanded else self._pilot_search(args))
        hits,seen = [],set()
        for hit in candidates:
            uid = hit["unit_id"]
            row = self.base.rows[uid]
            if uid in seen or not in_scope(row,self.as_of):
                continue
            if args.document_ids and row.get("source_id") not in args.document_ids:
                continue
            if self.anchors and uid not in self.anchors:
                continue
            chunk = hit.get("chunk_id")
            body = excerpt_of(row)
            if chunk:
                piece = self.base.pieces[chunk]
                sg.ensure(piece["unit_id"]==uid and piece["body_sha256"]==row["body_sha256"]
                          and piece["doc_version_id"]==row["doc_version_id"],"Chunk drift")
                body = piece_window(body,piece,expanded=expanded)
            snippet = matched_snippet(body, args.query) if expanded else body[:180]
            ranks = {k:hit[k] for k in ("vector","keyword") if k in hit}
            hits.append(dict(clause_version_id=uid,unit_id=uid,article_no=row["label"],document_title=row["title"],
                             document_id=row.get("source_id"),chunk_id=chunk,score=hit["score"],snippet=snippet,
                             source_locator=dict(url=row["url"],page=row.get("page_start")),**ranks))
            seen.add(uid)
            if len(hits)>=args.top_k:
                break
        self.granted.update(seen)
        self.seeds.update(seen)
        self.lookup_mode,self.hits = ("lexical" if self.local_status == "local" else backend),hits
        status = "ambiguous" if self.local_status=="clarify" else "ok" if hits else "empty"
        return dict(status=status,backend=backend,hits=hits,_trace=dict(count=len(hits),**trace))

    def _matches(self,mention,kinds):
        if mention in self.trusted_labels:
            uid = self.trusted_labels[mention]
            return [dict(entity_id=uid,label=mention,entity_type="Clause",match_method="context",
                         seed_clause_version_ids=[uid])] if not kinds or "Clause" in kinds else []
        results = {}
        exact = normalized(mention)
        if self.explorer:
            cat = self.explorer.catalog
            if not kinds or "Clause" in kinds:
                ids,_ = locate(cat,mention)
                if ids:
                    return [entry(uid,cat.rows[uid],"Clause","article") for uid in ids
                            if (uid in cat.members or uid in self.base.rows) and in_scope(cat.rows[uid],self.as_of)]
                if mention.startswith("《"):
                    # Do not substitute an approximate title hit for a requested article.
                    return []
            if not kinds or "Event" in kinds:
                for uid in sorted(cat.members):
                    row = cat.rows[uid]
                    if not in_scope(row,self.as_of):
                        continue
                    for m in TRIGGER.finditer(row["body_text"]):
                        event = m["event"]
                        if exact in {event,event.removesuffix("事件")}:
                            results[uid] = entry(uid,row,"Event","trigger",label=event)
        if results:
            return list(results.values())
        plan = getattr(self.base,"plan",None)
        if plan:
            for key,(kind,p) in plan.nodes.items():
                if kind not in {"Actor","Requirement","Material","Condition","RegulatedObject"}:
                    continue
                if kinds and kind not in kinds:
                    continue
                label = p.get("name") or p.get("action_text") or p.get("description")
                uid = p["unit_id"]
                if not label or uid not in self.base.rows or not in_scope(self.base.rows[uid],self.as_of):
                    continue
                if normalized(label)==exact:
                    results[key] = entry(uid,self.base.rows[uid],kind,"name",key,label)
        if not results and (not kinds or "Clause" in kinds):
            for h in self.hits:
                uid = h["unit_id"]
                row = self.base.rows[uid]
                if mention in excerpt_of(row) or mention in row["title"]:
                    results[uid] = entry(uid,row,"Clause","retrieved_text")
        return list(results.values())

    def _graph(self, read):
        self.check()
        if not self.budget:
            return read()
        circuit = self.budget.runtime.circuits["graph"]
        generation = circuit.enter()
        if generation is None:
            raise Offline
        failed = False
        try:
            return read()
        except (Offline,paths.Unavailable,TimeoutError,OSError):
            failed = True
            raise
        finally:
            circuit.leave(generation,failed=failed)

    def lookup_entities(self,args):
        # A model may resolve a full name introduced by the preceding tool, e.g. a
        # form's official title. Match only the same passages the planner could see.
        observed = [text for h in observed_hits(self.hits) for text in (h["title"],h["snippet"])]
        rejected = sum(not (m in self.req.question or m in self.mentions or m in self.trusted_labels
                            or any(m in text for text in observed)) for m in args.mentions)
        require(not rejected,"mention_not_observed",rejected=rejected,total=len(args.mentions))
        groups = []
        for mention in args.mentions:
            matches = self._matches(mention,args.entity_types)
            status = "ambiguous" if len(matches)>1 else "ok" if matches else "empty"
            subset = matches[:args.limit_per_mention]
            groups.append(dict(mention=mention,match_status=status,candidates=subset,total=len(matches)))
            for item in subset:
                self.granted.update(item["seed_clause_version_ids"])
                if status=="ok":
                    self.seeds.update(item["seed_clause_version_ids"])
        self.results = groups
        # Within-clause role context belongs to entity resolution. It never counts as a clause hop.
        backend = "entity_index"
        if self.check_roles and self.hits and "STATES" in self.req.relations:
            uids = [h["unit_id"] for h in self.hits]
            # live_paths can finish without contacting Neo4j for clauses with no
            # business projection. Such a no-op cannot demonstrate graph recovery.
            if self.reader!=paths.live_paths or any(
                    u in self.base.samples and not self.base.samples[u].startswith("fixture/") for u in uids):
                opts = {}
                if self.reader==paths.live_paths:
                    opts["timeout"] = max(0.01,min(4,self.deadline-monotonic()))
                self.roles = self._graph(lambda:self.reader(self.settings,self.base,uids,self.req,**opts))
            backend = "entity_index+neo4j"
        statuses = {g["match_status"] for g in groups}
        status = ("ambiguous" if "ambiguous" in statuses else "empty" if statuses=={"empty"} and not self.roles else
                  "partial" if "empty" in statuses and self.roles else
                  "partial" if len(statuses)>1 else "ok")
        # Role edges belong to the retrieved articles. They do not establish an entity match.
        counts = {state:sum(g["match_status"]==state for g in groups) for state in ("ok","ambiguous","empty")}
        return dict(status=status,backend=backend,entities=groups,
                    _trace=dict(count=sum(len(g["candidates"]) for g in groups),roles=len(self.roles),
                                entity_matches=counts))

    def find_clause_paths(self,args):
        uid = args.start_clause_version_id
        require(self.explorer is not None,"path_unavailable")
        require(uid in self.seeds,"unconfirmed_seed")
        require(not self.root or uid==self.root,"root_changed")
        depth = args.max_hops if "max_hops" in args.model_fields_set else self.max_hops
        capacity = self.max_paths-self.path_count
        count = args.max_paths if "max_paths" in args.model_fields_set else capacity
        relations = args.relation_types or self.allowed
        require(relations and set(relations)<=set(self.allowed),"relations_out_of_scope")
        require(len(self.prefix)<=depth<=self.max_hops,"depth_out_of_scope")
        require(0<count<=capacity,"paths_out_of_scope")
        if self.path:
            matches,_ = locate(self.explorer.catalog,self.path.start)
            require(matches==[uid] and count>=self.path.option,"path_mismatch")
            require(depth==self.path.hops and set(relations)==set(self.allowed),"path_mismatch")
        require(not self.last_plan or depth>self.last_plan.hops or
                (depth==self.last_plan.hops and set(relations)>set(self.last_plan.relations)),"path_not_extended")
        self.root = uid
        ms = min(self.remaining()["time_ms"],self.path.timeout_ms if self.path else 4000)
        if ms<100:
            raise TimeoutError
        data = self.path.model_dump() if self.path else dict(start=uid)
        plan = PathRequest(**(data|dict(hops=depth,relations=relations,facts=self.req.facts,
                                        max_paths=count,timeout_ms=ms)))
        self.graph_calls += 1
        search = self._graph(lambda:self.explorer.search(plan,prefix=self.prefix))
        self.last_plan = plan
        self.last_search = search
        self.depth = max(self.depth,search.reached)
        self.path_count += len(search.routes)
        found = []
        for chain in search.routes:
            steps = []
            for i,link in enumerate(chain,1):
                eids = []
                for n,p in enumerate(link.evidence,1):
                    eid = f"{link.key}:{n}"
                    row = self.explorer.catalog.rows[p["unit_id"]]
                    sg.ensure(in_scope(row,self.as_of),"Path outside date")
                    sg.span(row["body_text"],*p["span"])
                    self.proofs[eid] = p
                    eids.append(eid)
                    self.granted.add(p["unit_id"])
                steps.append(dict(step_no=i,from_clause_version_id=link.src,to_clause_version_id=link.dst,
                                  relation_type=link.kind,assertion_id=link.key,evidence_ids=eids,
                                  conditions=dict(link.requires),qualifier=link.qualifier))
            found.append(dict(hops=len(steps),steps=steps,clause_version_ids=clause_ids(chain)))
        status = {"source_only":"ok","clarify":"ambiguous","insufficient_path":"empty",
                  "scope_mismatch":"empty"}.get(search.status,search.status)
        return dict(status=status,backend="neo4j",paths=found,reason=search.status,missing=sorted(search.missing),
                    _trace=dict(count=len(found),hops=search.reached,max_hops=depth,relations=relations,
                                queries=search.queries,reason=search.status))

    def get_clauses(self,args):
        unresolved = [k for k in args.clause_version_ids if k not in self.granted]
        unresolved += [e for e in args.evidence_ids if e not in self.proofs]
        ids = [k for k in args.clause_version_ids if k in self.granted]
        ids.extend(self.proofs[e]["unit_id"] for e in args.evidence_ids if e in self.proofs)
        ids = list(dict.fromkeys(ids))
        if len(set(self.read)|set(ids))>self.req.top_k:
            raise LimitReached
        rows,clauses,evidence = {},[],[]
        for uid in ids:
            self.check()
            row = self.sources.clause(uid)
            # The source projection may omit validity fields. Check the index record as well.
            indexed = self.base.rows.get(uid)
            if indexed is None and self.explorer:
                indexed = self.explorer.catalog.rows.get(uid)
            if indexed:
                sg.ensure(in_scope(indexed,self.as_of) and
                          all(row.get(k)==indexed.get(k) for k in ("doc_version_id","file_sha256","body_sha256")),
                          "Clause changed since retrieval")
            body = row["span"][2]
            sg.ensure(row["unit_id"]==uid and row["body_sha256"]==sg.digest(body)
                      and row["span"][:2]==[0,len(body)],"Unverified source")
            rows[uid] = row
            clauses.append(dict(clause_version_id=uid,text=body,article_no=row["label"],
                                document_title=row["title"],version=row.get("doc_version_id"),
                                source_locator=dict(url=row["url"],page=row.get("page_start")),
                                **visible((indexed or {})|row,self.as_of)))
        for eid in args.evidence_ids:
            if eid not in self.proofs:
                continue
            p = self.proofs[eid]
            row = rows[p["unit_id"]]
            sg.ensure((row["doc_version_id"],row["body_sha256"],row["file_sha256"])==
                      (p["version"],p["body_sha256"],p["file_sha256"]),"Wrong proof source")
            a,b,text = sg.span(row["span"][2],*p["span"])
            evidence.append(dict(evidence_id=eid,clause_version_id=p["unit_id"],quote=text,
                                 role=p["role"],start=a,end=b,article_no=row["label"],
                                 item=item_at(row["span"][2],a,b),
                                 source_locator=dict(url=row["url"],page=row.get("page_start"))))
        self.read.update(rows)
        status = "empty" if not rows else "partial" if unresolved else "ok"
        info = dict(count=len(rows),proofs=len(evidence))
        if unresolved:
            info["diagnostic"] = dict(code="ungranted_ids",rejected=len(unresolved))
        return dict(status=status,backend="sqlite",clauses=clauses,evidence=evidence,unresolved_ids=unresolved,
                    _trace=info)

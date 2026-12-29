"""Four function schemas. Request scope, permissions, facts and clocks are never tool arguments."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Token = Annotated[str,Field(min_length=1,max_length=240)]
Relation = Literal["REFERS_TO","REFINES_PROCEDURE","SPECIFIES_DEADLINE"]
Entity = Literal["Clause","Actor","Requirement","Material","Condition","RegulatedObject","Event"]


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid",strict=True,str_strip_whitespace=True)

    @model_validator(mode="after")
    def distinct(self):
        for value in self.__dict__.values():
            if isinstance(value,list) and len(value)!=len(set(value)):
                raise ValueError("Duplicate IDs or filters")
        return self


class Lookup(Arguments):
    mentions: list[Token] = Field(min_length=1,max_length=8)
    entity_types: list[Entity] = Field(default_factory=list,max_length=7)
    limit_per_mention: int = Field(default=5,ge=1,le=10)


class Search(Arguments):
    query: str = Field(min_length=2,max_length=500)
    document_ids: list[Token] = Field(default_factory=list,max_length=10)
    top_k: int = Field(default=20,ge=1,le=20)


class FindPaths(Arguments):
    start_clause_version_id: Token
    relation_types: list[Relation] = Field(default_factory=list,min_length=1,max_length=3)
    max_hops: int = Field(default=2,ge=1,le=3)
    max_paths: int = Field(default=5,ge=1,le=10)


class Get(Arguments):
    clause_version_ids: list[Token] = Field(default_factory=list,max_length=5)
    evidence_ids: list[Token] = Field(default_factory=list,max_length=64)

    @model_validator(mode="after")
    def need_source(self):
        if not self.clause_version_ids and not self.evidence_ids:
            raise ValueError("Provide clause or evidence IDs")
        return self


REGISTRY = {
    "search_clauses":(Search,"用用户原问题检索同版条款，返回候选编号与片段。片段仅供选择起点。"),
    "lookup_entities":(Lookup,"按问题里的事件、主体、要求或文件条号定位实体，识别歧义，取得可用起点。"),
    "find_clause_paths":(FindPaths,"从本轮已定位的条款沿指定关系检索。跨条问题可按需要增加深度，始终从原起点计算。"),
    "get_clauses":(Get,"按已发现的编号读取并核验原文。有路径时一并读取所选路径所有条款和佐证。"),
}


def functions(names):
    return [dict(type="function",function=dict(name=name,description=REGISTRY[name][1],
                 parameters=REGISTRY[name][0].model_json_schema())) for name in names]


def observed_hits(hits):
    """Use the same bounded text for model observations and entity name validation."""
    return [dict(clause_version_id=h["unit_id"],title=h["document_title"],
                 article=h["article_no"],snippet=h["snippet"][:105]) for h in hits[:5]]


def schema_issue(schema, error):
    """Never copy rejected values, unknown field names or the exception text into a session."""
    issues = error.errors(include_url=False,include_input=False,include_context=False)
    first = issues[0]
    kind = first["type"]
    if kind in {"missing","extra_forbidden","literal_error","value_error"}:
        code = {"missing":"missing_field","extra_forbidden":"unexpected_field",
                "literal_error":"invalid_choice","value_error":"invalid_combination"}[kind]
    elif kind in {"too_long","too_short","greater_than_equal","less_than_equal",
                  "string_too_long","string_too_short"}:
        code = "out_of_range"
    elif kind.endswith("_type"):
        code = "wrong_type"
    else:
        code = "invalid_format"
    info = dict(code=code)
    if first["loc"] and first["loc"][0] in schema.model_fields:
        info["field"] = first["loc"][0]
    return info

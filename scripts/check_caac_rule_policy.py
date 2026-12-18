"""Synthetic issuances live only inside tests, never in a deployed trust store."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

from check_caac_rule_logic import part
from caac_rule_policy import graph as g, gate, fingerprint
import caac_rule_policy as p
from caac_source_graph import digest


def synthetic(text="甲应当提交。",verbs=("提交",),*,modal="应当",actor="甲",logic_name="unknown",
              conditions=(),recipients=(),exceptions=(),times=(),qualifiers=(),cue=None):
    source=dict(unit_id="synthetic/test",body_sha256=digest(text),doc_version_id="test-only",file_sha256="test")
    row=dict(source,body_text=text)
    cards={}
    for idx,word in enumerate(verbs):
        key="test-"+str(idx)
        e=dict(kind="要求",focus=part(text,word),actors=[part(text,actor)] if actor else [],
               modal=part(text,modal) if modal else None,modality=gate.MODALS.get(modal),logic=logic_name,
               cue=part(text,cue) if cue else None,materials=[])
        for name,words in (("conditions",conditions),("recipients",recipients),("exceptions",exceptions),("times",times)):
            e[name]=[part(text,t) for t in words]
        cards[key]=dict(id=key,sid="FAKE",event=e,source=source,held=[],qualifiers=list(qualifiers),
                        upstream_reasons=[],action_code=None,threshold=None,statement="unit-test",
                        state="pending",issues=[],evidence={})
    view=SimpleNamespace(cards=cards,source={source["unit_id"]:row})
    return g.build(view)


def issue(b):
    records=[]
    for i,role in enumerate(("review","verify")):
        d=p.template(b)
        d.update(role=role,identity=f"synthetic-{i}",status="approved",version_basis="not-a-real-release",
                 notes="test fixture",valid_from="2026-03-01",valid_until="2027-01-01")
        d["fields"]={r["id"]:g.requirements(r) for r in b["rules"]}
        records.append(d)
    return records


def simulate(b,case=None,*,receipts=None,trust=None,revoked=None,day="2026-05-17"):
    receipts=issue(b) if receipts is None else receipts
    if trust is None:
        trust={fingerprint(r) for r in receipts}
    return p.decide(b,receipts,trust,revoked or set(),day,case if case is not None else {"scope":fingerprint(b)})


def build(*a,**kw):
    return p.bundle(synthetic(*a,**kw),"test-0")


def which(b,axis,word):
    return next(key for key,node in p.inputs(b).items() if node["axis"]==axis and node["span"][2]==word)


def toggle(b,by_text):
    return dict(scope=fingerprint(b),facts={k:by_text[v["span"][2]] for k,v in p.inputs(b).items()
                                           if v["span"][2] in by_text})


class Approvals(unittest.TestCase):
    def setUp(self):
        self.b=build()
        self.ds=issue(self.b)
        self.trust=set(map(fingerprint,self.ds))

    def test_empty_authorities(self):
        self.assertFalse(p.ISSUED or p.TRUSTED or p.REVOKED)
        self.assertEqual(simulate(self.b,trust=set())["reason"],"review_missing")

    def test_reviewed_synthetic(self):
        self.assertEqual(simulate(self.b)["reason"],"reviewed_rule")

    def test_one_untrusted(self):
        for records in (self.ds[:1],self.ds[1:]):
            self.assertEqual(simulate(self.b,receipts=records)["reason"],"incomplete_or_conflicting_reviews")

    def test_same_person(self):
        self.ds[1]["identity"]="SYNTHETIC-0 "
        self.assertEqual(simulate(self.b,receipts=self.ds)["reason"],"verification_failed")

    def test_intervals(self):
        for d in ("2026-02-28","2027-01-01","yesterday",None):
            self.assertEqual(simulate(self.b,day=d)["reason"],"verification_failed")
        self.assertEqual(simulate(self.b,day="2026-03-01")["reason"],"reviewed_rule")

    def test_versions(self):
        for name,v in (("version_basis","other"),("status","pending"),("notes",""),("identity",""),
                       ("valid_until","2028-01-01"),("claim_sha256","stale")):
            records=deepcopy(self.ds)
            records[1][name]=v
            self.assertEqual(simulate(self.b,receipts=records)["reason"],"verification_failed")

    def test_revoke_and_conflict(self):
        result=simulate(self.b,revoked={fingerprint(self.ds[0])})
        self.assertEqual(result["reason"],"review_revoked")
        self.assertEqual(simulate(self.b,receipts=self.ds+self.ds)["reason"],"incomplete_or_conflicting_reviews")

    def test_required_fields(self):
        for field in g.ROLE_FIELDS:
            records=deepcopy(self.ds)
            records[0]["fields"]["test-0"][field]="unreviewed"
            self.assertEqual(simulate(self.b,receipts=records)["reason"],"verification_failed")
        self.ds[1]["fields"]["test-0"]["conditions"]="verified"
        self.assertEqual(simulate(self.b,receipts=self.ds)["reason"],"verification_failed")

    def test_stale_source(self):
        for key in ("source","scope","upstream","version"):
            b=deepcopy(self.b)
            b[key]="stale"
            self.assertEqual(simulate(b,receipts=self.ds)["reason"],"verification_failed")

    def test_invalid_new_field(self):
        d=deepcopy(self.ds)
        d[0]["editorial_flag"]=True
        self.assertNotEqual(simulate(self.b,receipts=d,trust=self.trust)["reason"],"reviewed_rule")

    def test_case_bound_to_scope(self):
        self.assertEqual(simulate(self.b,{})["reason"],"applicability_missing")
        for c in (dict(scope="another rule"),dict(scope=fingerprint(self.b),facts={"foreign":True}),
                  dict(scope=fingerprint(self.b),measures={"foreign":{}}),dict(force=True)):
            self.assertEqual(simulate(self.b,c)["reason"],"verification_failed")

    def test_literal_and_absence(self):
        for key in ("actor","modal"):
            b=build(**{key:None})
            self.assertEqual(simulate(b)["reason"],"verification_failed")

    def test_unresolved_is_never_approved(self):
        for name,val in (("blocks",["incomplete_predicate"]),("upstream_reasons",["partial"]),
                         ("unattached",["missing"]),("unlocated",["misaligned"])):
            b=deepcopy(self.b)
            b["rules"][0][name]=val
            self.assertEqual(simulate(b)["reason"],"verification_failed")


class Semantics(unittest.TestCase):
    def test_positive_alternatives(self):
        data=synthetic("甲应当保存或者提交档案。",("保存","提交"))
        b=p.bundle(data,"test-0")
        self.assertEqual(b,p.bundle(data,"test-1"))
        self.assertEqual(len(b["keys"]),2)
        for a,z,expect in ((False,True,True),(True,True,True),(False,False,False),(True,None,True)):
            result=simulate(b,toggle(b,{"保存":a,"提交":z}))
            self.assertEqual(result["reason"],"reviewed_rule")
            self.assertEqual(list(result["components"].values()),[expect])
        self.assertEqual(simulate(b,toggle(b,{"保存":False}))["reason"],"choice_unknown")

    def test_single_member_cannot_pass(self):
        b=build("甲应当保存或者提交档案。",("保存","提交"))
        records=issue(b)
        records[0]["keys"]=records[0]["keys"][:1]
        self.assertEqual(simulate(b,toggle(b,{"保存":True}),receipts=records)["reason"],"verification_failed")

    def test_prohibition(self):
        b=build("甲不得出售或者转借。",("出售","转借"),modal="不得")
        self.assertEqual(list(simulate(b,toggle(b,{"出售":True}))["components"].values()),[False])
        self.assertEqual(list(simulate(b,toggle(b,{"出售":False,"转借":False}))["components"].values()),[True])

    def test_permission_is_not_duty(self):
        b=build("甲可以下载或者查阅。",("下载","查阅"),modal="可以")
        self.assertEqual(simulate(b,toggle(b,{"下载":False,"查阅":False}))["reason"],"verification_failed")

    def test_object_not_action(self):
        b=build("甲应当有纸质凭证或者电子凭证。",("有",),qualifiers=("纸质凭证或者电子凭证",))
        self.assertEqual(next(iter(b["groups"].values()))["axis"],"objects")
        self.assertEqual(list(simulate(b,toggle(b,{"电子凭证":True}))["components"].values()),[True])

    def test_local_target_does_not_silence_peer(self):
        text="甲应当告知代表人（已离任的除外）和所在企业。"
        b=build(text,("告知",),recipients=("代表人","所在企业"),exceptions=("已离任的除外",))
        self.assertEqual(simulate(b)["reason"],"exception_missing")
        e,=b["exceptions"].values()
        r=simulate(b,toggle(b,{"已离任的":True}))
        self.assertEqual(r["recipients"],{e["target"]["key"]:False,e["peer"]["key"]:True})
        self.assertEqual(simulate(b,toggle(b,{"已离任的":False}))["recipients"][e["target"]["key"]],True)

    def test_rule_level_exception(self):
        b=build("甲应当提交，但复核申请除外。",exceptions=("复核申请除外",))
        self.assertEqual(simulate(b)["reason"],"exception_missing")
        self.assertEqual(simulate(b,toggle(b,{"复核申请":True}))["reason"],"rule_not_established")
        self.assertEqual(simulate(b,toggle(b,{"复核申请":False}))["reason"],"reviewed_rule")

    def test_quantity_dimension(self):
        b=build("甲应当保存原件，时间不少于30小时。",("保存",))
        k,=b["quantities"]
        self.assertEqual(simulate(b)["reason"],"quantity_missing")
        for unit,num,wanted in (("小时",30,True),("小时",29,False),("学时",30,None),("小时",True,None)):
            v=dict(scope=fingerprint(b),measures={k:dict(unit=unit,value=num)})
            result=simulate(b,v)
            if wanted is None:
                self.assertEqual(result["reason"],"verification_failed")
            else:
                self.assertIs(result["components"][k],wanted)

    def test_all_and_any(self):
        for op,cue in (("all","同时具备下列条件"),("any","下列条件之一")):
            b=build(f"{cue}的，甲应当提交：（一）乙；（二）丙。",conditions=("乙","丙"),logic_name=op,cue=cue)
            self.assertEqual(simulate(b)["reason"],"conditions_missing")
            self.assertEqual(simulate(b,toggle(b,{"乙":True,"丙":False}))["reason"],
                             "reviewed_rule" if op=="any" else "rule_not_established")

    def test_unknown_condition_does_not_imply_false(self):
        b=build("甲在试验期间应当提交。",conditions=("在试验期间",))
        self.assertEqual(simulate(b)["reason"],"conditions_missing")
        self.assertEqual(simulate(b,toggle(b,{"在试验期间":False}))["reason"],"rule_not_established")

    def test_complexity_stop(self):
        data=synthetic("甲应当保存或提交且校验。",("保存","提交","校验"))
        for r in data["rules"].values():
            self.assertIn("action_scope_unclear",r["blocks"])


if __name__=="__main__":
    unittest.main()

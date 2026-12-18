"""Truth tables, negative scope, exact evidence, incomplete and nested sets."""
import itertools
from copy import deepcopy
import unittest

import caac_open_extract as ox
import caac_rule_logic as l
from caac_source_graph import Invalid

SRC={"unit_id":"test","body_sha256":"fixture"}


def part(text,word,n=0):
    start=-1
    for _ in range(n+1):
        start=text.index(word,start+1)
    return l.cut(text,start,start+len(word))


def expr(text):
    return l.formula(SRC,text,"conditions",[l.cut(text,i,i+1) for i,x in enumerate(text) if x in "甲乙丙丁"])


def calc(tree,*values):
    return l.truth(tree,{p["key"]:v for p,v in zip(l.leaves(tree),values,strict=True)})


def heading(text):
    return [x for x in l.signals(text,list(ox.lists(text))) if x["kind"]=="list"]


class Tables(unittest.TestCase):
    def test_three_valued_any(self):
        tree=expr("甲或者乙")
        for a,b in itertools.product([False,None,True],repeat=2):
            expected=True if a is True or b is True else False if a is b is False else None
            self.assertIs(calc(tree,a,b),expected)
        self.assertIsNone(l.truth(tree,{}))

    def test_three_valued_all(self):
        tree=expr("甲并且乙")
        for a,b in itertools.product([False,None,True],repeat=2):
            expected=False if a is False or b is False else True if a is b is True else None
            self.assertIs(calc(tree,a,b),expected)

    def test_exception(self):
        t="甲除外乙"
        a,b=(l.atom(SRC,"conditions",part(t,c)) for c in "甲乙")
        tree=l.join("except",[a,b],[part(t,"除外")])
        l.verify(tree,SRC,t)
        for base,excluded in itertools.product([True,False,None],repeat=2):
            val=False if base is False or excluded is True else True if base is True and excluded is False else None
            self.assertIs(calc(tree,base,excluded),val)

    def test_negation(self):
        t="非甲"
        a=l.atom(SRC,"conditions",part(t,"甲"))
        tree=l.join("not",[a],[part(t,"非")])
        self.assertIsNone(calc(tree,None))
        self.assertFalse(calc(tree,True))
        self.assertTrue(calc(tree,False))

    def test_explicit_parentheses(self):
        for a,b,c in itertools.product([False,True],repeat=3):
            self.assertIs(calc(expr("（甲且乙）或者丙"),a,b,c),(a and b) or c)
            self.assertIs(calc(expr("甲且（乙或者丙）"),a,b,c),a and (b or c))
        self.assertIsNone(calc(expr("(甲且乙)或(丙且丁)"),True,None,False,True))
        self.assertTrue(calc(expr("甲或（乙且（丙或丁））"),True,None,None,None))

    def test_ambiguous_and_broken(self):
        for t in ("甲或乙且丙","甲、乙","甲或或乙","甲或者（乙","甲或者乙）","甲或（乙)","甲　乙",
                  "甲，乙","甲或甲","甲和乙","甲。或乙","甲；乙","甲且（乙丙）","甲除非乙","甲乙"):
            with self.subTest(t),self.assertRaises(Invalid):
                expr(t)

    def test_unknown_facts_rejected(self):
        t=expr("甲或乙")
        key=next(l.leaves(t))["key"]
        for f in ({key:1},{key:"true"},{"stray":False},[],None):
            with self.assertRaises(Invalid):
                l.truth(t,f)

    def test_rebinding(self):
        t="甲与乙，甲与乙。"
        k=lambda src,axis,s:l.atom(src,axis,s)["key"]
        original=part(t,"甲")
        ref=k(SRC,"conditions",original)
        self.assertNotEqual(k(SRC,"conditions",part(t,"甲",1)),ref)
        self.assertNotEqual(k({"unit_id":"other"},"conditions",original),ref)
        self.assertNotEqual(k(SRC,"actors",original),ref)

    def test_stale_literal_cue(self):
        text="甲或乙"
        for key in ("term","connector","source","identity","empty"):
            tree=expr(text)
            if key=="term":
                tree["args"][0]["span"][0]=-1
            if key=="connector":
                tree["cues"][0][2]="且"
            if key=="identity":
                tree["args"][0]["key"]="fake"
            if key=="empty":
                tree["args"].pop()
            with self.assertRaises(Invalid):
                l.verify(tree,SRC if key!="source" else {},text)

    def test_duplicates_and_injection(self):
        t=expr("甲或乙")
        for step in ("duplicate","extra"):
            x=deepcopy(t)
            if step=="duplicate":
                x["args"][1]=x["args"][0]
            else:
                x["authority"]=True
            with self.assertRaises(Invalid):
                l.verify(x,SRC,"甲或乙")

    def test_formula_bound(self):
        with self.assertRaises(Invalid):
            expr("（"*15+"甲或乙"+"）"*15)

    def test_numbered(self):
        t="具有下列情形之一的，应当办理：（一）甲；（二）乙或丙。"
        g,=heading(t)
        self.assertEqual((g["op"],len(g["members"])),("any",2))
        self.assertEqual(g["members"][-1][2],"乙或丙")

    def test_numbered_all(self):
        for cue in ("同时具备","同时满足","同时符合"):
            t=cue+"下列条件，方可申请：（一）甲；（二）乙。"
            g,=heading(t)
            self.assertEqual(g["op"],"all")

    def test_no_implicit_all(self):
        for head in ("具备下列条件","以下材料","有下列情形","无下列情形之一","不同时具备下列条件"):
            self.assertFalse(heading(head+"，应提交：（一）甲；（二）乙。"))

    def test_broken_enumerations(self):
        for suffix in ("（一）甲；（三）乙。","（一）甲（二）乙。","（一）甲；（二）甲。","（一）甲；（二）乙",
                       "（一）甲；（二）乙。另有情形。","（一）甲；（b）乙。","（二）甲；（三）乙。"):
            with self.subTest(suffix):
                self.assertFalse(heading("下列情况之一的，办理："+suffix))

    def test_period_inside_series(self):
        g,=heading("有下列情形之一的，应当报告：\n（一）甲。\n（二）乙；\n（三）丙。")
        self.assertEqual(len(g["members"]),3)


class Scope(unittest.TestCase):
    def test_single_recipient(self):
        t="负责方应当告知甲方（丧失资格的除外）和乙方。"
        card=dict(id="test",event=dict(exceptions=[part(t,"丧失资格的除外")],
                                     focus=part(t,"告知"),recipients=[part(t,x) for x in ("甲方","乙方")]))
        x,=l.local_exceptions(SRC,t,card)
        self.assertEqual(x["exception"]["span"][2],"丧失资格的")
        k=x["exception"]["key"]
        for trigger,value in itertools.product((True,None,False),repeat=2):
            self.assertIs(l.target_applicability(x,x["peer"]["key"],trigger,{k:value}),trigger)
            expected=False if trigger is False or value is True else True if trigger is True and value is False else None
            self.assertIs(l.target_applicability(x,x["target"]["key"],trigger,{k:value}),expected)
        with self.assertRaises(Invalid):
            l.target_applicability(x,"foreign",True,{k:True})

    def test_trailing_ambiguity(self):
        for t in ("告知甲方和乙方（注销的除外）","告知甲方（注销的除外）或者乙方","告知甲方和乙方，但注销的除外"):
            card=dict(id="test",event=dict(exceptions=[part(t,"注销的除外")],focus=part(t,"告知"),
                                           recipients=[part(t,x) for x in ("甲方","乙方")]))
            self.assertFalse(l.local_exceptions(SRC,t,card))

    def test_qualified_global(self):
        for text,exception in (("除测试外，甲应当提交。","除测试外"),("甲应当提交，但测试除外。","测试除外")):
            card=dict(id="test",event=dict(exceptions=[part(text,exception)],modal=part(text,"应当"),
                                          focus=part(text,"提交")))
            e=l.global_exception(SRC,text,card,[card])
            self.assertEqual((e["axis"],e["exception"]["span"][2]),("rule","测试"))
            self.assertIsNone(l.global_exception(SRC,text,card,[card,card]))

    def test_cues_without_actions_are_only_signals(self):
        t="除非事先同意，否则不得办理。"
        self.assertIn("exception",[x["kind"] for x in l.signals(t,[])])
        self.assertEqual(l.recognize(SRC,t,[],[]),({},{},{}))


if __name__=="__main__":
    unittest.main()

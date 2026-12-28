import unittest
from pydantic import ValidationError

from qa_dev.facts import Turn, extract, merge


def parse(message, pending=(), **facts):
    return extract(Turn(message=message, revision=1, facts=facts), pending)


class ChineseConditions(unittest.TestCase):
    def test_suspected_is_unknown(self):
        d = parse("境内运输机场的维修单位发现一架航空器疑似受到外来物损伤。能确定必须在12小时内报告吗？")
        self.assertEqual(d.values, {"domestic":True, "confirmed":None})
        self.assertEqual(parse("目前尚未确认").values, {"confirmed":None})
        self.assertEqual(parse("已排除外来物损伤").values, {"confirmed":False})
        self.assertEqual(parse("已确认不是外来物损伤").values, {"confirmed":False})

    def test_negations_win(self):
        d = parse("不是境内，是境外。未达到报告标准，非紧急事件，不涉及空管单位。")
        self.assertFalse(d.conflicts)
        self.assertEqual(d.values, dict(domestic=False, emergency=False, is_atc=False, reportable=False))
        self.assertEqual(parse("尚未确定是否属于紧急事件").values, {"emergency":None})
        self.assertEqual(parse("不确定是否涉及空管").values, {"is_atc":None})
        self.assertEqual(parse("不在境外").values, {"domestic":True})

    def test_questions_are_not_confirmations(self):
        for question in ["是否已确认损伤？", "是否符合报告标准？", "属于紧急事件吗？",
                         "是境内还是境外？","可能是紧急事件","涉及空管吗？"]:
            with self.subTest(q=question):
                self.assertEqual(parse(question).values, {})

    def test_atomic_conflict(self):
        original = {"facts":{"domestic":True}, "basis":{}}
        d = parse("发生在境外，已确认", domestic=True)
        self.assertEqual(d.conflicts, {"domestic"})
        self.assertEqual(merge(original, d, 2), (original["facts"], {}))
        self.assertTrue(parse("非紧急事件，紧急事件").conflicts)

    def test_withdraw_and_correct(self):
        f,b = merge({}, parse("境内，已确认，符合报告标准，属于紧急事件，不涉及空管。"), 1)
        self.assertEqual(f, dict(domestic=True, confirmed=True, reportable=True, emergency=True, is_atc=False))
        f,b = merge(dict(facts=f,basis=b), parse("更正，地点改为境外", confirmed=None), 2)
        self.assertEqual(b["reportable"]["turn"], 1)
        self.assertEqual(b["domestic"], {"turn":2, "phrase":"境外"})
        self.assertFalse(f["domestic"])
        self.assertNotIn("confirmed", f)

    def test_bare_polarity_only_one_open_field(self):
        self.assertTrue(parse("是", ["confirmed","reportable"]).ambiguous)
        self.assertTrue(parse("是").ambiguous)
        self.assertEqual(parse("不是。", ["is_atc"]).values, {"is_atc":False})

    def test_schema(self):
        for data in [{"message":" "},{"facts":{"confirmed":1}}, {"facts":{"scope_mismatch":True}},
                     {"revision":True},{"facts":{"unknown":False}},{"ref":"E0"},{"approved":True}]:
            with self.subTest(data=data),self.assertRaises(ValidationError):
                Turn(**({"message":"是","revision":0}|data))

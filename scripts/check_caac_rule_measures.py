"""Exposure-aware tests for count, calendar and aviation-specific units."""
import unittest
from caac_source_graph import Invalid
import caac_rule_measures as em
from caac_rule_quantity import compare


def one(t):
    items,h=em.discover(t)
    if h or len(items)!=1:
        raise AssertionError((t,h,items))
    return items[0]


class More(unittest.TestCase):
    def test_rate_ceiling(self):
        for t in ("每三年上调不超过一次","每三年最多调整一次","每三年至多飞行１次"):
            x=one(t)
            self.assertEqual(x["kind"],"frequency")
            self.assertEqual(x["period"]["value"],"3")
            self.assertEqual(x["limits"][0]["op"],"lte")
            self.assertIsNone(compare(x,1,"次"))
            self.assertTrue(compare(x,1,"次",period=x["period"]))
            self.assertFalse(compare(x,2,"次",period=x["period"]))

    def test_one_record_only(self):
        x=one("原则上每4年变更不超过1次")
        self.assertIn("qualified_default",x["issues"])
        self.assertEqual(x["span"][2],"每4年变更不超过1次")

    def test_minimum_not_lost(self):
        self.assertEqual(one("至少每四年开展一次")["limits"][0]["op"],"gte")
        self.assertEqual(one("每年应当复核")["limits"],[])

    def test_lookback_is_not_future(self):
        x=one("根据前五年价格变化")
        self.assertEqual(x["kind"],"coverage")
        self.assertIsNone(compare(x,3,"年"))
        self.assertEqual(one("在检查前5日内完成")["kind"],"before_window")

    def test_person_count(self):
        for t in ("至少应当包括2名及以上","不得少于两名","至少配备２人","不少于二名及以上","二名以上"):
            x=one(t)
            self.assertEqual(x["limits"][0]["unit"],"人")
            self.assertTrue(compare(x,2,"人"))
            self.assertFalse(compare(x,1,"人"))

    def test_invalid(self):
        for t in ("至少一名及以下","不得不少于2班","不超过2.5班","不得超过7班/日","每年十三月的第1日",
                  "每年二月的第三十一日","每年一月的第三十二个工作日","超过8个循环左右","无须至少3名",
                  "不超过3人以上","不超过3架次/日","不少于2飞行小时/人"):
            with self.subTest(t):
                self.assertFalse(em.discover(t)[0])

    def test_units(self):
        for unit in ("班","飞行小时","循环","飞行循环","航段","架次"):
            x=one("不超过12"+unit)
            self.assertEqual(x["limits"][0]["unit"],unit)
            with self.assertRaises(Invalid):
                compare(x,6,"小时")

    def test_interchange_does_not_make_up_lower_limit(self):
        for s in ("至少20飞行小时或者5循环","不少于20飞行小时或5个循环"):
            a,b=em.discover(s)[0]
            self.assertEqual(a["limits"][0]["op"],"gte")
            self.assertEqual(b["limits"][0]["op"],"stated_value")
            self.assertIsNone(compare(b,6,"循环"))
            self.assertIn("missing_shared_operator",b["issues"])
            self.assertEqual(a["connector"],b["connector"])

    def test_suffix(self):
        self.assertEqual(one("10飞行小时及以上")["limits"][0]["op"],"gte")
        self.assertEqual(one("3班次以下")["limits"][0]["op"],"lte")

    def test_calendar(self):
        x=one("每年六月和次年二月的第二个工作日")
        self.assertEqual([(m["year_offset"],m["month"]) for m in x["months"]],[(0,6),(1,2)])
        self.assertEqual(x["limits"][0]["op"],"ordinal")
        self.assertIsNone(compare(x,2,"工作日"))
        self.assertIn("calendar_basis_required",x["issues"])

    def test_calendar_and_deadline_can_coexist(self):
        o,h=em.discover("每年二月的第2个工作日检查，自检查之日起10日内报告。")
        self.assertEqual([i["kind"] for i in o],["calendar","within"])
        self.assertFalse(h)

    def test_one_unsupported_does_not_drop_neighbor(self):
        o,h=em.discover("人数至少为2.5名，最多5个飞行循环。")
        self.assertEqual(len(o),1)
        self.assertTrue(h)
        self.assertEqual(o[0]["limits"][0]["unit"],"飞行循环")


if __name__=="__main__":
    unittest.main()

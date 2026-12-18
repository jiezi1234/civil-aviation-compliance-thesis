"""Adversarial unit, scope and boundary checks using invented examples."""
import unittest
from decimal import Decimal
import caac_rule_quantity as q
from caac_source_graph import Invalid,span


def one(text):
    found,held=q.discover(text)
    if len(found)!=1 or held:
        raise AssertionError((text,found,held))
    return found[0]


class Exact(unittest.TestCase):
    def test_operators(self):
        for w,op in q.OPS.items():
            with self.subTest(w):
                word="30米"+w if w in ("以内","以上","以下") else w+"30米"
                x=one(word)
                self.assertEqual(x["span"][2],word)
                b,=x["limits"]
                self.assertEqual((b["op"],b["value"],b["unit"],b["cue"][2]),(op,"30","米",w))

    def test_all_boundaries(self):
        for t,expected in (("大于",[False,False,True]),("不低于",[False,True,True]),
                           ("低于",[True,False,False]),("不超过",[True,True,False]),
                           ("等于",[False,True,False])):
            obs=one(t+"３．２０米")
            self.assertEqual([q.compare(obs,v,"米") for v in ("3.19999999","3.20","3.20000001")],expected)

    def test_one_source_of_direction(self):
        for text,pair in (("不得少于20小时",("少于","GE")),("不低于20小时",("低于","GE")),
                          ("不超过10日",("超过","LE")),("不小于5米",("小于","GE")),
                          ("低于15米",("低于","LT")),("高于1米",("高于","GT"))):
            term,code=pair
            i=text.index(term)
            self.assertEqual(q.direct_code(one(text),[i,i+len(term),term]),code)
            self.assertIsNone(q.direct_code(one(text),[len(text)-1,len(text),text[-1]]))

    def test_repeated_and_fullwidth(self):
        t='培训不少于１０个学时，另行考核不少于１０个学时。'
        obs,h=q.discover(t)
        self.assertEqual((len(obs),h),(2,[]))
        self.assertNotEqual(obs[0]['span'],obs[1]['span'])
        for x in obs:
            span(t,*x["span"])
            self.assertEqual(x["limits"][0]["value"],"10")
            self.assertEqual(x["limits"][0]["unit"],"学时")

    def test_chinese(self):
        for raw,n in (("二十",20),("两",2),("一百零九",109),("二千一百零三",2103),
                      ("二万零五",20005),("十一",11),("十九万",190000)):
            self.assertEqual(q.number(raw),Decimal(n))
        for raw in ("一百二","二十五六","五六","万","十一十","01","000","-1","负三","半","〇〇五","两两"):
            with self.assertRaises(Invalid):
                q.number(raw)

    def test_no_partial_substrings(self):
        for t in ("不得不少于10小时","负10米以下","禁止超过30米","一百二元以下","不超过20米/秒",
                  "不高于10公里／小时","不少于60小时以上","1至3万元以下","超过1,000小时",
                  "年满18周岁","3月1日前","至少两年六个月","超过3小时30分钟","一年6个月内",
                  "非不少于1小时","高于约3米","少于30.5人","超过10%±5%","超过二十米左右",
                  "不小于等于2米","不超过3小时半","不足1.5小时至3小时","每年1至2次","低于 或 等于10米"):
            with self.subTest(t):
                self.assertFalse(q.discover(t)[0])

    def test_ambiguous_does_not_discard_neighbor(self):
        obs,h=q.discover("距离不超过100米/秒，人数不少于3人。")
        self.assertEqual([x["span"][2] for x in obs],["不少于3人"])
        self.assertTrue(h)

    def test_no_fake_limit_from_timing(self):
        for s in ("立即","第一时间内","及时","不定期","通常","应当定期完成","第六十条"):
            self.assertEqual(q.discover(s),([],[]))

    def test_no_cross_unit_inference(self):
        for raw,unit in (("不少于30个学时","小时"),("不超过30小时","学时"),("不得超过2日","工作日"),
                         ("至少30天","月"),("低于3米","厘米"),("最多10人","次")):
            with self.assertRaises(Invalid):
                q.compare(one(raw),10,unit)

    def test_observation_type(self):
        x=one("大于2米")
        self.assertIsNone(q.compare(x))
        for v in ("-1",False,True,float("nan"),2.0,"NaN","inf"," 5","１２","1e1","-0.0",
                  "1.000000001",[],{},""):
            with self.assertRaises(Invalid):
                q.compare(x,v,"米")
        with self.assertRaises(Invalid):
            q.compare(one("不少于1人"),"1.5","人")

    def test_intervals(self):
        t=one("处1.5 万元以上3 万元以下的罚款。")
        self.assertEqual(t["kind"],"interval")
        self.assertEqual([q.compare(t,n,"元") for n in (14999,15000,30000,30001)],[False,True,True,False])
        self.assertIn("endpoint_basis_review",t["issues"])
        self.assertFalse(q.discover("4万元以上2万元以下")[0])
        self.assertFalse(q.discover("2日以上3年以下")[0])

    def test_money_decimals(self):
        self.assertEqual(q.amount("１．２３４５","万元"),("12345","元"))
        self.assertEqual(q.amount("1000000000000010.12345678","亿元"),("100000000000001012345678","元"))

    def test_pre_event_not_deadline(self):
        f=one("应当在试验前２０分钟办理")
        self.assertEqual((f["kind"],f["anchor"][2]),("before_offset","在试验前"))
        self.assertIsNone(q.compare(f,21,"分钟",anchor=f["anchor"]))
        self.assertEqual(one("应当在试验前２０分钟内办理")["kind"],"before_window")

    def test_missing_anchor(self):
        x=one("在2小时内报送")
        self.assertIn("anchor_missing",x["issues"])
        self.assertIsNone(q.compare(x,1,"小时"))

    def test_anchor_binding(self):
        x=one("自收件之日起15个工作日内办结")
        self.assertEqual(x["anchor"][2],"自收件之日起")
        self.assertIsNone(q.compare(x,15,"工作日"))
        self.assertTrue(q.compare(x,15,"工作日",anchor=x["anchor"]))
        self.assertFalse(q.compare(x,16,"工作日",anchor=x["anchor"]))
        with self.assertRaises(Invalid):
            q.compare(x,14,"工作日",anchor=[0,2,"收件"])

    def test_period_threshold(self):
        for s in ("至少每三年开展一次","每3年开展至少1次","每三年至少举行一次"):
            item=one(s)
            self.assertEqual(item["period"]["value"],"3")
            self.assertEqual(item["period"]["unit"],"年")
            self.assertIsNone(q.compare(item,1,"次"))
            self.assertTrue(q.compare(item,1,"次",period=item["period"]))
            self.assertFalse(q.compare(item,0,"次",period=item["period"]))
            with self.assertRaises(Invalid):
                q.compare(item,1,"次",period=dict(item["period"],value="4"))

    def test_stated_is_not_minimum(self):
        x=one("每年召开一次")
        self.assertEqual(x["limits"][0]["op"],"stated_count")
        self.assertIsNone(q.compare(x,2,"次",period=x["period"]))
        self.assertEqual(one("每年组织的报告")["limits"],[])

    def test_time_and_count(self):
        obs,h=q.discover("每年至少开展一次，累计时间应当不少于四十个小时。")
        self.assertEqual([v["limits"][0]["unit"] for v in obs],["次","小时"])
        self.assertFalse(h)

    def test_qualifier_guard(self):
        self.assertIn("qualified_default",one("一般不超过20个字")["issues"])
        self.assertIn("shared_quantity",one("至少租赁或购买1架")["issues"])

    def test_time_not_truncated_to_nearest_digit(self):
        self.assertFalse(q.discover("一年零三个月内")[0])
        self.assertEqual(one("甲所在部门应当自上报之日起30日内完成")["anchor"][2],"自上报之日起")

    def test_normalized_currency_units_are_precise(self):
        x=one("一万元以上三万元以下")
        self.assertEqual([v["value"] for v in x["limits"]],["10000","30000"])


if __name__=="__main__":
    unittest.main()

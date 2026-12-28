"""Conservative event, form and system joins. No document IDs, clause numbers or answer keys."""
from collections import defaultdict
import re

from .cross_index import Link, match_proof


TRIGGER = re.compile(r"确认为(?P<event>[\u4e00-\u9fff]{4,30}事件)且符合报告标准的[^。；\n]{0,48}报告[^。；\n]*")
PROCEDURE = re.compile(r"确认(?:与|和)报告(?P<event>[\u4e00-\u9fff]{4,30}事件)")
ALIAS = re.compile(r"《(?P<full>[^《》\n]{3,30}确认表)》[（(][^）)\n]{0,20}以下简称《(?P<short>[^《》\n]+)》[）)]")
SUBMIT = re.compile(
    r"依据《(?P<short>[^《》\n]{1,25})》[^。；\n]{0,20}按照规定的时限要求[^。；\n]{0,12}"
    r"[“《](?P<system>[^”》\n]{4,32}系统)[”》]\s*报送事件信息[^。；\n]{0,80}上传签字的《(?P=short)》")
CHANNEL = re.compile(r"(?P<form>[\u4e00-\u9fff]{4,24}报告表)应当使用(?P<system>[\u4e00-\u9fff]{4,32}系统)上报")
CLASS = re.compile(r"(?P<type>非?紧急事件)按照以下规定报告")
DUE = re.compile(r"(?P<type>非?紧急事件)发生后[^。；\n]{1,90}?\d+\s*小时内[^。；\n]{0,65}?填报(?P<form>[\u4e00-\u9fff]{4,24}报告表)")


def business(rows, rejected):
    triggers, definitions, submissions = defaultdict(list), defaultdict(list), []
    channels, deadlines = defaultdict(list), defaultdict(list)
    for row in rows.values():
        v, text = row["doc_version_id"],row["body_text"]
        for m in TRIGGER.finditer(text):
            triggers[m["event"]].append((row,m))
        for m in ALIAS.finditer(text):
            intro = PROCEDURE.search(text)
            if intro and intro.start()<m.start() and intro["event"].removesuffix("事件") in m["full"]:
                definitions[v,m["short"]].append((row,intro,m))
        submissions.extend((row,m) for m in SUBMIT.finditer(text))
        for m in CHANNEL.finditer(text):
            channels[v,m["form"]].append((row,m))
        for m in DUE.finditer(text):
            intro = CLASS.search(text)
            if intro and intro["type"]==m["type"] and intro.start()<m.start():
                deadlines[v,m["form"]].append((row,intro,m))

    # A reporting form is only linked to instructions for that form within its carrier.
    timing = defaultdict(list)
    for key, cases in deadlines.items():
        if len(channels[key])!=1:
            rejected["ambiguous_channel"] += len(cases)
            continue
        channel, send = channels[key][0]
        for row,intro,m in cases:
            urgent = intro["type"]=="紧急事件"
            timing[send["system"],urgent].append((row,intro,m,channel,send))
            if row["unit_id"] != channel["unit_id"]:
                yield Link(row["unit_id"],channel["unit_id"],"REFINES_PROCEDURE","form_channel",
                           "同版条文使用相同报告表全称，后条给出上报系统",
                           (match_proof(row,m,"填报材料"),match_proof(channel,send,"报送渠道")),
                           (("emergency",urgent),))

    # Never join across carriers on short names such as 《确认表》.
    for form,submit in submissions:
        definitions_in_file = definitions[form["doc_version_id"],submit["short"]]
        if len(definitions_in_file)!=1:
            rejected["ambiguous_form"] += 1
            continue
        definition, intro, alias = definitions_in_file[0]
        candidates = triggers[intro["event"]]
        if len(candidates)!=1:
            rejected["ambiguous_trigger"] += 1
            continue
        trigger,condition = candidates[0]
        if trigger["unit_id"] == form["unit_id"]:
            continue
        yield Link(trigger["unit_id"],form["unit_id"],"REFINES_PROCEDURE","event_form",
                   "事件全称相同，报送文件在同一版本中定义了确认表简称",
                   (match_proof(trigger,condition,"报告触发条件"),match_proof(form,submit,"具体报送程序"),
                    match_proof(definition,intro,"同名事件"),match_proof(definition,alias,"表单简称定义")),
                   (("confirmed",True),("reportable",True)))
        for urgent in (True, False):
            choices = timing[submit["system"],urgent]
            if len(choices)!=1:
                rejected["ambiguous_deadline"] += 1
                continue
            deadline, classification, due, channel, send = choices[0]
            if form["unit_id"]==deadline["unit_id"]:
                continue
            conditions = (("emergency",urgent),)
            if urgent:
                conditions += (("is_atc",False),)
            yield Link(form["unit_id"],deadline["unit_id"],"SPECIFIES_DEADLINE","system_time",
                       "报送系统全称相同，渠道条款中的报告表全称与分类时限条款一致",
                       (match_proof(form,submit,"报送系统及时限要求"),match_proof(deadline,due,"报送时限"),
                        match_proof(channel,send,"报告表与报送系统"),match_proof(deadline,classification,"事件类别")),
                       conditions)

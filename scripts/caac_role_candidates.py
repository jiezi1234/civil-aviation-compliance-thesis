"""Literal role candidates for one job, with exact occurrences and intact parent phrases."""
import re

import caac_actions as actions
import caac_prompt_pilot as p

FIELDS = dict(actors="执行", recipients="接收", conditions="条件", exceptions="例外",
              materials="材料", times="时间", qualifiers="限定")
ROLES = set(FIELDS.values()) | {"被处理", "对象", "协作", "渠道", "内容", "状态时间",
                                 "材料时间", "内层时间", "延续", "依据", "范围"}
PARTY = r"(?:单位|企业|机构|部门|公司|组织|个人|人员|申请人|持有人|承运人|经营人|生产厂家|管理局|管理人|机场|委员会|协会|运营人|驾驶员|成员|机长|局方|服务商)"
DOC = r"(?:书|证|证明|文件|材料|资料|报告|意见|申请|方案|表|单|清单|合同|手册|记录|台账|总簿|通知|通告|档案|设计|执照|凭证|函|图纸|副本|原件|复印件|文本|许可|》)"
JOIN = re.compile(r"或者|以及|并且|[、和及与或]")
NUMBER = r"[零〇一二两三四五六七八九十百千万\d]+"
DURATION = NUMBER + r"\s*(?:个\s*)?(?:工作日|日历日|小时|分钟|个月|月|年|天|日|周|秒|季度)"
CLOCK = re.compile(
    r"(?:于)?每年"+NUMBER+r"月"+NUMBER+r"日(?:以前|之前|前|后|起)?"
    r"|(?:自|在|从)[^。；，,\n：:]{1,52}?(?:之日起|之日|后|起)\s*"+DURATION+r"\s*(?:以内|内|前|后)"
    r"|(?:提前|最近|近|不少于|不超过|至少|不足|每)?"+DURATION+r"(?:以内|内|以前|前|以后|后|以上|以下)?"
    r"|立即|及时|迅速|尽快|定期|限期|继续|每(?:日|周|月|年|季度)")
DOCUMENT = re.compile(DOC + r"$")
PERSON = re.compile(PARTY + r"$")


def pieces(text, field):
    """Separate only complete sibling mentions. Never split inside a title or nested qualifier."""
    terminal = {"actors": PERSON, "recipients": PERSON, "materials": DOCUMENT}.get(field)
    if not terminal or (field == "materials" and text.startswith("《") and text.endswith("》") and text.count("《")==1):
        return [], []
    cuts = []
    depth = 0
    for match in re.finditer(r"[《》（）()【】]|"+JOIN.pattern, text):
        token = match[0]
        if token in "《（(【":
            depth += 1
        elif token in "》）)】":
            depth -= 1
        elif depth == 0 and terminal.search(text[:match.start()]) and not text[match.end():].startswith("其"):
            cuts.append(match)
    if not cuts or depth != 0:
        return [], []
    if field != "materials" and "的" in text[:cuts[0].start()]:
        return [], []
    parts = [(x,y) for x,y in zip([0]+[m.end() for m in cuts], [m.start() for m in cuts]+[len(text)])]
    if any(not terminal.search(text[x:y]) for x,y in parts):
        return [], []
    if field != "materials" and any(re.match(r"(?:所属|下属|授权|派出|指定)",text[x:y]) for x,y in parts):
        return [], []
    return parts, [m[0] for m in cuts]


def purpose(t, start, end, role):
    word = t[start:end]
    left = t[max(0,start-15):start]
    right = t[end:end+24]
    if role == "接收" and left.endswith(("会同","协同","配合","联合")):
        return "协作"
    if role == "时间":
        if word == "继续":
            return "延续"
        if re.match(r"(?:最近|近)",word) and re.match(r"[^，。；\n]{0,22}(?:报告|记录|证明|清单|材料)", right):
            return "材料时间"
        if re.search(r"(?:不足|以上|以下|少于|没有|未满)", word) or re.match(r"(?:还|仍)?(?:未|没有|不足)",right):
            return "状态时间"
    if role == "条件" and word.startswith(("根据","依据","依照")):
        return "依据"
    if role == "限定" and word.startswith(("通过","经由")):
        return "渠道"
    return role


def inventory(job, facts):
    src = p.targets(job)
    rows = [f for f in facts if f["fact"]["kind"] in actions.NORM and f.get("action") and
            f["status"] != "quarantine"]
    slots, terms, bundles = {}, {}, {}
    if any(f["job_id"] != job["job_id"] for f in facts):
        raise ValueError("Mixed jobs")

    def offer(key, x, y, hint, slot=None, parent=None):
        seg = src[key]
        text = seg["text"]
        if not 0 <= x < y <= len(text) or not text[x:y].strip():
            raise ValueError("Candidate outside target")
        loc = (key, x+seg["start"], y+seg["start"])
        item = terms.setdefault(loc, dict(target=key,start=loc[1],end=loc[2],text=text[x:y],
                                          hints=set(),seeds=set(),parents=set()))
        item["hints"].add(hint)
        if slot is not None:
            item["seeds"].add((slot,hint))
        if parent:
            item["parents"].add(parent)
        return loc

    for n, f in enumerate(rows, 1):
        key = f["target"]
        seg = src[key]
        t, off = seg["text"], seg["start"]
        act = f["action"]
        head = act["focus"]
        a, b = head["start"]-off, head["end"]-off
        if (f["unit_id"] != seg["unit_id"] or f["doc_version_id"] != seg["doc_version_id"] or
                not 0 <= a < b <= len(t) or t[a:b] != head["text"] or head["text"] != f["fact"]["focus"]):
            raise ValueError("Bad action location")
        slots[n] = dict(target=key, start=a+off, end=b+off, verb=head["text"], kind=f["fact"]["kind"],
                        action_id=act["action_id"], fact_id=f["fact_id"], branch=act.get("branch"))
        for field, hint in FIELDS.items():
            for i, text in enumerate(f["fact"][field]):
                locations = f["field_support"].get(f"{field}[{i}]",{}).get("locations",[])
                for x in actions.occurrences(t, text):
                    y = x+len(text)
                    seeded = (not locations or [x+off,y+off] in [list(pair) for pair in locations])
                    role = purpose(t,x,y,hint)
                    if role=="接收" and f["fact"]["kind"]=="后果":
                        role = "被处理"
                    parts, glue = pieces(text,field)
                    parent = offer(key,x,y,role,n if seeded and not parts else None)
                    if parts:
                        children = [offer(key,x+u,x+v,role,n if seeded else None,parent) for u,v in parts]
                        bundles[parent] = (children,glue)
                    if field == "materials":
                        title = re.fullmatch(r"(?:加盖|经|已|附有|由)[^《]{1,50}的(《[^》]+》)",text)
                        if title:
                            offer(key,x+title.start(1),y,role,n if seeded else None,parent)
                    if field == "times" and x and t[x-1]=="于" and re.match("每|[０-９0-9]",text):
                        offer(key,x-1,y,role,n if seeded else None,parent)
                    if field == "conditions" and text.startswith("根据") and text.endswith(("情况","情形")):
                        offer(key,x+2,y,"条件",n if seeded else None,parent)
    for key,seg in src.items():
        t = seg["text"]
        for match in CLOCK.finditer(t):
            x,y = match.span()
            offer(key,x,y,purpose(t,x,y,"时间"))
        for m in re.finditer(r"(?:^|[。；：，,）\n　])((?:对|对于|凡|如果|若|如有|当|因|在|申请|违反|发生|出现)[^，,；。：\n]{2,60})(?=[，,])",t):
            offer(key,*m.span(1),"条件")
        for m in re.finditer(r"(?:(?<=　)|(?<=[。；，,\n）])|^)((?!第[^，\n]{1,10}条)[^，。；：\n]{2,58}(?:的|时|后))(?=，)",t):
            offer(key,*m.span(1),"条件")
        for m in re.finditer(r"对[^，；。\n]{1,32}的[^，；。\n]{2,12}?(?=继续|进行|立即|予以)", t):
            offer(key,*m.span(),"条件")
        for m in re.finditer(r"会同([^，；。]{2,30})(?=，)",t):
            offer(key,*m.span(1),"协作")
        for m in re.finditer(r"(?:通过|经由)(?!后)([^，；。]{1,25}?)(?=提出|提交|报送|上传|办理|申请|报告)",t):
            offer(key,*m.span(),"渠道")
        for m in re.finditer(r"(?:(?<=向)|(?<=由))([^，。；\n]{1,32}?"+PARTY+r")(?=提出|提交|报送|上报|申请|报告|实施|负责|检查|发出|颁发|出具|公告)",t):
            offer(key,*m.span(1),"接收" if t[m.start()-1]=="向" else "执行")
        for m in re.finditer(r"《[^》\n]{1,90}》", t):
            offer(key,*m.span(),"材料")
    ids = {key:i for i,key in enumerate(sorted(terms),1)}
    candidates = {}
    for loc, item in terms.items():
        item["hints"] = sorted(item["hints"])
        item["seeds"] = [list(x) for x in sorted(item["seeds"])]
        item["parents"] = sorted(ids[x] for x in item["parents"])
        candidates[ids[loc]] = item
    groups = []
    for loc,(children, glue) in sorted(bundles.items()):
        disj = [g in ("或","或者") for g in glue]
        logic = "any" if all(disj) else "all" if not any(disj) else "review"
        groups.append(dict(parent=ids[loc], children=[ids[x] for x in children], connectors=glue, logic=logic))
    return dict(slots=slots, candidates=candidates, groups=groups)

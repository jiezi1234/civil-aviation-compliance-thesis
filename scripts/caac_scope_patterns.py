"""Evidence-bounded syntax for subject changes and branches of a common sanction."""
import re
from dataclasses import dataclass

from caac_action_scope import evidence

MODAL=r"(?:应当|必须|可以|不得|无需|不必|禁止|须|有权)"
PARTY=r"(?:机构|部门|单位|企业|公司|机关|委员会|管理局|承运人|托运人|经营人|申请人|工作人员|人员|学员|专家|旅客|当事人|受害人)"
AGENCY=r"(?:[\u4e00-\u9fff]{1,22}(?:部门|机关|机构|管理局|委员会)|局方)"
PERIOD=re.compile(r"每(?:年|月|季(?:度)?|周|日|[一二三四五六七八九十\d]+(?:年|月|周|日))(?:不定期|定期|至少|均|应当)?")
EVENT=re.compile(r"演练|培训|检查|评估|考核|审查|检验|测试|会议|演习")
STOP=re.compile(r"[；;：:\r\n！？!?]|但是|另由|改由|转由|交由|委托|除外|若|如果|否则|除非|责令")
ALIAS=re.compile(r"(?P<name>[^（(，,。；;]{2,32}?"+PARTY+r")（以下简称[^（）]{2,16}）")
SIDE=re.compile(r"（(?P<actor>[\u4e00-\u9fff]{1,16}?(?:专业|部门|单位|机构|委员会|人员))"
                r"(?P<cue>单独|分别|独立|自行|另行|负责)(?P<body>[^（）。，；;\n]{2,50})）")
QUALIFIED=re.compile(r"[^。；;：:\r\n]{3,56}的(?:专家|代表|人员|评审员|申请人|驾驶员|教员|委员)")
REFERENCE=re.compile(r"(?:该|上述|前述)(?:专家|人员|学员|教员|委员|代表|申请人|单位|机构|企业|公司|承运人)")
PARTICIPANT=re.compile(r"(?:有关|相关|各)?[\u4e00-\u9fff]{0,14}?"+PARTY)
VIOLATOR=re.compile(r"(?P<party>[\u4e00-\u9fff]{0,18}?"+PARTY+r")"
                    r"(?=违反|涂改|伪造|变造|倒卖|擅自|未(?:按|经|履行)|拒绝|隐瞒|提供虚假|非法|出租|出借)")
LEGAL=re.compile(r"但(?:是)?[，,]?(?P<term>(?:法律|行政法规|法规|规章|《[^》]{1,38}》)"
                 r"(?:[、和或](?:法律|行政法规|法规|规章|《[^》]{1,38}》))*(?:另)?有规定的)"
                 r"[，,](?:从其规定|依照其规定|按照其规定执行)[。.]?\s*$")
SEVERE=re.compile(r"(?:情节|后果)(?:较重|严重|特别严重)的|逾期(?:仍)?未改正的")
ACCIDENT=re.compile(r"(?:因此|因而)?造成(?:严重)?(?:事故|后果)(?:且(?P<party>[^，。；;\n]{2,18})负有责任)?的")
CRIME=re.compile(r"(?:涉嫌|构成)犯罪的")
DEST=re.compile(r"向(?P<dest>[^，,。；;：:\n]{0,24}(?:公安机关|司法机关|监察机关|人民检察院|执法机关))$")
PENALTIES={"责令","给予","警告","处","处以","罚款","并处","没收","暂扣","吊销","撤销","取缔","移送","责令改正"}
CLOSE=re.compile(r"[。！？!?\r\n]")
CN=re.compile(r"[，,]")


def term(seg,x,y):
    if not seg["start"]<=x<y<=seg["end"]:
        raise ValueError("Out-of-target evidence")
    return evidence(seg,x-seg["start"],y-seg["start"])


def capture(seg,match,key,offset):
    return term(seg,offset+match.start(key),offset+match.end(key))


def bare_chain(seg,start,end,heads):
    """Only the selected action words and coordination markers may fill this interval."""
    if not heads or start!=heads[0]["start"] or end!=heads[-1]["end"]:
        return False
    off=seg["start"]
    for h,nxt in zip(heads,heads[1:]):
        gap=seg["text"][h["end"]-off:nxt["start"]-off]
        if not re.fullmatch(r"[、，,]|并且|或者|以及|和|及|并|或|同时|并予以",gap):
            return False
    return True


def recurring(seg,left,right):
    """Return the two time cues and the shared object, never infer from proximity alone."""
    if left["text"]!=right["text"] or left["text"] not in ("组织","开展","实施","举行","进行"):
        return None
    t,off=seg["text"],seg["start"]
    a,b=left["start"]-off,right["start"]-off
    if not 0<=a<b<=len(t) or b-a>175 or STOP.search(t[a:b]):
        return None
    x=re.search(PERIOD.pattern+"$",t[:a])
    y=re.search(r"(?<=。)"+PERIOD.pattern+"$",t[:b])
    if not x or not y:
        return None
    parts=t[a:y.start()].split("。")
    if (len(parts) not in (2,3) or parts[-1] or re.search(MODAL+r"|由|另行",parts[0])
            or re.search(r"[，,][^，,。]{0,15}"+PARTY+r"(?:负责|另|组织|实施|开展|自行)",parts[0])):
        return None
    first=parts[0].split("，")[0][len(left["text"]):]
    final=re.split(r"[，,。；;：:\n]",t[b+len(right["text"]):])[0]
    one,two=EVENT.search(first),EVENT.search(final)
    if not one or not two or one[0]!=two[0]:
        return None
    # Require a common content phrase as well as the event type.
    base=re.sub(r"^(?:至少)?[一二三四五六七八九十\d]+次","",first[:one.start()])
    base=re.sub(r"(?:综合性|综合|专项|单项|联合|例行|定期)$","",base)
    if len(base)<3 or not final.startswith(base):
        return None
    if len(parts)==3:
        middle=parts[1]
        if (not re.fullmatch(r"[^，,。]{0,10}"+one[0]+r"可以(?:与|和)[^，,。]{1,36}(?:合并实施|合并开展|一并进行)",middle)
                or not first.endswith(middle.split("可以")[0])
                or re.search(PARTY+r"(?:应当|负责|可以|必须)|(?:另由|改由|由|组织|实施单位)",middle)):
            return None
    return (capture(seg,x,0,off),capture(seg,y,0,off),
            term(seg,left["end"],left["end"]+one.end()),term(seg,right["end"],right["end"]+two.end()))


@dataclass(frozen=True)
class Branch:
    kind: str
    cue: dict | None
    proof: dict
    heads: list
    destination: dict | None = None


def common_trigger(seg,head,conditions,agency):
    """Require an attested violation immediately before 由 + the single enforcing agency."""
    if not agency or not re.fullmatch(AGENCY,agency["text"]) or agency["end"]!=head["start"]:
        return None
    t,off=seg["text"],seg["start"]
    end=agency["start"]-2
    if end<=off or t[end-off:agency["start"]-off] not in ("，由",",由"):
        return None
    parts=sorted(conditions,key=lambda c:c["start"])
    if not parts or len(parts)>2 or parts[-1]["end"]!=end:
        return None
    if len(parts)==2 and (not re.search(r"违反[^，,。；;]{1,45}(?:条|款|项|规定)$",parts[0]["text"])
            or parts[0]["end"]+1!=parts[1]["start"] or not CN.fullmatch(t[parts[0]["end"]-off])
            or not parts[1]["text"].startswith(("对","未","不","在","擅自","有","将"))):
        return None
    full=term(seg,parts[0]["start"],end)
    person=VIOLATOR.match(full["text"])
    if (not person or not full["text"].endswith("的") or STOP.search(full["text"])
            or re.search(r"以及|和|与|或|及其|会同|根据|按照|应当|由|但是",person["party"])):
        return None
    return full,capture(seg,person,"party",full["start"])


def sanctions(seg,heads,common,party):
    """Parse only a complete, locally evidenced chain. A new agency or unknown branch stops it."""
    text,off=seg["text"],seg["start"]
    if not heads or any(h["text"] not in PENALTIES for h in heads):
        return None
    start=heads[0]["start"]
    rest=text[start-off:]
    rule=LEGAL.search(rest)
    exception=None
    if rule and rule.start() and rest[rule.start()-1]=="。":
        exception=(capture(seg,rule,"term",start),capture(seg,rule,0,start))
        rest=rest[:rule.start()]
    if not rest.endswith("。") or not rest[:-1] or not common["end"]<start:
        return None
    branches=[]
    for match in re.finditer(r"([^。；;\n]+)([。；;])",rest):
        if match.start()!=(branches[-1].proof["end"]-start if branches else 0):
            return None
        body=match[1]
        proof=capture(seg,match,0,start)
        items=[h for h in heads if proof["start"]<=h["start"]<h["end"]<=proof["end"]]
        if not items or re.search(r"由|转交|责成|应当|不得|必须|可以|委托|除外|另有|但(?:是)?|"
                                  +AGENCY+r"(?:负责|予以|决定|另行)",body):
            return None
        cue=dest=None
        kind="base"
        if branches:
            m=CN.search(body)
            if not m:
                return None
            cue=term(seg,proof["start"],proof["start"]+m.start())
            c=cue["text"]
            accident=ACCIDENT.fullmatch(c)
            if SEVERE.fullmatch(c):
                kind="severity"
            elif accident and accident["party"] in (None,party["text"]):
                kind="accident"
            elif CRIME.fullmatch(c):
                kind="crime"
            else:
                return None
            if branches[-1].proof["text"].endswith("。") and kind!="crime":
                return None
            lead=text[cue["end"]+1-off:items[0]["start"]-off]
            if kind=="crime":
                d=DEST.search(lead)
                if (not d or [x["text"] for x in items]!=["移送"] or
                        not re.fullmatch(r"(?:依法|依照[^，,。]{1,24}规定|按照[^，,。]{1,24}规定)?",lead[:d.start()])):
                    return None
                dest=capture(seg,d,"dest",cue["end"]+1)
            elif not re.fullmatch(r"(?:依法|并|同时|予以)?",lead):
                return None
        if any(x["text"]=="移送" for x in items) and not dest:
            return None
        branches.append(Branch(kind,cue,proof,items,dest))
    if (len(branches)<2 or [x for b in branches for x in b.heads]!=heads or
            branches[-1].proof["end"]!=start+len(rest) or
            len(set(b.kind for b in branches))!=len(branches)):
        return None
    return branches,exception

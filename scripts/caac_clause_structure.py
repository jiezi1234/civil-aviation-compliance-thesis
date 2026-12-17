"""Source-only structure pass. Positions are Unicode, unit-relative, end-exclusive."""
import re
import unicodedata

import caac_condition_groups as lists
import caac_action_scope as sc

MOD=r"(?:应当|可以|必须|不得|严禁|禁止|应|须|有权|可)"
HARD=re.compile(r"[。！？\n]|(?<!\d)\.(?!\d)")
COLON=re.compile(r"[：:]\s*(?=[（(])")
DUTY=re.compile(MOD+r"(?:[^。；;：:\n]{0,75}?(?:采取|遵守|履行|执行|承担|落实|行使|享有|完成|实施)"
                r"(?:以下|下列)(?:职责|措施|义务|程序|权利|权力|权限|要求|任务|规定|工作|事项))?$")
CONTENT=re.compile(r"(?:包括|包含|载明|列明|规定|记载)(?:以下|下列)(?:内容|要素|信息|项目|材料|文件|事项|数据)$")
ESCALATION=re.compile(r"(?:情节(?:特别)?严重|逾期(?:仍)?未改正|构成犯罪|造成严重后果)的[，,]")
AUTHORITY=re.compile(r"^\s*(?:第[\d.一二三四五六七八九十百零]+条\s*)?"
                     r"(?P<agency>[\u4e00-\u9fff]{2,22}?(?:机关|机构|部门|管理局|局))对"
                     r"(?P<prior>(?P<party>[\u4e00-\u9fff]{0,12}?(?:单位|当事人|申请人|报告人|企业|经营人|承运人|人员))"
                     r"(?:主动|如实|及时|自愿|依法|积极)[^。；;，,\n]{2,45})[，,](?:如果|若|如)?$")
CHOICE=re.compile(r"(?P<modal>可以|可|应当|依法)(?P<verbs>(?:从轻|减轻|从重|免于|免予|不予)"
                  r"(?:(?:、|或者|或)(?:从轻|减轻|从重|免于|免予|不予))*)(?:行政)?处罚(?=$|[，,；;])")
ORDER=re.compile(r"限期改正|责令|予以|给予|警告|处以|并处|吊销|暂扣|撤销|处(?=人民币|[一二三四五六七八九十百千万\d])")
UNIT=r"(?:平方千米|平方米|平方公里|㎡|m(?:2|²)|千米|公里|米|英尺|厘米|毫米|分钟|小时|个工作日|日|天|年|%|％)"
LIMIT=re.compile(r"(?P<modal>应当|应|须|必须)(?P<op>不(?:小于|大于|低于|高于|少于|多于|超过))"
                 r"(?P<quantity>\s*(?P<n>\d+(?:[.．]\d+)?)\s*(?P<unit>"+UNIT+r"))(?=[，,。；;、\n]|$)")
NOMINAL=re.compile(r"(?P<noun>复核|检查|审查|审核|检验|审计|核查|评估|验收|审定)"
                   r"(?P<modal>应当|必须|应)(?:依据|按照|依照|根据)[^，,。；;：:\n]{1,68}?"
                   r"(?P<verb>实施|办理|进行|开展|执行)(?=[，,。；;：:\n]|$)")
WARN=re.compile(r"(?:予以|给予)(?P<verb>警告)(?=[，,。；;：:、\n]|$)")
REGULATORY=re.compile(r"(?:暂停|停止)(?:受理|审批|核发|颁发|办理)(?=[\u4e00-\u9fff《])")
RELIEF=re.compile(r"(?P<modal>无需|无须|不必)(?P<verb>参加|申请|提交|提供|办理|取得|接受|缴纳)")
RESULT=re.compile(r"(?P<verb>消除|恢复|赔偿|停止|排除)(?:影响|名誉|损失|侵害|妨碍)(?=[，,。、；;]|$)")
# These complements are governed by the preceding predicate. The inner participant
# cannot be inferred to be the governing actor.
EMBED=re.compile(r"(?P<outer>推荐|允许|委托|指派|授权|要求|责令)(?P<obj>[^，,。；;：:\n]{0,38}?"
                 r"(?:人员|学员|申请人|当事人|其|他人|单位|机构|企业))"
                 r"[，,]?(?:向(?:局方|[^，,。；;：:\n]{1,15}?(?:机关|部门|机构|局)))?"
                 r"(?P<inner>申请|提交|提供|说明|报告|办理|实施|参加|执行|改正)")


def within(container,term):
    return container["start"]<=term["start"]<term["end"]<=container["end"]


def at(seg,a,b):
    return sc.evidence(seg,a,b)


def start_of(t,x):
    return max((m.end() for m in HARD.finditer(t,0,x)),default=0)


def hints(seg):
    """Classify list *function* separately from the logical operator of its members."""
    t=seg["text"]
    for marker in COLON.finditer(t):
        end=marker.start()
        lo=start_of(t,end)
        start=lo
        if not t[lo:end].strip():
            continue
        items=lists.numbered(seg,end)
        hits=list(lists.TRIGGER.finditer(t,lo,end))
        text=t[lo:end]
        kind,logic="unknown","unresolved"
        cue=None
        if CONTENT.search(text):
            kind="content"
        elif DUTY.search(text):
            kind="duties"
        elif len(hits)==1:
            h=hits[0]
            # The preceding semicolon is a boundary unless it introduces a
            # severity branch of this same heading.
            start=max([lo]+[m.end() for m in re.compile(r"[；;]").finditer(t,lo,h.start())])
            cue=at(seg,*h.span())
            one=bool(h["one"] or h["any"])
            both=bool(h["both"] or (h["all"] or "").startswith("同时"))
            after=t[h.end():end]
            clauses=re.split(r"[；;]",after)
            unsafe=(re.search(r"(?:除非|除|没有|未|无|不|非|不予)$",t[start:h.start()]) or
                    re.search(r"除外|但|另由|改由|下列|(?<!元)以下|另有规定|不予以|并非|不得给予",after) or
                    any(not ESCALATION.match(x.strip()) for x in clauses[1:]) or
                    not (re.search(MOD,after) or ORDER.search(after) or
                         re.search(r"经[^，,；;]{1,15}后(?:退出|移出|列入|取消)",after)))
            if not unsafe:
                kind="conditions"
            if (not unsafe and one!=both and items and
                    (not h["count"] or lists.ordinal(h["count"][:-1])[1]==len(items)) and
                    not any(re.search(r"[，,](?:但是|但|改由|另由)|除外",x["term"]["text"]) for x in items)):
                logic="any" if one else "all"
        if not items:
            kind="uncertain"
        if start>=end:
            continue
        tail=lists.END.search(t,end+1)
        yield dict(kind=kind,logic=logic,heading=at(seg,start,end),cue=cue,items=items or [],
                   body=at(seg,end,min(len(t),tail.end() if tail else len(t))))


def part_at(frames,term):
    for frame in frames:
        if within(frame["heading"],term):
            return frame,"heading"
        if within(frame["body"],term):
            return frame,"item"
    return None,"ordinary"

def analyze(seg):
    t,off=seg["text"],seg["start"]
    frames=list(hints(seg))
    anchors=[]
    embedded=[]
    def candidate(reason,match,span,kind=None,add=False,**meta):
        focus=at(seg,*span)
        frame,where=part_at(frames,focus)
        if where=="item" and frame["kind"]!="duties":
            return
        anchors.append(dict(rule=reason,focus=focus,evidence=at(seg,*match.span()),kind=kind,
                            add=add,**meta))

    for frame in frames:
        if frame["kind"]=="content":
            h=frame["heading"]
            m=re.search(r"(?:包括|包含|载明|列明|记载)(?:以下|下列)",h["text"])
            if m:
                a=h["start"]+m.start()-off
                if not re.search(r"不|除外|无需|无须|免于",h["text"][:m.start()]):
                    anchors.append(dict(rule="content_head",focus=at(seg,a,a+2),kind="要求",add=True,evidence=h))
        if frame["kind"]!="conditions" or frame["logic"]=="unresolved":
            continue
        start=frame["cue"]["end"]-off
        stop=frame["heading"]["end"]-off
        # Discretionary consequences share a trailing noun such as “处罚”.
        for m in CHOICE.finditer(t,start,stop):
            lead=t[start:m.start()]
            if not re.fullmatch(r"[，,](?:依法)?",lead):
                continue
            for verb in re.compile(r"从轻|减轻|从重|免于|免予|不予").finditer(t,*m.span("verbs")):
                candidate("sanction_choice",m,verb.span(),"后果",True,modal=at(seg,*m.span("modal")))
        for m in re.compile(r"(?P<head>处以|并处以|并处|处)(?=人民币|[一二三四五六七八九十百千万\d])").finditer(t,start,stop):
            if re.match(r"[^，,；;]{1,32}罚款",t[m.end():stop]) and not re.search(
                    r"不|免予|免于|可以不|未|禁止",t[max(start,m.start()-3):m.start()]):
                candidate("fine",m,m.span("head"),"后果",True)
        # An OR list of triggers does not make every action in its heading optional.
        before=t[frame["heading"]["start"]-off:frame["cue"]["start"]-off]
        # Explicitly evaluated, non-personal catalogue status changes. Never
        # generalize this to an operator applying to withdraw voluntarily.
        transition=re.compile(r"[，,](?P<gate>经(?:评估|审核|复核|审定|认定)后)"
                              r"(?P<verb>退出|移出|列入)(?P<book>《[^》]{0,30}(?:名录|目录|清单)[^》]{0,8}》)$")
        action=transition.search(t,start,stop)
        if action and re.search(r"(?:技术|产品|设备|方案|项目|型号|设施|标准|工艺|系统)$",before):
            candidate("catalogue",action,action.span("verb"),"后果",
                      gate=at(seg,*action.span("gate")),book=at(seg,*action.span("book")))
        subject=re.search(r"^\s*(?:第[\d.一二三四五六七八九十百零]+条\s*)?"
                          r"(?P<party>[\u4e00-\u9fff]{1,24}?(?:企业|经营人|承运人|公司|单位))$",before)
        if (subject and not re.search(r"以及|或者|与|对|如果|除|委托|不|当",subject["party"])
                and re.match(r"[，,][^，,；;]{1,18}(?:局|机关|部门)(?:可以|应当|依法)",t[start:stop])):
            frame["affected"]=at(seg,frame["heading"]["start"]-off+subject.start("party"),
                                 frame["heading"]["start"]-off+subject.end("party"))
        party=AUTHORITY.search(before)
        if party:
            def evidence(k):
                x,y=party.span(k)
                base=frame["heading"]["start"]-off
                return at(seg,x+base,y+base)
            frame["context"]={k:evidence(k) for k in ("agency","party","prior")}

    for match in NOMINAL.finditer(t):
        candidate("nominal_subject",match,match.span("verb"),source=at(seg,*match.span("noun")))
    for m in WARN.finditer(t):
        a=start_of(t,m.start())
        if not re.search(r"(?:免于|免予|未|不给|不予|不再|不|禁止|不得|无需|不必)$",t[a:m.start()]):
            frame,where=part_at(frames,at(seg,*m.span()))
            candidate("warning",m,m.span("verb"),"后果",where=="heading" and frame["kind"]=="conditions")
    for m in REGULATORY.finditer(t):
        candidate("compound",m,m.span())
    for m in LIMIT.finditer(t):
        a=m.start()
        prior=max([start_of(t,a)]+[x.end() for x in re.compile(r"[，,；;：:]").finditer(t,0,a)])
        label=re.match(r"\s*(?:第[\d.一二三四五六七八九十百零]+\s*条|[（(][一二三四五六七八九十\dA-Za-z]+[）)])?\s*",t[prior:a])
        prior+=label.end()
        if not t[prior:a].strip():
            continue
        n=unicodedata.normalize("NFKC",m["n"])
        if len(n)>16:
            continue
        amount=dict(operator=sc.COMPARE[m["op"][1:]][1],unit=m["unit"],source_text=t[m.start("op"):m.end()],
                    value=float(n) if "." in n else int(n))
        candidate("bound",m,m.span("op"),"要求",True,modal=at(seg,*m.span("modal")),
                  basis=at(seg,prior,a),amount=amount)
    for m in RELIEF.finditer(t):
        if not re.search(r"并非|不再|不得|不是|是否|如|若|并不|不$",t[start_of(t,m.start()):m.start()]):
            candidate("exemption",m,m.span("verb"),"要求",modal=at(seg,*m.span("modal")))
    for m in re.finditer(r"(?:编号|代码|标识|代号)[^，。；;\n]{0,18}?(?:应当|必须|应)以"
                         r"[^，。；;\n]{1,20}开头[，,](?:后面|其后|后)?(?P<verb>随以|接续|紧跟)"
                         r"(?=[一二三四五六七八九十\d]+位(?:数字|字母|字符))",t):
        candidate("format_tail",m,m.span("verb"),"要求",True)
    results=list(RESULT.finditer(t))
    for m in results:
        sentence=start_of(t,m.start())
        if re.search(MOD,t[sentence:m.start()]) and any(z!=m and start_of(t,z.start())==sentence for z in results):
            candidate("object_boundary",m,m.span("verb"))
    # Require positive, overt syntactic support for an omitted coordinated predicate.
    for m in re.finditer(r"(?:应当|必须)[^。；;：:\n]{1,40}?[，,]并(?:且)?(?:至少)?(?P<verb>包含|包括|载明|列明)(?=[^。；;：:，,]{2,18}、)",t):
        candidate("parallel_content",m,m.span("verb"),"要求",True)
    for m in re.finditer(r"可以与[^。；;：:，,\n]{2,26}?(?P<verb>合并实施|合并办理|合并审查|合并开展)(?=[。；;，,]|$)",t):
        candidate("explicit_permission",m,m.span("verb"),"要求",True)
    for m in re.finditer(r"(?:应当|必须)(?:采取|落实|制定)[^。；;：:，,\n]{1,23}?(?:措施|方案|制度)[，,](?:并)?(?P<verb>确保|保证)(?=[^。；;\n]{2,})",t):
        candidate("parallel_guarantee",m,m.span("verb"),"要求",True)
    for m in EMBED.finditer(t):
        if (re.search(MOD,t[start_of(t,m.start()):m.start()]) and
                not re.search(MOD+r"|另由|转由|改由|分别|自行",m["obj"])):
            embedded.append(dict(outer=at(seg,*m.span("outer")),inner=at(seg,*m.span("inner")),
                                 evidence=at(seg,*m.span())))
    return dict(unit_id=seg["unit_id"],body_sha256=seg["body_sha256"],frames=frames,anchors=anchors,
                embedded=embedded)


def compile_plan(plan):
    result={}
    for job,_ in plan:
        if job["job_id"] in result:
            raise ValueError("Duplicate job")
        result[job["job_id"]]={key:analyze(seg) for key,seg in sc.p.targets(job).items()}
    return result

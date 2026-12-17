"""Assistant reference annotations authored before any fourth-panel model inference."""
import json
import re

import caac_fourth_panel as v

PROTOCOL=[
    "按原文由本次助手在推理前预标注，未做第二人或专家复标。样本、参考、提示、规则及评分全部冻结。失败保留原分母，禁止依输出换样改标。",
    "沿用第13和24篇的严格微平均。要求和后果区分，同名词按所在条文内的具体区间区分。主动作、六类角色关系和完整事件分别计分。标题、目的、定语和触发情形内动作不重复计。并列独立动作分列。未明示主体不补。",
    "主比较为同一批模型回复经 v11 与 v12 处理后的全候选角色关系 F1。另报初始、v10、已定位、候选图的结果。v11、v12 分别按自己的动作集合计算后两种范围。按条文成对有放回抽样5000次，种子20261217。报告2.5%及97.5%分位、逐条删除影响和发生变更的条数。",
    "专项按原文位置严格核对。field 要求指定动作完整命中指定字段，actions 要求全条动作多重集合一致，group 要求成员、顺序、逻辑及关联动作均正确。缺动作不通过，空字段也要核对。所有结果按冻结分母报告。",
    "每份文件一条，十个抽样组按字面线索分层，非随机总体估计。回指和主体切换的抽样标签不预设一定存在承接或换人。本轮未覆盖显式全部条件清单，不能据此评估该类规则。",
    "参考只取目标条文。履行频率、期限和紧迫性记时间，启动事件记条件。操作时长数值下限按比较动作记录。材料按可独立指名的证件、表单、文件等标注。接收方或被处理方依动作方向标记，系统渠道和一般对象不视为接收人。"
]


def generate():
    panel=json.loads(v.PANEL.read_bytes())
    rows,probes=[],[]
    def sample(i,note):
        nonlocal t,sid,events
        s=panel["samples"][i-1]
        sid=s["sample_id"]
        v.h.require(sid==f"Q{i:02d}","Wrong order")
        seg=s["job"]["targets"][0]
        t=seg["text"]
        events=[]
        rows.append(dict(sample_id=sid,body_sha256=seg["body_sha256"],unit_id=seg["unit_id"],
                         reference=events,note=note,coreference=[],limits=[]))

    def exact(x):
        if isinstance(x,tuple):
            a,word=x
        else:
            word=x
            positions=[m.start() for m in re.finditer("(?="+re.escape(word)+")",t)]
            v.h.require(len(positions)==1,f"{sid}: ambiguous {word}, {positions}")
            a=positions[0]
        v.h.require(t[a:a+len(word)]==word,f"{sid}: wrong offset {a} {word}")
        return [a,a+len(word),word]

    def event(verb,actor=None,to=None,docs=None,when=None,unless=None,time=None,*,penalty=False):
        row=dict(focus=exact(verb),kind="后果" if penalty else "要求")
        for name,values in zip(v.p.LISTS[:-1],(actor,to,docs,when,unless,time),strict=True):
            vals=values if isinstance(values,list) else [values] if values else []
            row[name]=[exact(x) for x in vals]
        events.append(row)

    def test(desc,field="actions",ids=None,members=None):
        probe=dict(sample=sid,desc=desc,indices=list(range(len(events))) if ids is None else ids)
        if members:
            probe.update(test="group",logic="any",members=[exact(x) for x in members])
        elif field=="actions":
            probe.update(test="actions")
        else:
            probe.update(test="field",role=field)
        probes.append(probe)

    t=sid=events=None
    sample(1,"各航空无线电台为工作中三项要求的共同主体。明码和明语是传递手段，使用与传递合记一个受限行为。")
    for verb in ("遵守","传递","泄漏"):
        event(verb,"各航空无线电台","无关人员" if verb=="泄漏" else None,when="工作中")
    test("跨句禁令沿用前句主体","actors",[1,2])

    sample(2,"首句三个平台承担互联义务。后句信息是受限定对象，两个发布位置各一项，发布主体没有明示。")
    event("实现",[(5,"民航监督平台"),(12,"电子交易平台"),(19,"公共服务平台")])
    for x in (112,134):
        event((x,"发布"),when="必须招标项目招标投标活动中依法公开发布的相关信息")
    test("后句的发布渠道不充当发布人","actors",[1,2])

    sample(3,"定义中的动词不计。两处接受分别对应同场起降、沿航线运行。远程提供的主体未写出，不把接受方用作提供方。")
    event("保持",(93,"运行人"),when="开放类运行")
    event((132,"接受"),"多个运行人",when=["多个运行人使用同一个起降场的","在起降过程中"])
    event("提供")
    event((164,"接受"),when="沿公共航线的运行")
    test("服务方式另起，两个接受位置的条件不互借","conditions",[1,2,3])

    sample(4,"机场配备人员，后句的岗位人员取得执照。最后一次岗位人员兼任岗位。各取所在句的完整指称。")
    event("配备","提供机场管制服务的通用机场",when="根据通信导航监视设备情况")
    event("取得","其通信导航监视设备保障人员",docs="航空电信人员执照")
    event("兼任",(68,"设备保障人员"),when="在获得有效执照前提下")
    test("配备对象在下一句成为实施主体","actors")

    sample(5,"两处运营人分别定位。将设置机构或负责人的义务与被指定者协调落实的职责分开。")
    event("制定",(4,"运营人"),docs=(16,"航空安保方案"))
    event((29,"有"),(24,"运营人"))
    event("协调落实",["航空安保机构","航空安保负责人"],docs=(55,"航空安保方案"))
    test("两次运营人与后续职责承担者分开","actors")

    sample(6,"配合政府发布按配合记录，发布是配合内容。以第二句明示的管理机构为后续动作主体，行政主管部门为协调对象，规划等动作的实际分工待复核。")
    event("宣传",(4,"机场管理机构"),"机场周边居民",time="不定期")
    event("配合",(4,"机场管理机构"))
    for verb in ("协调","规划","利用","控制","减少"):
        event(verb,(59,"机场管理机构"))
    test("同名机构按句内位置关联","actors")

    sample(7,"事故情形限定两级报告。建设单位从接收方变成报告人。报告质量要求分列为及时、准确、完整三个属性谓词。四种禁令分列，逾期处理为后果。")
    trigger="工程建设过程中，发现质量事故的"
    event((34,"报告"),"事故发生单位",(30,"建设单位"),when=trigger,time="立即")
    event((58,"报告"),(37,"建设单位"),"辖区民航地区管理局",when=trigger,time="在2小时内")
    event("报送",(37,"建设单位"),"辖区民航地区管理局",(70,"事故报告"),when=trigger,time="在24小时内")
    for verb in ("及时","准确","完整"):
        event(verb,docs=(76,"事故报告"))
    for verb in ("迟报","漏报","谎报","瞒报"):
        event(verb,["任何单位","个人"],when="对事故")
    event("处理",when="逾期不报的",penalty=True)
    test("建设单位从接收方转为报告方","actors",[0,1,2])
    test("立即、两小时、二十四小时分属三个报告动作","times",[0,1,2])

    sample(8,"按两种独立违规事实标注。不予受理和不予许可分别记后果，保留否定语义的原文。再次申请禁令按申请人义务分列，年限各取所在分支。")
    one="申请人隐瞒有关情况或者提供虚假材料申请飞行模拟训练设备合格证的"
    two="申请人以欺骗、贿赂等不正当手段取得飞行模拟训练设备合格证的"
    for verb in ("不予受理","不予许可","警告"):
        event(verb,(49,"民航局"),(17,"申请人"),when=one,penalty=True)
    event((80,"申请"),(69,"申请人"),when=one,time="在１年内")
    for verb in ("撤销","处以"):
        event(verb,(116,"民航局"),(86,"申请人"),when=two,penalty=True)
    event((149,"申请"),(138,"申请人"),when=two,time="在３年内")
    test("两种违规事实分别管辖本段处置及禁令","conditions")
    test("一年和三年的禁止申请期分别定位","times",[3,6])

    sample(9,"未提供和提供错误资料合为原文完整违法事实，资料留在触发条件中。三个处置同属一个执法机关。情节严重只管罚款。")
    violation="校验对象的运行管理单位违反本规则第二十二条规定，未向校验机构提供飞行校验所需的航空情报、设备、勘测、气象等资料，或者提供错误、无效资料的"
    for verb in ("责令","警告","处"):
        event(verb,"民航地区管理局","校验对象的运行管理单位",when=[violation,"情节严重的"] if verb=="处" else violation,penalty=True)
    test("警告与加重罚款的条件分开","conditions")
    test("执法主体不因分号丢失","actors")

    sample(10,"基础处置、逾期、造成危害分别标注，三处罚款逐一按位置区分。未写具体期限的限期改正留在命令内容中。")
    violation="建设单位违反本规定第十五条，飞行区指标Ⅰ达到2 的跑道型机场专业工程的初步设计未经批准擅自组织实施的"
    for verb,extra in (("责令",None),((72,"处"),None),((96,"处"),"逾期未改正的"),((122,"处"),"造成危害后果的")):
        event(verb,"民航地区管理局","建设单位",when=[violation,extra] if extra else violation,penalty=True)
    test("三档罚款各取本分支条件","conditions")
    test("受处理方统一回到建设单位","recipients")

    sample(11,"收回、办理、告知共用四项任选情形，死亡例外只适用于持有人一侧的告知。评分按动作记录该例外，保留原文中的届满为未延续写法。")
    terms=["体检合格证有效期届满为未延续的","体检合格证持有人死亡或者丧失行为能力的","体检合格证被依法撤销的","法律、法规规定的应当注销行政许可的其他情形"]
    event("收回","颁证机关",docs=(33,"体检合格证"),when=terms)
    event("办理","颁证机关",when=terms)
    event("告知","颁证机关",[(54,"体检合格证持有人"),"所在单位"],when=terms,unless="已经死亡的除外")
    test("四项任选情形关联三个动作",members=terms)
    test("死亡例外不扩展到收回和办理","exceptions")

    sample(12,"按语料原文保留４４小时。公休日与节假日例外只限定抽取。发送对象为名单，接收机构与工作人员分列，系统及服务器作渠道。")
    event("进行",unless="法定公休日、法定节假日除外",time="在评标前４４小时内")
    event("发送",to=["地区管理局认定的驻场服务单位","工作人员"],docs="抽取完成的评标专家名单",time="在评标开始前３０分钟")
    test("节假日例外只限抽取","exceptions")
    test("抽取和发送各自的履行时间","times")

    sample(13,"批准函持有人为申请人。尽管第四项末用句号，编号一至六连续且总领句明确为任选。变更是申请内容。")
    terms=["批准函持有人的名称发生变更","批准函持有人的注册地址变更","批准函持有人的生产地址发生变更","产品的使用范围和限制发生变更","产品使用说明书的变更","局方规定的其它需要变更批准函的情形"]
    event("申请",(6,"批准函持有人"),(26,"局方"),(32,"批准函"),terms)
    test("中间句号之后的两个编号也属于六项任选",members=terms)

    sample(14,"行政检查过程为共同前提，五个分项为触发情形。进行为轻动词，以容错处理作为完整动作。")
    terms=["该违法行为中存在重大过失或者故意的","应当从重处理的","违反同一法律条款的同类违法行为，半年内发生２次以上的","被列入民航行业严重失信行为信用记录，且在有效期内的","法律、行政法规、部门规章及民航局规定的其他不得容错的情形"]
    event("容错处理",when=["在行政检查过程中",*terms])
    test("容错处理的五个任选触发情形",members=terms)

    sample(15,"遵守下列规定为总领语，实际要求以两个分项为准。标题里的遵守不计，飞行的地点限制只约束飞行。")
    context="在国内、国际定期载客运行中操作飞机时"
    event("飞行","驾驶员",when=[context,"在其运行规范规定以外的航路或者航段上"])
    event((95,"遵守"),"驾驶员",when=context)
    test("两个分项分别取动作，不重复计标题或总领语")
    test("分项共用驾驶员主体","actors")

    sample(16,"包机企业负责订立合同和提供服务，包机方为共同签约方。合同内容由明确统领，七个事项不另拆服务动作。")
    event("订立",["包机飞行企业","包机方"],docs="合法的、不可转售的文本合同")
    event("提供","包机飞行企业")
    event("明确",docs=(48,"合同"))
    test("合同内容的列举不展开为履职动作")

    sample(17,"提交的材料清单按可独立辨识的材料拆分。保留证书名和成绩单名称。理论考试、实践考试合格成绩单按共用后缀的一个连续名称标注。如需要仅限定相关材料。")
    materials=["《飞行签派员执照申请表》","身份证明材料","照片","学历证书","飞行签派员执照训练成绩单","结业证书","相关执照","从业经历证明","实习经历证明","理论考试、实践考试合格成绩单"]
    event("提交","飞行签派员执照申请人","民航地区管理局",materials)
    event("负责",(172,"申请人"),docs=(178,"材料"))
    test("申请人提交的材料逐项保留原文","materials",[0])

    sample(18,"执行制度与采用日期共用更新条件。管制单位为后一句主体，原始资料及佐证材料分列。")
    c="对于原始资料涉及航图或机载导航数据库更新的"
    event("执行",when=c)
    event("采用",when=c)
    event("提交","管制单位",docs=[(76,"原始资料"),"必要的佐证材料"],time="及时")
    test("同名原始资料按提交位置核对","materials",[2])
    test("前句条件不机械带到提交","conditions")

    sample(19,"投诉条件清单未明示任选逻辑，按四项原文平列。第二项含两个有明示主体和情态词的独立提供义务。身份信息和姓名属于信息内容，授权委托书按材料。")
    terms=["属于本办法第二条规定的投诉","投诉人应当提供其真实姓名、身份证件信息及有效的联系方式；若委托他人代为投诉的，受托人应当提供授权委托书以及双方身份证件信息","有具体的投诉请求及相应的争议事实","投诉事项发生之日起６个月内"]
    event("符合",when=terms)
    event((41,"提供"),"投诉人")
    event((80,"提供"),"受托人",docs="授权委托书",when="若委托他人代为投诉的")
    test("投诉人和受托人的义务分开","actors",[1,2])
    test("委托条件只约束受托人提供材料","conditions",[1,2])

    sample(20,"实习准入、最低时长、教员考核、单位提交报告、完成期限分列。末句实习飞行作受约束事项，不反推明示责任人。")
    event("进行",(5,"申请人"),when="在获得航空安全员执照后")
    event("不少于")
    event("实施","教员",when="实习飞行结束后")
    event("提交","申请人所在单位","颁发执照的地区管理局","实习飞行考核报告",when="实习飞行结束后")
    event("完成",time="自获得执照之日起180日内")
    test("独立起算的完成期限不向前扩展","times")
    test("考核与提交换人，沿用实习结束条件","actors",[2,3])

    sample(21,"分开标注三次接受与三项最低学时。学时下限为数值要求，受聘前及受聘期间为阶段条件。每年组织是复训频率，挂接最后一次接受。")
    event((14,"接受"),(4,"检查员"),when="在受聘前")
    event((32,"不少于"),when="在受聘前")
    event((49,"接受"),"理论考核合格者")
    event((68,"不少于"))
    event((89,"接受"),(78,"检查员"),when="在受聘期间",time="每年")
    event((107,"不少于"),when="在受聘期间")
    test("三个学时下限和三个培训动作分别定位")

    sample(22,"做好以下工作为总领。分项责任由通用机场运营人承担。熟悉设备按培训对象的目标理解，暂不另记动作。频率各归对应事项。")
    actor="通用机场运营人"
    c="根据本机场实际"
    event("制定",actor,docs="年度培训和演练计划",when=c)
    event((84,"开展"),actor,when=c)
    event((108,"开展"),actor,when=c,time="每三年")
    event((121,"开展"),actor,when=c,time="不定期")
    event("巡视检查",actor,when=c,time=(137,"定期"))
    event((159,"开展"),actor,when=c)
    test("年度计划、培训、演练和检查的共同主体","actors")
    test("三类频率不能互相替代","times")

    sample(23,"失联是触发条件，第一时间内是报告的紧迫性。")
    event("报告","空中交通管制部门","民航总局",when="空中交通管制部门在规定的时间内同民用航空器失去联络的",time="在第一时间内")
    test("报告期限不混入触发条件的时间","times")

    sample(24,"技术系统为受约束设备，数据和图像为输出产品。本句没有明示人员或组织主体。")
    event("生成")
    test("普通短条只取生成这一动作")
    return dict(version="Q-v1",status="assistant_preannotation",panel_sha256=v.p.sha(v.PANEL.read_bytes()),
                protocol=PROTOCOL,samples=rows,probes=probes)


if __name__=="__main__":
    labels=generate()
    v.h.save(v.LABELS,labels)
    print(len(labels["samples"]),sum(len(r["reference"]) for r in labels["samples"]),len(labels["probes"]))
    print(v.p.sha(v.LABELS.read_bytes()))

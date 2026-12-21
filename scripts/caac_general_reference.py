"""G references authored from the 30 source passages before sending any requests."""
from pathlib import Path
import caac_general_sample as sample
from caac_whole_transfer_labels import locate
from caac_general_lock import ROOT, ctx, ensure, sg, PLAN, CODE
from caac_general_sources import STUDY, validate

LOCKS = {
    "03-抽样规则.json": "62faadcbaf24904a91cb459bce6e384d646f51ea236a8899a70a558c91ac495f",
    "03-隔离与筛查.json": "e3a1bc30ee126e25d3f1cbf25577fe0d7492ec84a88f4ad78d21df4ff40c524e",
    "03-独立文件清单.json": "3228c7ceb9cdcc5ea8b58fdcf2fffd7c0c6c91eda246068a10ecfdb4b943b3d7",
    "03-证据包.json": "24bd46219b99d2e89247e96758c935bd14334eafb467e4368f98b3608b9720aa"
}
REFERENCE = ROOT / "04-独立预标注.json"
CONTROLS = ROOT / "04-正反命题.json"
SEAL = ROOT / "04-标注登记.json"


def event(f, s=None, *, r=None, d=None, c=None, x=None, t=None, m="应", k=None):
    def terms(v):
        return [] if v is None else v if type(v) is list else [v]
    return dict(focus=f, kind=k or ("后果" if m=="处罚" else "要求"), mode=m, actors=terms(s),
                recipients=terms(r), materials=terms(d), conditions=terms(c), exceptions=terms(x), times=terms(t))


def first():
    a = event
    micro = "从事微型、轻型、小型民用无人驾驶航空器系统的设计、生产、进口、飞行、维修以及组装、拼装活动"
    units = ["任何单位", ("单位、个人","个人")]
    ad = "在机场区域设置广告、标识、标语、画廊、橱窗、牌匾、霓虹灯和灯箱或者临时张贴、悬挂标语和宣传品的"
    build = "机场新建、扩建的"
    mayor = "机场所在地的市人民政府"
    safety = "对可能影响机场净空安全的建筑物及设施、树木、灯光等障碍物"
    loss = "造成损失的"
    coop = ["自治区人民政府林业主管部门", "民用机场所在地县（市、区）人民政府林业、农牧主管部门"]
    joint = [("民航管理机构",2), ("，林业、农牧主管部门应当","林业、农牧主管部门")]
    offender = "从事航空体育运动的单位和人员"
    commission = "所在地体育行政部门"
    wrong = "从事航空体育运动的单位和人员违反本办法第九条、第十二条、第十三条、第十四条、第十六条规定的"
    exception = "法律法规另有规定的"
    city = "国土规划行政管理部门"
    temporary = "对于施工时间较为短暂的"
    builder = ["施工单位", "个人"]
    return {
        "G01": ("第一句规定适用范围，第二句为定义。括号排除的是临时机场。原网页的“是拽”保留，不补义务。", []),
        "G02": ("生产者只在设置识别码时明示。识别牌、产品不是执行人。无需取得保留否定，既有类别没有专门的豁免情态。末段按同一活动范围处理。", [
            a("设置","民用无人驾驶航空器生产者"),
            a("载有",c="民用无人驾驶航空器使用时"),
            *[a(f,m="禁") for f in ["涂改","伪造","买卖","转让"]],
            a("无需取得",c=micro,m="未知"),
            a("符合",c=micro),
            a("改装",c=micro,m="禁"), a("破解",c=micro,m="禁")]),
        "G03": ("专项资金的使用是事项。实现和确保按并列的结果要求保留。调整、继续实施等为评估内容。时间只约束末段。", [
            *[a(f) for f in ("遵循","建立","加强","实现","确保")],
            a(("评估确定","评估"),t="本办法实施期结束前"), a("确定",t="本办法实施期结束前")]),
        "G04": ("会同部门是协作方。后句在第二处主体上重新起算。评估结果是制定方案的依据，方案是形成和完善的文件。", [
            a(("进行评估","评估"),("民航管理机构",1),r=coop),
            a("制定",joint,d="机场鸟害防范方案"),
            a("完善",joint,t="不断",d="机场鸟害防范方案")]),
        "G05": ("设置和张贴为前提，不把广告设施作为主体。修复、更换为二选一，同享及时要求。", [
            a("征得",r="机场管理机构",c=ad),
            *[a(f,c="设施破损或者显示不全的",t="及时") for f in ("修复","更换")]]),
        "G06": ("不重复算实施以下行为。利用民用无人机限制所有禁止行为。末项是泛引，不把法律法规当执行人。两个偷拍和投放按位置计数。", [
            a(f,units,m="禁",c="利用民用无人机") for f in
            [("偷拍",1),"扰乱",("投放",1),"运输",("投放",2),"危害","破坏","偷窥",("偷拍",2)]]),
        "G07": ("前两项共享期限和公告。清除、处理为组织实施的内容，市政府与受托部门是替代关系。损失补救未明示主体。末句禁止行为以公告发布为界。", [
            a(("发布",1),mayor,d=("公告",1),c=build,t="于工程动工6个月前"),
            a("张贴",mayor,d=("公告",1),c=build,t="于工程动工6个月前"),
            *[a(f,[("由市人民政府","市人民政府"),"其委托的相关部门"],c=safety) for f in ("清除","处理")],
            a("给予",c=loss), a("采取",c=loss),
            *[a(f,["任何单位","个人"],c="机场新建、扩建公告发布后",m="禁") for f in ("修建","种植","设置")]]),
        "G08": ("责令改正沿用后果类的责令锚点。拒不改正触发追加措施。犯罪分支不推定仍由体育行政部门追究。另有规定对本条保留例外。", [
            a("责令",commission,r=offender,c=wrong,x=exception,m="处罚"),
            *[a(f,commission,r=offender,c="拒不改正的",x=exception,m="处罚") for f in ("警告","通报批评","罚款")],
            a("追究",r=offender,c="构成犯罪的",x=exception,m="处罚")]),
        "G09": ("许可出现在申请和证件名称中。核发、书面征求均为义务，限高要求是依据。规划设计条件与许可证一起核发。", [
            a("核发",city,d=["规划设计条件","建设工程规划许可证"]),
            a("征求",city,r="地区民用航空管理机构",c="对于超过净空限高要求的建设工程规划许可申请")]),
        "G10": ("协调、建立与有权制止分开。后段协商、采取措施为可选安排，确保安全按结果要求标注。航班间隙或航后是施工安排。", [
            a("协调",("机场管理机构",1),r=["有关部门","相关镇人民政府","街道办事处"]),
            a("建立",("机场管理机构",1)),
            a("制止",("机场管理机构",2),m="可",c="发现观音机场净空巡视检查区域内施工机械类的临时障碍物超出过渡面、起飞爬升面和进近面时"),
            a("协商",builder,m="可",r=("机场管理机构",3),c=temporary),
            a("采取",builder,m="可",t=["航班间隙","航后"],c=temporary),
            a("确保",builder,c=temporary)]),
        "G11": ("首句仅界定适用范围。后句有执行要求，但未点明谁执行，行业管理不是执行人。", [
            a("执行",m="未知")]),
        "G12": ("三组定义。停飞一年和重新运营属于新开航线的界定，未对航空公司新增操作义务。", []),
    }


def middle():
    a = event
    shared = ["管理局","监管局"]
    ref = "针对监督检查过程中发现的问题"
    bureau = "华北地区各监管局"
    project = dict(c="适时办理项目",x="国产飞机除外",m="未知")
    late = "因工作安排原因无法及时完成航空器电台检查的"
    unit = "管理局相关职能部门"
    warning = "在发出《决定书》后"
    penalty = ["在执照申办、管理以及航空安全员训练组织实施过程中",
               "在执照申办过程中未对申请材料严格审查造成不良后果的",
               "未制定或落实相关执照管理程序的","未有效组织航空安全员日常训练及考核的",
               "未及时报送航空安全员训练相关材料的"]
    agency = "管理局"
    major = "重特大突发事件发生后"
    service = "事发相关单位"
    receivers = [("管理局总值班",1),"事发地监管局值班"]
    responsible = [("管理局、监管局","管理局"),("管理局、监管局","监管局")]
    start = [major, "接报后"]
    return {
        "G13": ("除书面告知外还应抄送，属于追加，不排除告知。视情只约束抄送。予以提示说明意图。", [
            a("告知",shared,c=ref,r="监督检查对象"),
            a("抄送",shared,c=[ref,"视情"],r=["空管局","飞行校验机构等单位"])]),
        "G14": ("监督和指导按两个动作标。直升机场除外只限制A类审核。机场运营人是督促对象和协调者，B级与直升机场的保护工作不受前处除外语限制。", [
            a("监督","华北地区管理局"), a("指导","华北地区管理局"),
            a(("净空审核",2),bureau,x="直升机场除外"),
            a("督促",bureau,r="机场运营人"),
            a("协调","机场运营人",r="地方人民政府"), a("做好","机场运营人")]),
        "G15": ("适时办理项目是范围，国产飞机除外跟随该范围。会签作报签前提。报、签批、报送、告知按不同人和位置拆开，未明示应或可。", [
            a("汇总","管理部门",d="评审部门及监管局意见",**project),
            a("提出","管理部门",d="拟办意见",**project),
            a(("报分管局领导","报"),"管理部门",r="分管局领导",m="未知",
              c=["适时办理项目","经评审部门会签后"],x="国产飞机除外"),
            a("签批","分管局领导",**project),
            a("报送","管理部门",r="民航局",**project),
            a("告知","管理部门",r="申请人",t="同时",**project)]),
        "G16": ("监管局报告，管理局协调和处理。执照到期是时限起点，执照本身未被要求报送。", [
            a("报告","监管局",c=late,r=("管理局",1),t="在《民用航空器电台执照》有效期截止日期前15天"),
            a("协调",("管理局",2),c=late,m="未知"),a("处理",("管理局",2),c=late,m="未知")]),
        "G17": ("警示约谈是许可。督促的子动作由相对人执行，不据此判定其情态。报送部门承接上句，录入另换主体。两个工作日窗口分别挂接。", [
            a(("警示约谈",1),unit,m="可",c=warning,r="相对人"),
            a("督促",unit,m="可",c=warning,r="相对人"),
            a("履行","相对人",m="未知"),a("消除","相对人",m="未知"),
            a("报送",unit,c="开展警示约谈的",r=("管理局法制部门",1),t="在5个工作日内",d="警示约谈情况"),
            a("录入",("管理局法制部门",2),t="自收到相关材料后3个工作日内",m="未知")]),
        "G18": ("只标管理局的处理后果。四项为任选触发事实，不反向生成审查、组织或报送义务。列项序号不进条件。", [
            a("处理","管理局",r="公共航空运输企业",c=penalty,m="处罚")]),
        "G19": ("中止和三次取消都保留后果类别。前三项保留可选择性，末项没有明示执行人。决定取消只计处分核心。", [
            a("中止","监察员",r=("申请人",1),c=["理论考试中","违反考场规定的"],k="后果",m="可"),
            a(("取消",1),agency,r="违规申请人",c="违规",k="后果",m="可"),
            a(("取消",2),agency,r="违规申请人",c="情节严重",t="一年内",k="后果",m="可"),
            a(("取消",3),r=("申请人",3),c="无故缺考的",t="下一次",k="后果",m="处罚")]),
        "G20": ("及时首报为小标题。各项承接重特大事件发生后。第二个报告的附加前提与接收人另挂。最后一项核实、确认与启动并列，最后报告共享两个接收方。", [
            a(("报送",1),service,c=major,r=receivers,t="在事发后15分钟内",d="事件发生的基本情况"),
            a(("报告",1),service,c=[major,"若事件影响较大、事态比较严重的"],t=("同时",1),r=("民航局值班室",1)),
            a(("报送",2),("监管局值班",2),c=[major,"接到重特大突发事件信息后"],r=("管理局总值班",2)),
            *[a(f,responsible,c=start,t="立即") for f in ("启动","核实","确认")],
            a(("报告",2),responsible,c=start,t=["在事发后30分钟内",("同时",2)],
              r=["民航局相关责任部门（单位）",("民航局值班室",2)])]),
        "G21": ("两个审查位置不同，第二个为有需要时的现场审查。受理后的期限仅挂首项，合格与否决定出具或说明。", [
            a(("审查",1),"监管局",c="受理后",t="在20个工作日内"),
            a(("审查",2),"监管局",c="根据需要",m="未知"),
            a("出具","监管局",c="审查合格的",d="同意备案文件",m="未知"),
            a("说明","监管局",c="不合格的")]),
        "G22": ("直接负责的列项均有具体执行内容。组织实施按复合谓词，授权作依据。最后一项档案是管理对象，不代表提交材料。", [
            a("组织实施","民航东北地区管理局"),
            a("承办","区内各民航安全监督管理局"),
            *[a(f,"民航东北地区空管局",r=("负责检查员的","检查员")) for f in ("选拔","推荐","考核","培训")],
            *[a(f,"各管制运行单位") for f in ("建立","维护",("和管理工作","管理"))]]),
    }


def last():
    a = event
    meets = "现场验证结果符合许可条件的"
    signed = "经飞标处、适航维修处会签后"
    approved = "审批通过后"
    doc = "经营许可证"
    holder = "关键信息基础设施运营者"
    testing = [holder, "网络安全服务机构"]
    when = "每年至少进行一次"
    action = "督办部门"
    remedy = "重大安全隐患经停产停业整顿，仍不具备法律、行政法规和国家标准或者行业标准规定的安全生产条件的"
    after = "对未按期完成治理任务、虚假整改、纸面整改、整改质效不高的责任主体"
    trial = "正在筹建中的航空公司"
    flight = "开展验证飞行时"
    licence = "运行合格证或运行合格规范复印件"
    evidence = ["书面申请文件","企业法人营业执照复印件","民航主管部门颁发的经营许可证复印件",
                (licence,1),"公司保卫部门设置及人员配备情况","本单位空勤登机证管理制度","其他相关材料"]
    return {
        "G23": ("区分提出颁证意见与真正颁发。结合审查报告是依据，会签是前提。报审和审核分别保留，第二阶段未点名发证人。", [
            a("提出","通航处",m="未知",c=meets,d="向申请人颁发经营许可证和运行合格证的意见"),
            a(("报管理局","报"),"通航处",m="未知",c=[meets,signed],r="管理局分管领导"),
            a("审核","管理局分管领导",m="未知",c=[meets,signed]),
            a(("负责人审批","审批"),"管理局主要负责人",m="未知",c=meets),
            a("起草",c=approved,m="未知",d="相关文件"),
            a("制作",c=approved,m="未知",d=["通用航空经营许可证",("运行合格证",2)]),
            a(("颁发",2),c=approved,m="未知",r=("申请人",2),t="同时",d=[(doc,3),("运行合格证",3)])]),
        "G24": ("自行或委托是可选路径。检测、评估的执行者为二选一，角色投影无法编码这种选择。年度频次只约束前两项，整改、报送回到运营者。", [
            a("委托",holder,r="网络安全服务机构",m="可"),
            a("检测",testing,t=when),a("评估",testing,t=when),
            a("整改",holder,c="发现的安全问题",t="及时"),
            a("报送",holder,d="情况")]),
        "G25": ("三个承办分别记位置。第二类其他部门须有授权，第三类业务部门受引条范围限制；参加不是承办。", [
            a(("承办",1),["管理局安委会办公室","监管局安委会办公室"],m="未知"),
            a(("承办",2),"其他部门",m="未知",c="管理局安委会或者监管局安委会授权"),
            a(("承办",3),"相关业务部门",m="可",c="针对本办法第六条第（五）（六）（七）（八）（九）项情形实施的行政约见"),
            a("参加","其他相关部门",m="未知")]),
        "G26": ("末句明示督办部门承办前述措施。提请、执行与处罚分开，不能自动当作督办部门有权吊销。第四项的三种方式不各算一项无条件义务。", [
            a("监督检查",action,t="定期",r=("责任单位",1)),
            a(("督促",1),action,r=("责任单位",2)),a(("落实",1),("责任单位",2),m="未知"),
            a(("提请",1),action,m="可",c=("必要时",1),r="许可证颁发机关"),
            a("暂扣","许可证颁发机关",m="处罚",c=("必要时",1)),
            a("追责问责",action,m="处罚",c="不落实重大安全隐患整改要求导致发生事故的",r=("责任单位",3)),
            a(("提请",2),action,c=remedy,r="地方人民政府"),
            a("关闭","地方人民政府",c=remedy,m="处罚"),
            a("吊销","有关部门",c=remedy,m="处罚"),
            a(("督促",2),action,r="责任主体",c=after),
            a(("督促整改","整改"),"责任主体",c=after,m="未知"),
            a(("通报",2),action,c=[after,("必要时",2)],r=["责任单位的上级管理机构","有监管职责的相关部门或机构"],d="重大安全隐患治理督办情况"),
            a("承办",action,m="未知")]),
        "G27": ("首段七项为材料。筹建验证飞行许可及两项豁免另记，保留无需、不受，不把普通清单套给例外。人机比是数量限制，不是期限。", [
            a(("提供",1),("航空公司",1),c="首次申办证件",d=evidence,
              x="正在筹建中的航空公司开展验证飞行时"),
            a(("申办证件",2),trial,c=flight,m="可",r="开展验证飞行的人员"),
            a("无需提供",trial,c=flight,m="未知",d=(licence,2)),
            a("不受",trial,c=flight,m="标准")]),
        "G28": ("修订说明与未覆盖事项的办理要求分开。引用规定不是报送材料，执行人和情态未明示。", [
            a("办理",c="未涉及的有关航空安全信息管理的其他事项",m="未知")]),
        "G29": ("立法目的、原则和制定依据，不生成新业务义务。", []),
        "G30": ("整条为范围和简称说明。申请人、项目与评估监督没有在此处形成独立业务要求。", []),
    }


def sources():
    validate(STUDY)
    ensure(set(LOCKS) == {p.name for p in sample.INPUTS}, "Incomplete sample lock")
    for path in sample.INPUTS:
        ensure(sg.file_sha(path) == LOCKS[path.name], "Sample changed " + path.name)
    ensure(ctx.read(sample.PROTOCOL) == sample.plan(), "Sampling procedure changed")
    return ctx.read(sample.PACKETS)


def build():
    cases = sources()
    refs = {**first(), **middle(), **last()}
    ensure(set(cases)==set(refs) and len(refs)==30, "Missing prelabel")
    rows = []
    for sid, (decision, annotations) in refs.items():
        target = cases[sid]["T"]
        t = target["span"][2]
        events = []
        for item in annotations:
            try:
                result = dict(kind=item["kind"], mode=item["mode"], focus=locate(t,item["focus"]))
                for role in PLAN["grading"]["roles"]:
                    values = [locate(t, val) for val in item[role]]
                    ensure(len({tuple(x) for x in values})==len(values), "Duplicate role")
                    result[role] = values
                events.append(result)
            except sg.Invalid as exc:
                raise sg.Invalid(sid+" "+str(exc)) from exc
        ensure(len({tuple(x["focus"]) for x in events}) == len(events), "Duplicate action at " + sid)
        rows.append(dict(sample_id=sid, unit_id=target["unit_id"], body_sha256=target["body_sha256"],
                         reference=events, note=decision))
    return dict(samples=rows, study=STUDY, input=LOCKS, status="assistant_prelabel_before_inference",
                human_adjudication=False, policy=PLAN["grading"]["policy"]+PLAN["grading"]["additions"][:2])


def register():
    import caac_general_controls as ctrl
    if not SEAL.exists():
        ensure(not any(ROOT.glob("0[5-9]-*")) and not any(ROOT.glob("*.sqlite3")), "Late prelabels")
    refs = build()
    controls = ctrl.build(sources())
    ctx.freeze(REFERENCE,refs)
    ctx.freeze(CONTROLS,controls)
    record = dict(study=STUDY, panel=LOCKS,
                  files={p.name:sg.file_sha(p) for p in (REFERENCE,CONTROLS,Path(__file__),Path(ctrl.__file__))},
                  actions=sum(len(x["reference"]) for x in refs["samples"]), pairs=len(controls))
    ctx.freeze(SEAL,record)
    print(sg.file_sha(SEAL),record)


if __name__=="__main__":
    register()

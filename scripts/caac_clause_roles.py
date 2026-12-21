"""Retain the existing role type filters. A business object alone is not an addressee."""
from copy import deepcopy
import re
import caac_whole_roles as old
import caac_whole_envelope as guard
from caac_whole_tasks import sg, ensure
import caac_clause_links as links
from caac_clause_resolve import ROLES

OBJECT = re.compile(r"(?:场所|设施|场地|建筑物|障碍物|物品|物质|系统|设备|产品|个人信息|隐私|数据|"
                    r"空域|区域|范围|区域内|秩序|安全|权限|资格|标识|标志|牌|许可|规定|标准|文件|内容|"
                    r"程序|条件|工作|任务|意见|要求|结果|方案|证件|措施|情况|材料|项目|申请|报告|记录|问题|执照)$")
DOCUMENT = re.compile(r"表|单|书|证|文件|材料|协议|清单|许可证|副本|复印件|报告|证明|名单|资料|档案|合同|证明信")


def apply(t,card):
    """Review each draft independently. Do not propagate a role across an action or a new subject."""
    e=card["event"]
    prior=deepcopy(e)
    card.update(flags=[],embedded=[],lists=[])
    card["subjects"].update(problems=[],proposed=deepcopy(e["actors"]),basis=[])
    old.subjects(t,card,[])
    old.material_types(t,card)
    old.parties(t,card)
    guard.recipient_guard(t,card)
    keep=[]
    for v in e["recipients"]:
        if OBJECT.search(v[2]) and not guard.ENTITY.search(v[2]):
            old.note(card,"object_not_counterparty",v)
            links.revision(card,"counterparty_type")
        else:
            keep.append(v)
    e["recipients"]=keep
    conditions=[]
    for a,b,q in e["conditions"]:
        # Restore the final de only at the end of an antecedent, never before a noun modifier.
        if t[b:b+1]=="的" and t[b+1:b+2] in ("，",",","；",";","：",":") and b<e["focus"][0]:
            q+="的"
            b+=1
            links.revision(card,"antecedent_boundary")
        conditions.append(sg.span(t,a,b,q))
    e["conditions"]=old.unique(conditions)
    if e["focus"][2] in {"提交","起草","编制","制作","报送","出具","签发","上传","签订","印发"}:
        for body in card["bodies"]:
            a=e["focus"][1]
            b=body[1]
            if a<b and b-a<=32 and DOCUMENT.search(t[a:b]) and not re.search(
                    r"[；，。、,《：:]|或|和|及|以下|下列|向|按照",t[a:b]) and not e["materials"]:
                e["materials"].append(sg.span(t,a,b,t[a:b]))
                links.revision(card,"literal_document_object")
    ensure(all(prior[k]==e[k] for k in ("focus","kind","mode","cue")),"Role filter changed action")
    card["changed_fields"]={k:dict(before=prior[k],after=e[k]) for k in ROLES if e[k]!=prior[k]}
    if card["changed_fields"]:
        links.tag(card,"check_roles_after_change")
    links.tag(card,*card["flags"])
    card["repairs"]=sorted(set(card["repairs"]))

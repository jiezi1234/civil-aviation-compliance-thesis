"""Register the existing extractor, grading contract and independent test plan before sampling."""
import ast
from hashlib import sha256
import io
import json
import os
import re
import sys
from zipfile import ZipFile, ZipInfo

import caac_general_eval as grading
import caac_whole_tasks as task
from caac_whole_tasks import ctx, ensure, sg
from caac_whole_validation_labels import POLICY

ROOT = sg.DATA / "generalization-v1"
REG = ROOT / "01-程序与评价冻结.json"
ARCHIVE = ROOT / "01-基线源码.zip"
CODE = sg.ROOT / "scripts"
TARGETS = "caac_whole_pipeline caac_whole_validation caac_whole_metrics caac_whole_validation_labels caac_whole_run caac_whole_references caac_whole_transfer_score caac_whole_archive caac_whole_cost caac_qa_reserve".split()
ORIGINAL = "c2473b755bb0d65f1c5b79f6059b8de32cdcd9b6e9e6233d48b388c68cecec52"
SEED = grading.SEED
PLAN = dict(
    aim="按文件族做首次跨文档测试。无历史候选，无原问答预留样本，不向抽取或主复核发送参考标注。",
    independence=[
        "排除所有历次试验、开发和问答保留族，包括S/T/Q/U/V/W，排除同文件、同标题族、已见条文及近重复。",
        "先统计剩余独立文件。优先取未接触的民航文件，必要时外采官方民航相关原件，分来源报告。",
        "在看首次回复前锁定抽样程序、输入、单一预标注和复核对照题。保留抽样流失记录，禁止按结果换样。",
    ],
    sampling=dict(seed=SEED, target_cases=30, unit="文件族优先，族内整条，不拼造正文",
                  aims=["许可与义务", "委派和执行主体", "例外范围", "同名动作", "多层条件", "说明或无动作"],
                  fallback="若候选不足，按实际覆盖报告，先增加官方新文件。样本多于文件族时按族聚类，报告每族数量。",
                  strata="难点定向抽样，无法据此推断全库随机准确率。先按可用文件结构确定规则，再锁定清单。"),
    inference=["caac_whole_pipeline.preview", "caac_whole_validation.control_jobs",
               "caac_whole_review.first_review/second_review", "caac_whole_references.check_votes",
               "caac_whole_fuse.clause(previous=[])", "caac_whole_roles.retype",
               "caac_whole_pipeline.project", "caac_whole_gate.block_release"],
    grading=dict(
        primary="final = caac_whole_metrics.projection 后严格动作、关系、动作及六类角色完整匹配。另列 whole、blind 原始输出。",
        code="caac_whole_metrics.score -> caac_open_eval.metrics/aggregate -> caac_holdout_score.units/compare",
        match="条内动作类别及[起点,终点,原文]精确匹配，左闭右开。关系带动作与角色。保留多重性。按条计数后微汇总，零分母为 null。",
        roles=list(grading.ROLES), policy=POLICY,
        additions=[
            "要求包括义务、禁止、许可和规范性状态。处罚性措施记后果。动作取最小业务核心，保留比较或必要否定。纯说明可为空。",
            "情态另标应、可、禁、标准、处罚、未知。明示或有确切总领时承接，无依据标未知。共享范围按动作挂接。例外只给其限制的动作。",
            "另算完整匹配加情态，单独比较动作唯一对齐且参考情态已知的子集。空输入、漏抽、额外动作及同词异位一律不删。",
            "附逐条与整族全对数，另列正例全对、空参考误报、非空参考全漏，未返回可用动作记空，基础设施失败另记未完成。",
            "三项微F1及配对差按文件族有放回抽样5000次，固定种子，百分位区间仅描述本样本波动。",
        ],
        audit=[
            "整组与分项复核只影响工程处置。原始分项按完整加情态一对一对照，仅作表面一致性诊断。",
            "另用独立的支持与错误配对题测试复核，按原有分项复核提示和证据校验，分开提交，不回流。每条至多一对，有证据才出题。",
            "支持、可省为接受，反驳、无据、缺项为拒绝，待定或缺失无效为未定。误放以错误题为分母，误拒以正确题为分母，未定以全部题为分母。",
        ]),
    failure="停在预算、调用状态不明或来源完整性异常处。禁止用重试挑回复。保留首轮结果，后续修改只能另测。",
    budget=dict(cap=task.CAP, scale=task.SCALE, shared=True, priority=["初读", "双层复核", "配对题"]),
    publication=dict(issued=0, authority="draft_only", reference="assistant_only", allow_release=False))


def baseline():
    todo, digests = TARGETS[:], {}
    while todo:
        name = todo.pop()
        if name in digests:
            continue
        b = (CODE / (name + ".py")).read_bytes()
        ensure(not re.search(rb"sk-[A-Za-z0-9_-]{20,}", b), "Unexpected credential literal")
        digests[name] = sha256(b).hexdigest()
        for n in ast.walk(ast.parse(b.decode("utf-8-sig"))):
            names = [n.module] if isinstance(n, ast.ImportFrom) else (
                [t.name for t in n.names] if isinstance(n, ast.Import) else [])
            todo.extend(x for x in names if x and x.startswith("caac_"))
    digests = dict(sorted(digests.items()))
    ensure(sha256(json.dumps(digests).encode()).hexdigest() == ORIGINAL, "Changed baseline")
    return digests


def archive():
    base = baseline()
    files = [CODE / (name + ".py") for name in base]
    files += [CODE / "caac_general_eval.py", CODE / "caac_general_lock.py",
              sg.ROOT / "pyproject.toml", sg.ROOT / "uv.lock"]
    payload, buf = {}, io.BytesIO()
    with ZipFile(buf, "w") as out:
        for f in sorted(files):
            name = f.relative_to(sg.ROOT).as_posix()
            data = f.read_bytes()
            item = ZipInfo(name)
            item.create_system, item.external_attr = 3, 0o100644 << 16
            out.writestr(item, data)
            payload[name] = sha256(data).hexdigest()
    ensure(all(payload["scripts/"+k+".py"] == v for k, v in base.items()), "Concurrent write")
    return buf.getvalue(), dict(original=ORIGINAL, source_graph=ctx.gate.SOURCE_SHA,
        version=sys.version.split()[0], files=payload, archive_sha=sha256(buf.getvalue()).hexdigest(),
        options=dict(deepseek=task.flash.OPTIONS, qwen=task.batch.OPTIONS, urls=task.URLS,
                     steps=task.STEPS, dynamic_max_tokens=True),
        prompts={n: sg.digest(getattr(task, n)) for n in ("EXTRACT", "BLIND", "SCHEMA", "JUDGE")},
        design=PLAN)


def validate(expected_hash):
    ensure(sg.file_sha(REG) == expected_hash, "Registration changed")
    data = ctx.read(REG)
    ensure(data["original"] == ORIGINAL and data["design"] == PLAN and data["version"] == sys.version.split()[0]
           and sg.file_sha(ARCHIVE) == data["archive_sha"], "Frozen environment or plan changed")
    for path, sha in data["files"].items():
        ensure(sg.file_sha(sg.ROOT / path) == sha, "Frozen source drift: " + path)
    return data


def register():
    ROOT.mkdir(exist_ok=True, parents=True)
    if not REG.exists():
        ensure(all(p == ARCHIVE for p in ROOT.iterdir()), "Late program registration")
    payload, record = archive()
    if not ARCHIVE.exists():
        with ARCHIVE.open("xb") as out:
            out.write(payload)
    ensure(ARCHIVE.read_bytes() == payload, "Different source archive")
    ctx.freeze(REG, record)
    validate(sg.file_sha(REG))
    print(sg.file_sha(REG), sg.file_sha(ARCHIVE), len(record["files"]))


if __name__ == "__main__":
    register()

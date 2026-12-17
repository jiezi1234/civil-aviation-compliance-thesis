"""Position-aware action inventory. Only the current target can supply anchors."""
from collections import Counter, defaultdict
import re

import caac_prompt_pilot as pilot

NORM = ("要求", "后果")
# A recall aid, not a closed vocabulary. Keep a compound intact if its head changes agency.
COMPOUNDS = "同意撤销 同意变更 组织完成 组织引导 督促检查 开放使用".split()
VERBS = """检查 清理 核实 核对 核验 查验 审核 复核 审批 审查 批准 同意 撤销 变更 注销
提交 申请 提出 受理 收到 颁发 颁布 发出 发布 出具 通知 公告 上报 报送 报告 抄送 送达
保存 保管 留存 存档 归档 记录 登记 填写 编制 录入 建立 维护 制定 修订 公开 提供 更新
停止 责令 没收 并处 处以 罚款 改正 暂停 拒绝 允许 限制 延长 缩短 关闭 开放 办理 履行
联络 搜寻 查明 处理 处置 托运 收运 载运 承运 投保 确定 配备 配置 遵守 保持 发现
移交 移送 接收 调查 组织 落实 安排 实施 加强 完善 强化 设置 清除 去除 通报
签发 签署 签字 核准 培训 评估 检测 维修 监测 预警 监督 纠正 整改 取消 通知 要求
高于 低于 大于 小于 超过 少于 多于 达到""".split()
WORDS = sorted(set(COMPOUNDS + VERBS), key=lambda k: (-len(k), k))
CANDIDATE = re.compile("|".join(WORDS) + r"|(?<=不)[作做](?=[\u4e00-\u9fff])")
MODAL = re.compile(r"不得|禁止|严禁|不应当|不应|应当|必须|可以|方可|有权|无需|不必|应(?!用|急|对|答)|须")
PREFIX = re.compile(r"^(?:不得|禁止|严禁|不应当|不应|应当|必须|可以|方可|无需|不必|不|未|应|须)(?=.)")
ENUM = re.compile(r"(?m)(?:^|(?<=[：:；;]))[ \t　]*[（(][一二三四五六七八九十百\d]+[）)]")
TRIGGER = re.compile(r"(?:有|出现|遇到|存在)(?:以下|下列)(?:情形|情况|行为)之一")
HEADING = re.compile(r"履行(?:以下|下列)程序[：:]")
COMMAND = re.compile(r"责令(?:限期|立即|停止|停业|改正|整改|退还|消除|恢复|暂停|关闭|撤销)")
SKIPS = ("条件", "内容", "材料", "总领", "背景", "定语", "待核")


def core(raw):
    """Only shorten a predicate on evidence of a recognized head."""
    word = PREFIX.sub("", raw, count=1)
    if word in WORDS or word in ("作", "做"):
        return word
    if COMMAND.match(word):
        return "责令"
    return raw


def list_ranges(t):
    """Return scoped enumerations under a condition or a procedural heading."""
    result = []
    for header in TRIGGER.finditer(t):
        stop = re.search(r"[。；：:\n]", t[header.end():])
        if not stop or stop[0] not in "：:":
            continue
        begin = header.end() + stop.end()
        end = t.find("。", begin)
        end = len(t) if end < 0 else end
        starts = [m.start() for m in ENUM.finditer(t, begin, end)]
        if starts and not t[begin:starts[0]].strip():
            terms = []
            for a, b in zip(starts, starts[1:] + [end]):
                term = t[a:b].strip().rstrip("；;")
                a = t.index(term, a, b)
                terms.append((a, a+len(term)))
            result.append((header.start(), begin, terms))
    return result


def function(t, a, b, ranges):
    if any(x <= a < y for _, _, terms in ranges for x, y in terms):
        return "条件"
    if HEADING.match(t, a) and ENUM.search(t, b):
        return "总领"
    left = re.split(r"[，,。；;：:\n]", t[:a])[-1]
    right = t[b:]
    if re.search(r"(?:将|把|对|有关)[^，。；]{0,16}$", left) and re.match(
            r"(?:[和与、及][^，；。]{1,8})?(?:情况|结果|记录|报告|信息|材料)(?:予以|进行|及时)?(?:上报|提交|报送|公示|存档|归档|公布|通知)", right):
        return "内容"
    if re.search(r"责令(?:立即|限期)?$", left):
        return "内容"
    return ""


def candidates(job):
    found = {}
    for key, seg in pilot.targets(job).items():
        t = seg["text"]
        ranges = list_ranges(t)
        for i, m in enumerate(CANDIDATE.finditer(t), 1):
            a, b = m.span()
            cid = f"{key}.{i}"
            found[cid] = dict(cid=cid, target=key, word=m[0], a=a, b=b,
                              hint=function(t, a, b, ranges))
    return found


def route(job, found):
    initial = pilot.route(job)
    if initial != "direct":
        return initial
    counts = Counter((c["target"], c["word"]) for c in found.values())
    if any(n > 1 for n in counts.values()) or any(
            re.search(r"、|或者|也可以|并(?:且|应|将|进行)?|和|以及|分别", s["text"])
            and sum(c["target"] == k for c in found.values()) >= 2
            for k, s in pilot.targets(job).items()):
        return "split"
    return initial


def occurrences(text, word):
    return [m.start() for m in re.finditer("(?=" + re.escape(word) + ")", text)] if word.strip() else []


def anchor(seg, item, found, cid="", branch=""):
    """Resolve an untrusted selector inside a unique literal quote. Offsets are never model-supplied."""
    t, q, key = seg["text"], item["quote"], item["target"]
    starts = occurrences(t, q)
    if len(starts) != 1:
        raise ValueError("ambiguous_quote")
    lo = starts[0]
    word = core(item["focus"]) if item["kind"] in NORM else item["focus"]
    if item["focus"] not in q or not word.strip():
        raise ValueError("focus_outside_quote")
    possible = [lo+i+item["focus"].index(word) for i in occurrences(q, item["focus"])]
    if cid:
        rec = found.get(cid)
        if not rec or rec["target"] != key or rec["word"] != word or rec["a"] not in possible:
            raise ValueError("bad_selector")
        a = rec["a"]
    else:
        if len(possible) != 1:
            raise ValueError("ambiguous_focus")
        a = possible[0]
        cid = next((k for k, c in found.items() if c["target"] == key and c["a"] == a
                    and c["word"] == word), "")
    b = a + len(word)
    if item["kind"] in NORM:
        if len(word) > 10 or re.search(r"[，,。；;：:…\n!?！？.]", word):
            raise ValueError("invalid_predicate")
        if any(c["target"] == key and c["word"] in COMPOUNDS and c["a"] <= a and b <= c["b"]
               and word != c["word"] for c in found.values()):
            raise ValueError("compound_fragment")
    part = None
    if branch:
        locs = occurrences(q, branch)
        if len(locs) != 1:
            raise ValueError("bad_branch")
        x = lo + locs[0]
        if max(x, a) < min(x + len(branch), b):
            raise ValueError("overlapping_branch")
        part = [seg["start"] + x, seg["start"] + x + len(branch)]
    return dict(target=key, cid=cid, word=word, a=a, b=b, branch=part)


def check(job, rows, skips, found):
    """Validate coverage before role completion, and again after any revision."""
    items, positions, issues, changes = [], [], [], []
    assigned = defaultdict(list)
    src = pilot.targets(job)
    for i, row in enumerate(rows):
        item = dict(row)
        cid, branch = item.pop("cid", ""), item.pop("branch", "")
        items.append(item)
        pos = None
        try:
            if item["target"] not in src:
                raise ValueError("unknown_target")
            seg = src[item["target"]]
            pos = anchor(seg, item, found, cid, branch)
            if item["focus"] != pos["word"]:
                changes.append([i, item["focus"], pos["word"]])
                item["focus"] = pos["word"]
            if pos["cid"]:
                assigned[pos["cid"]].append(i)
            if item["kind"] in NORM:
                hint = function(seg["text"], pos["a"], pos["b"], list_ranges(seg["text"]))
                if hint:
                    issues.append(f"{i}:check_{hint}")
                for j, prev in enumerate(positions):
                    if not prev or prev["target"] != pos["target"] or items[j]["kind"] not in NORM:
                        continue
                    if max(prev["a"], pos["a"]) < min(prev["b"], pos["b"]):
                        pa, pb = prev["branch"], pos["branch"]
                        if not pa or not pb or max(pa[0], pb[0]) < min(pa[1], pb[1]):
                            issues.extend([f"{k}:action_overlap" for k in (i, j)])
        except ValueError as exc:
            issues.append(f"{i}:{exc}")
        positions.append(pos)
    for k in skips:
        if k not in found or k in assigned or skips[k] not in SKIPS:
            issues.append("invalid_skip:"+k)
    coverage = {}
    for k, c in found.items():
        reason = skips.get(k)
        coverage[k] = assigned.get(k) or reason or "未解释"
        if k in assigned:
            continue
        if not reason or reason == "待核":
            issues.append("unresolved:"+k)
        elif c["hint"] and reason != c["hint"]:
            issues.append("check_skip:"+k)
        elif not c["hint"]:
            t = src[c["target"]]["text"]
            left = t[:c["a"]]
            if (re.search(r"(?:应当|不得|必须|严禁|禁止|也可以|并进行)(?:及时|立即)?$", left)
                    or any(j in assigned and v["target"] == c["target"] and
                           v["b"] < c["a"] and re.fullmatch(r"(?:、|和|及|与|或者|或|并|并且)", t[v["b"]:c["a"]])
                           for j, v in found.items())):
                issues.append("check_parallel:"+k)
    return dict(items=items, positions=positions, issues=sorted(set(issues)), coverage=coverage, changes=changes)

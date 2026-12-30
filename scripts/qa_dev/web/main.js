"use strict";
const $ = id => document.getElementById(id);
const KEY = "caac.conversation";
const names = {clarify:"待补充",source_only:"条文查证",insufficient_path:"路径不足",
  conversation:"民航合规助手",outside:"超出服务范围",empty:"未找到依据",scope_mismatch:"需重新核对条件",
  invalid_evidence:"依据核验失败",unavailable:"服务不可用",graph_unavailable:"图谱暂不可用",
  timeout:"查询超时",budget_exceeded:"超出查询范围",option_unavailable:"分支不可选",
  unsupported_scope:"款项无法定位"};
const modes = {local:"本地查证",replay:"模型回放",online:"在线检索"};
const reasons = {ambiguous_goal:"确认问题方向", ambiguous_document:"确认文件", missing_scope:"确认适用范围",
  ambiguous_version:"确认法规版本", version_not_found:"未定位到所选版本", unverified_version:"版本效力待核对",
  tool_rejected:"工具参数未通过核验",
  missing_fact:"待补充条件", missing_event:"确认事件情况", conflicting_facts:"条件冲突", choose_reference:"选择引用",
  conflicting_identity:"文件信息不一致", multiple_addresses:"请分开核对", indistinguishable_sources:"来源待核对",
  conflicting_sources:"依据待核对", no_candidates:"未检索到依据", document_not_found:"未定位到条文",
  keyword_only:"仅有关键词候选", chat_timeout:"模型响应超时", model_budget:"本轮时间不足",
  model_unavailable:"模型暂不可用", chat_circuit:"模型调用已暂停", invalid_response:"模型返回格式异常",
  index_unavailable:"检索服务暂不可用", index_incomplete:"部分检索未完成", source_unavailable:"原文暂时无法读取",
  tool_error:"工具执行异常", tool_timeout:"工具执行超时", service_error:"查证中断", turn_timeout:"本轮查证超时",
  no_direct_evidence:"依据不足", unresolved_scope:"适用范围未确定", selection_unavailable:"选句服务不可用"};
function resultLabel(t) {
  const choice = t.decision;
  if (t.candidate_only && t.status==="source_only") return "候选原文，待核对";
  if (t.coverage?.complete===false) return "已核对部分路径";
  if (t.breakdown?.complete) return "分项对照";
  if (choice?.reason==="comparison_targets") return "待确认比较项";
  if (choice?.conditional) return "分情形查证";
  if (choice?.partial) return choice.action==="clarify" ? "部分已查证，需补充信息" : "部分已查证，仍缺依据";
  return reasons[choice?.reason] || names[t.status] || "查证结果";
}
const decisions = {policy:"本地规则",model:"在线模型",replay:"模型回放"};
const modelName = id => id==="deepseek-flash" ? "DeepSeek Flash" : id;
const phases = {parse:"理解问题",agent:"选择工具",select:"选取原文",
  compare_plan:"拆分比较项",compare_align:"逐项核对原文"};
const toolNames = {search_clauses:"检索条款",lookup_entities:"定位实体",
  find_clause_paths:"查图谱路径",get_clauses:"核验原文"};
const backends = {chroma:"Chroma",lexical:"本地关键词",entity_index:"实体索引",
  "chroma+fts5":"Chroma 向量与 FTS5 关键词",fts5:"FTS5 关键词",
  "entity_index+neo4j":"实体索引与 Neo4j",neo4j:"Neo4j",sqlite:"SQLite",none:"未完成"};
const safeguards = {
  wrong_seed:"模型选择的起点无法核对事件前提，已按规则重新定位起点。",
  incomplete_evidence_request:"模型选择的证据与整条路径不符，已按完整路径核对。",
  unusable_selection:"模型选取的编号超出候选范围，已改用本轮检索结果。",
  invalid_args:"上一步的参数未通过核验，这一步改由规则处理。",
  unresolved_mention:"上一步未定位到指定的事件，这一步按原问题重新核对。",
  expected_one_tool:"模型未给出唯一的工具提议，已按规则处理。",
  missing_tool_call:"模型返回内容中没有工具调用，已按规则处理。",
  multiple_tool_calls:"模型在同一步提出多次调用，已按规则改为单步处理。",
  invalid_tool_type:"模型提议的调用类型不受支持，已按规则处理。",
  incomplete_tool_response:"模型的工具提议未完整返回，已按规则处理。",
  invalid_tool_arguments:"模型返回的工具参数格式有误，已按规则处理。",
  JSONDecodeError:"模型返回的参数无法解析，已按规则处理。",
  planner_unavailable:"模型暂时无法选择工具，已按规则处理。",
  chat_timeout:"模型选择工具时超时，已按规则处理。",
  planner_budget:"已改用规则选择工具，留出核对原文的时间。",
  chat_circuit:"模型服务暂时中断，已改用本地规则。",
  cache_miss:"本轮没有匹配的模型决策，后续由本地规则选择工具。"
};
const issueNames = {
  tool_not_allowed:"工具不在本步可用范围内", arguments_not_object:"工具参数不是对象",
  missing_field:"缺少必填参数", unexpected_field:"包含未定义的参数", invalid_choice:"参数选项无效",
  wrong_type:"参数类型有误", invalid_combination:"参数重复或组合无效", out_of_range:"参数长度或数值超出范围",
  invalid_format:"参数格式有误", query_changed:"检索问题与原问题不一致", path_unavailable:"当前没有可用的图谱路径工具",
  unconfirmed_seed:"起点未经本轮确认", root_changed:"继续追溯时更换了起点", relations_out_of_scope:"关系类型超出本轮范围",
  depth_out_of_scope:"跳数超出本轮范围", paths_out_of_scope:"路径条数超出本轮范围", path_mismatch:"路径与本轮请求不符",
  path_not_extended:"重复查找同一条路径，未扩大深度或关系范围", ungranted_ids:"请求包含本轮未授权的编号"
};
function describeIssue(issue) {
  if (issue.code==="mention_not_observed")
    return "共 "+issue.total+" 项，其中 "+issue.rejected+" 项无法在问题、已确认名称或展示的候选原文中逐字核对。未执行本次实体查询。";
  if (issue.code==="tool_not_allowed" && issue.available?.length)
    return "本步只允许"+issue.available.map(k=>toolNames[k]).join("、")+"。";
  const field = issue.field ? "（"+issue.field+"）" : "";
  return (issueNames[issue.code] || "参数校验未通过")+field+"。";
}
let session, token = sessionStorage.getItem(KEY), busy = false, health, editing = false;
const fields = {
  domestic:["事发地点","境内","境外"],
  confirmed:["外来物损伤","已确认","已排除"],
  reportable:["报告标准","符合","不符合"],
  emergency:["事件类别","紧急","非紧急"],
  is_atc:["空管单位涉事","是","否"],
};

function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function button(text, fn, cls) {
  const b = node("button", text, cls);
  b.type = "button";
  b.addEventListener("click", fn);
  return b;
}
async function api(path, method="GET", data) {
  const headers = {};
  if (token && path.startsWith("/sessions/")) headers.Authorization = "Bearer " + token;
  if (data) headers["Content-Type"] = "application/json";
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort(), path==="/sessions/turns" ? 45000 : 12000);
  try {
    const r = await fetch(path,{headers,method,body:data ? JSON.stringify(data) : undefined,
      cache:"no-store",signal:controller.signal});
    if (r.status===204) return;
    const reply = await r.json();
    if (!r.ok) {
      const err = new Error(typeof reply.detail==="string" ? reply.detail : "无法提交，请检查输入内容。");
      err.status = r.status;
      throw err;
    }
    return reply;
  } finally {
    clearTimeout(timer);
  }
}
function lock(value) {
  busy = value;
  $("send").firstChild.nodeValue = value ? "查证中…" : "发送";
  $("send").disabled = busy || !$("question").value.trim() || !session;
  $("question").disabled = busy || !session;
  $("clear").disabled = busy || !session?.history.length;
  $("action").disabled = busy;
  $("browse").disabled = busy;
  for (const b of document.querySelectorAll("#starters button,.suggestions button,#notice button,#quick button,#quick select,#conditions select,#references button,#traceControls select"))
    b.disabled = value;
  if ($("apply")) $("apply").disabled = value || !editing;
}
async function connect() {
  if (token) {
    try {
      session = await api("/sessions/current");
      return;
    } catch (e) {
      if (![401,404,409].includes(e.status)) throw e;
      $("notice").textContent = "上次会话已失效，已开始新会话。";
    }
  }
  const data = await api("/sessions","POST");
  token = data.token;
  sessionStorage.setItem(KEY,token);
  session = data.session;
}
function panel(open) {
  $("context").classList.toggle("open",open);
  $("toggle").setAttribute("aria-expanded",String(open));
  document.querySelector(".workspace").inert = open;
  if (open) $("close").focus();
}
function reveal(box) {
  requestAnimationFrame(()=>{
    if (!box.open || !box.isConnected) return;
    const thread = $("thread");
    let focus;
    if (box.dataset.part!=null) {
      for (const mark of box.querySelectorAll("mark[data-pos]")) {
        const active = mark.dataset.pos===box.dataset.part;
        mark.classList.toggle("picked",active);
        mark.classList.toggle("other",!active);
        if (active) focus = mark;
      }
    }
    const rect = (focus || box).getBoundingClientRect(), viewport = thread.getBoundingClientRect();
    if (rect.bottom>viewport.bottom || rect.top<viewport.top) {
      thread.scrollTop += Math.min(rect.top-viewport.top-8,rect.bottom-viewport.bottom+12);
    }
  });
}
function sourceDetails(t,c) {
  const box = node("details",undefined,"source");
  box.dataset.ref = c.ref;
  const title = node("summary");
  const label = node("span",c.title+" · "+c.label);
  if (t.candidate_only) label.append(node("small","候选","support warning"));
  else if (c.origin==="support") label.append(node("small","佐证","support"));
  const pub = t.document_info?.[c.ref];
  if (pub) {
    const parts = [pub.amendment && "修改决定", pub.code, pub.listed && "目录日期 "+pub.listed,
                   pub.copies>1 && pub.copies+" 处正文一致"].filter(Boolean);
    if (parts.length) label.append(node("small",parts.join(" · "),"publication"));
  }
  title.append(node("b",c.ref),label,node("span","查原文","hint"));
  const body = node("div",undefined,"sourceText");
  box.append(title,body);
  box.ontoggle = async () => {
    title.lastChild.textContent = box.open ? "收起" : "查原文";
    if (!box.open) return;
    if (box.dataset.loaded) return reveal(box);
    box.dataset.loaded = "busy";
    body.replaceChildren(node("small","正在核对原文和文件版本…"));
    try {
      const {source,start,end,focus} = await api("/sessions/turns/"+t.revision+"/sources/"+c.ref);
      const chars = Array.from(source.span[2]);
      if (source.unit_id!==c.unit_id || start!==c.start || end!==c.end ||
          chars.slice(start,end).join("")!==focus || focus!==c.focus)
        throw new Error("evidence mismatch");
      const text = node("p");
      const positions = t.breakdown ? comparisonSpans(t) : t.paths
        .filter(path=>path.source==="neo4j_cross").flatMap(path=>path.steps.flatMap(step=>step.evidence));
      const anchors = positions.filter(e=>e.ref===c.ref).sort((a,b)=>a.start-b.start);
      if (anchors.length) {
        // The citation envelope may contain unrelated provisions between two anchors.
        const ranges = [];
        for (const a of anchors) {
          if (!(start<=a.start && a.start<a.end && a.end<=end)) throw new Error("bad anchor");
          const last = ranges.at(-1);
          if (last && a.start<last.end) last.end = Math.max(last.end,a.end);
          else ranges.push({start:a.start,end:a.end});
        }
        let at = 0;
        for (const r of ranges) {
          const mark = node("mark");
          appendExcerpt(mark,chars.slice(r.start,r.end).join(""));
          if (t.breakdown) mark.dataset.pos = r.start+"-"+r.end;
          text.append(chars.slice(at,r.start).join(""),mark);
          at = r.end;
        }
        text.append(chars.slice(at).join(""));
      } else if (start===0 && end===chars.length) text.textContent = focus;
      else text.append(chars.slice(0,start).join(""),node("mark",focus),chars.slice(end).join(""));
      const info = node("div",undefined,"origin");
      let page = "";
      if (source.page_start) {
        const range = source.page_end && source.page_end!==source.page_start ? "–"+source.page_end : "";
        page = " · 第 "+source.page_start+range+" 页";
      }
      info.append(node("small","原文已核对"+page+" · 文件摘要 "+source.file_sha256.slice(0,10)));
      if (/^https?:\/\//i.test(source.url)) {
        const a = node("a","打开来源文件");
        a.href = source.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        info.append(a);
      }
      body.replaceChildren(text,info);
      if (source.flags?.length) {
        const flags = Array.isArray(source.flags) ? source.flags.join("、") : source.flags;
        body.prepend(node("small","解析标记 · "+flags,"warning"));
      }
      box.dataset.loaded = "yes";
    } catch {
      body.replaceChildren(node("small","该轮引文未能核对。请刷新会话后重新查证。","warning"));
      delete box.dataset.loaded;
    }
    reveal(box);
  };
  return box;
}
const relationNames = {
  REFINES_PROCEDURE:"细化程序",SPECIFIES_DEADLINE:"规定时限",REFERS_TO:"引用",
  STATES:"规定动作",RESPONSIBLE:"责任主体",REGULATES_OBJECT:"规制对象",
  REQUIRES_CONDITION:"适用条件",EXCEPT_WHEN:"例外情形",NOTIFIES:"通知对象",
  TARGETS_PARTY:"适用对象",USES_MATERIAL:"使用材料",ENFORCED_BY:"执行主体"
};
function openProof(turn,ref,part) {
  const source = [...turn.querySelectorAll(".source")].find(el=>el.dataset.ref===ref);
  if (!source) return;
  if (part) source.dataset.part = part.start+"-"+part.end;
  if (source.open) reveal(source);
  else source.open = true;
  source.querySelector("summary").focus({preventScroll:true});
}
function comparisonSpans(t) {
  return [...t.breakdown.common,...t.breakdown.items.flatMap(item=>item.evidence)];
}
function appendExcerpt(container,text) {
  // Wide digits break individually on mobile. Preserve the literal characters
  // and offsets, while keeping short measurements together on one line.
  let at = 0;
  const measurement = /[0-9０-９]{1,8}(?:[.．][0-9０-９]{1,3})?[ 　]?(?:个工作日|个日历月|工作日|小时|分钟|厘米|毫米|千米|千克|万元|元|米|天|日|月|年|倍|块|Wh|kg|g|%|％)/gu;
  for (const found of text.matchAll(measurement)) {
    container.append(text.slice(at,found.index),node("span",found[0],"measurement"));
    at = found.index + found[0].length;
  }
  container.append(text.slice(at));
}

function comparisonBody(turn,t,content) {
  // Only bind an actual, position-checked quote in this turn. An E-number
  // occurring in the user's label or inside a quotation is just text.
  const result = node("p",undefined,"answer comparison");
  const labels = new Map(t.breakdown.items.map((it,i)=>[
    t.breakdown.group ? it.label : (i+1)+". "+it.label, it.evidence.length>0
  ]));
  if (t.breakdown.common.length) labels.set("共同依据",true);
  function prose(s) {
    for (const line of s.split(/(\n)/)) {
      if (labels.has(line)) result.append(node("strong",line,labels.get(line)?"":"warning"));
      else result.append(line);
    }
  }
  let at = 0;
  for (const part of comparisonSpans(t)) {
    const c = t.citations.find(c=>c.ref===part.ref);
    if (!c || !(c.start<=part.start && part.start<part.end && part.end<=c.end)) continue;
    const excerpt = Array.from(c.focus).slice(part.start-c.start,part.end-c.start).join("");
    const ref = "["+c.ref+"]";
    const pos = content.indexOf(ref+" "+excerpt,at);
    if (pos<0) continue;
    prose(content.slice(at,pos));
    const jump = button(ref,()=>openProof(turn,c.ref,part),"answerRef");
    jump.title = "定位《"+c.title+"》"+c.label+"中的这段原文";
    jump.setAttribute("aria-label",jump.title);
    result.append(jump," ");
    appendExcerpt(result,excerpt);
    at = pos+ref.length+1+excerpt.length;
  }
  prose(content.slice(at));
  return result;
}
function answerBody(turn,t,content) {
  if (t.breakdown) return comparisonBody(turn,t,content);
  const answer = node("p",undefined,"answer");
  if (!t.coverage) {
    answer.textContent = content;
    return answer;
  }
  // References are local to this history entry. Never infer a target from
  // user text or generate a source request from a model-supplied URL.
  for (const part of content.split(/(\[E[1-5]\])/)) {
    const c = t.citations.find(c=>"["+c.ref+"]"===part);
    if (!c) {
      answer.append(part);
      continue;
    }
    const jump = button(part,()=>openProof(turn,c.ref),"answerRef");
    jump.title = "查看本轮 "+c.ref+"《"+c.title+"》"+c.label;
    jump.setAttribute("aria-label",jump.title);
    const tail = answer.lastChild;
    const at = tail?.nodeType===Node.TEXT_NODE ? tail.data.lastIndexOf(c.label) : -1;
    if (at>=0 && tail.length-at<=48 && !tail.data.slice(at).includes("\n")) {
      const unit = node("span",undefined,"clauseRef");
      unit.append(tail.splitText(at),jump);
      answer.append(unit);
    } else {
      answer.append(jump);
    }
  }
  return answer;
}
function hopEvidence(t,step,index) {
  const detail = node("details",undefined,"hop");
  const head = node("summary");
  head.append(node("b","第 "+(index+1)+" 跳"),node("span",step.reason),
    node("small",step.qualifier || relationNames[step.relation]));
  detail.append(head);
  const conditions = Object.entries(step.conditions).map(([k,v])=>factText(k,v));
  if (conditions.length) detail.append(node("p","前提　"+conditions.join("，"),"gate"));
  for (const proof of step.evidence) {
    const c = t.citations.find(c=>c.ref===proof.ref);
    const fragment = Array.from(c.focus).slice(proof.start-c.start,proof.end-c.start).join("");
    const p = node("div",undefined,"proof");
    const open = button(proof.ref+"　"+proof.role+" · 第 "+(proof.start+1)+"–"+proof.end+" 字",
      ()=>openProof(detail.closest(".turn"),proof.ref),"jump");
    open.title = "打开该轮原文";
    p.append(open,node("p",fragment));
    detail.append(p);
  }
  detail.ontoggle = ()=>reveal(detail);
  return detail;
}
function routes(t) {
  const paths = t.paths;
  const box = node("details",undefined,"routes");
  const cross = paths[0].source==="neo4j_cross";
  const count = paths.length===1 ? paths[0].steps.length+" 跳" : "已核对 "+paths.length+" 条";
  const label = cross ? "Neo4j 跨条路径 · "+count : "Neo4j 候选路径 · "+paths.length+" 条";
  box.append(node("summary",label));
  if (cross) {
    box.classList.add("cross");
    if (t.route==="cross" && paths.length===1) box.open = true;
    const explicit = paths.every(path=>path.steps.every(s=>s.relation==="REFERS_TO"));
    box.append(node("small",(explicit?"明文引用":"业务关联待复核")+" · 逐跳展开可核对原文与条件"));
  } else {
    box.append(node("small","候选关系来自开发图谱，可能存在漏抽或错配，请以原文核对。"));
  }
  // Opening a history entry must not move the active turn out of view on redraw.
  if (!box.open) box.ontoggle = () => reveal(box);
  for (const path of paths) {
    if (cross && paths.length>1) box.append(node("strong","路径 "+path.option,"routeNumber"));
    const trail = node("ol");
    trail.append(node("li",path.start));
    for (const s of path.steps) {
      const link = node("li");
      const rel = node("small",relationNames[s.relation] || s.relation);
      rel.title = s.relation;
      link.append(rel,node("span",s.target+(s.qualifier || "").replace(/\s+/g,"")));
      trail.append(link);
    }
    box.append(trail);
    if (cross) {
      path.steps.forEach((s,i)=>box.append(hopEvidence(t,s,i)));
    }
    if (path.fragment) {
      const context = node("li",undefined,"pathFocus");
      const chars = Array.from(path.fragment);
      const start = path.offset;
      const term = path.steps[0].target;
      const size = chars.slice(start).join("").startsWith(term) ? Array.from(term).length : 1;
      context.append(node("small","第 "+(path.position+1)+" 字起"),chars.slice(0,start).join(""),
        node("mark",chars.slice(start,start+size).join("")),chars.slice(start+size).join(""));
      trail.append(context);
    }
  }
  if (cross) {
    const info = t.search;
    const stats = ["Neo4j 查询 "+info.queries+" 次","检查 "+info.expanded+" 条关系"];
    if (info.scope_stops) stats.push("款项范围外 "+info.scope_stops+" 条");
    if (info.cycles) stats.push("跳过循环 "+info.cycles+" 次");
    if (info.excluded_by_facts) stats.push("条件不符 "+info.excluded_by_facts+" 条");
    box.append(node("small",stats.join(" · "),"stats"));
  }
  return box;
}
function readout(step) {
  const n = step.count;
  const status = {empty:"无匹配",ambiguous:"存在同名候选",partial:"部分匹配",invalid_args:"参数被拒绝",
    unavailable:"服务不可用",timeout:"已超时",budget_exceeded:"达到上限",invalid_evidence:"校验失败"};
  const parts = [];
    if (step.status!=="ok" && !step.entity_matches)
      parts.push(reasons[step.error] || names[step.error] || status[step.status] || names[step.status] || step.status);
  if (step.tool==="search_clauses") {
    if (step.backend==="chroma+fts5") {
      parts.push("向量 "+step.vector_count+" 条","关键词 "+step.keyword_count+" 条",
        "重合 "+step.overlap+" 条");
    }
    if (n) parts.push(n+" 条候选");
  }
  if (step.tool==="lookup_entities") {
      const m = step.entity_matches;
      if (m) {
        if (m.ok) parts.push(m.ok+" 项唯一匹配");
        if (m.ambiguous) parts.push(m.ambiguous+" 项有多个候选");
        if (m.empty) parts.push(m.empty+" 项未匹配到实体");
      }
      if (n && !m) parts.push(n+" 个候选");
    if (step.roles) parts.push(step.roles+" 条角色关系");
  }
  if (step.tool==="find_clause_paths" && step.max_hops) {
    parts.push("到达 "+step.hops+" 跳",n+" 条路径");
  }
  if (step.tool==="get_clauses" && n) {
    parts.push(n+" 条原文");
    if (step.proofs) parts.push(step.proofs+" 处证据");
  }
  return parts.join(" · ");
}
function inferenceLog(box,data) {
  const issues = {rate_limited:"请求受限",embedding_timeout:"向量请求超时",connection_failed:"连接失败",
    embedding_circuit:"向量服务暂停调用",provider_unavailable:"上游服务暂不可用",provider_auth:"服务认证失败",
    planner_budget:"留出选句时间",call_limit:"达到调用上限"};
  for (const s of data.steps) {
    const stage = s.stage==="embedding" ? "生成检索向量" : phases[s.stage] || "模型请求";
    const cause = reasons[s.reason] || issues[s.reason] || "服务不可用";
    const result = s.status==="ok" ? "完成" : s.status==="skipped" ? "未发出（"+cause+"）" :
      s.status==="rejected" ? "返回格式未通过核验" : cause;
    const seconds = s.elapsed_ms<10 ? "少于 0.01 秒" : (s.elapsed_ms/1000).toFixed(2)+" 秒";
    const duration = s.status==="skipped" ? "" : " · "+seconds;
    const label = stage+(s.attempt>1 ? "（重试）" : "")+" · "+result+duration;
    box.append(node("small",label,s.status==="ok" ? "" : "guard"));
  }
}
function toolLog(a) {
  const box = node("details",undefined,"tool-log");
  const label = a.tools.length ? "Agent 工具记录 · "+a.tools.length+" 次调用" : "模型调用记录";
  box.append(node("summary",label));
  const list = node("ol");
  for (const step of a.tools) {
    const row = node("li");
    const task = node("div");
    task.append(node("b",toolNames[step.tool] || "未知工具"),node("code",step.tool));
    const result = node("div",readout(step),"observed");
    const who = step.by==="model" && a.inference ? modelName(a.inference.chat_model) : decisions[step.by];
    const by = node("small",who+" · "+backends[step.backend]+" · "+step.elapsed_ms+" ms");
    row.append(task,result,by);
    if (step.candidate_ids?.length) {
      const ids = node("details",undefined,"candidate-ids");
      ids.append(node("summary","供选择的 "+step.candidate_ids.length+" 个候选编号"));
      for (const id of step.candidate_ids) ids.append(node("code",id));
      row.append(ids);
    }
    if (step.diagnostic) row.append(node("p",describeIssue(step.diagnostic),"guard"));
    if (step.guard_detail) {
      const attempted = toolNames[step.guard_detail.tool] || "未知工具";
      row.append(node("p","模型提议未执行（"+attempted+"）。"+describeIssue(step.guard_detail)+"本步由规则接手。","guard"));
    } else if (step.guard) {
      const reason = step.replaces && step.guard==="invalid_args" ?
        "第 "+step.replaces+" 步参数未通过核验，本步由规则接手。" : safeguards[step.guard];
      row.append(node("p",reason || "此次模型提议不可用，已改用本地规则。","guard"));
    }
    list.append(row);
  }
  if (a.tools.length) box.append(list);
  if (a.inference?.steps?.length) {
    inferenceLog(box,a.inference);
  } else if (a.inference) {
    const data = a.inference;
    const counts = Object.entries(phases).map(([k,label])=>{
      const n = data.chat_stages.filter(s=>s===k).length;
      return n ? label+" "+n+" 次" : "";
    }).filter(Boolean);
    if (counts.length) box.append(node("small",modelName(data.chat_model)+" · "+counts.join(" · ")));
    if (data.embeddings) box.append(node("small",data.embedding_model+" · 生成检索向量 "+data.embeddings+" 次"));
    if (data.rejected_stages?.length) {
      const stepNames = data.rejected_stages.map(s=>s==="embedding" ? "生成检索向量" : phases[s] || "模型输出");
      box.append(node("small",stepNames.join("、")+"有返回，但未通过格式核验。","warning"));
    }
    if (data.failed) box.append(node("small",data.failed+" 次在线请求未完成。","warning"));
  }
  box.append(node("small","本轮用时 "+(a.elapsed_ms/1000).toFixed(2)+" 秒"));
  if (a.mode==="replay") box.append(node("small","回放的是模型选择，工具会重新查库。"));
  box.append(node("small","查询日期 "+a.as_of+" · 开发版本 "+a.release_id.slice(0,8)+" · 条款有效期未核定"));
  box.ontoggle = ()=>reveal(box);
  return box;
}
let prompts = [];
function starter(s,action) {
  const b = button("",action,"starter");
  const arrow = document.createElementNS("http://www.w3.org/2000/svg","svg");
  arrow.setAttribute("viewBox","0 0 20 20");
  arrow.setAttribute("aria-hidden","true");
  const line = document.createElementNS(arrow.namespaceURI,"path");
  line.setAttribute("d","M3 10h13M10 4l6 6-6 6");
  line.setAttribute("fill","none");
  line.setAttribute("stroke","currentColor");
  line.setAttribute("stroke-width","1.6");
  arrow.append(line);
  b.append(node("b",s.title),node("span",s.message),arrow);
  return b;
}
function fillExample(s) {
  const input = $("question");
  if (busy || !session) return;
  if (input.value.trim() && !prompts.some(item=>item.message===input.value)) {
    $("notice").textContent = "输入框里还有草稿。请先发送或清空，再选择示例。";
    input.focus();
    return;
  }
  $("notice").textContent = "";
  input.value = s.message;
  input.dispatchEvent(new Event("input"));
  input.focus();
}
function promptExamples() {
  const box = node("div",undefined,"suggestions");
  box.append(node("small","点选示例，可编辑后发送"));
  for (const s of prompts) {
    const b = starter(s,()=>fillExample(s));
    b.setAttribute("aria-label","填入示例　"+s.message);
    box.append(b);
  }
  return box;
}
function renderTurn(t) {
  const wrap = node("article",undefined,"turn");
  wrap.setAttribute("aria-label","第 " + t.revision + " 轮");
  const social = t.status==="conversation";
  const meta = node("div",resultLabel(t),"meta");
  if (social) meta.classList.add("conversational");
  else if (t.status!=="source_only" || t.candidate_only) meta.classList.add("warning");
  let strategy = t.agent?.tools.length ?
    [...new Set(t.agent.tools.map(step=>decisions[step.by]))].join(" + ") : modes[t.model_mode];
  const inference = t.agent?.inference;
  const returned = (inference?.chat_stages.length || 0)
    + (inference?.rejected_stages?.filter(s=>s!=="embedding").length || 0);
  const attempts = inference?.steps?.filter(s=>s.stage!=="embedding" && s.status!=="skipped").length;
  if (attempts && attempts!==returned) {
    strategy = modelName(inference.chat_model)+" · "+attempts+" 次请求，"+returned+" 次返回";
  } else if (returned) {
    strategy = modelName(inference.chat_model)+" 实时 · "+returned+" 次模型调用";
  } else if (inference?.failed) {
    strategy = "在线调用未完成";
  }
  if (t.interrupted_ms!=null) strategy = "已停止等待 · "+(t.interrupted_ms/1000).toFixed(2)+" 秒";
  meta.append(node("small","第 " + t.revision + " 轮 · " + (social ? "本地回复" : strategy)));
  let content = t.answer;
  if (!t.coverage && !t.breakdown && !t.candidate_only && t.citations.length && t.status==="source_only" &&
      (t.action==="source" || t.model_mode!=="local"))
    content = t.citations.map(c=>"["+c.ref+"] "+c.focus).join("\n");
  if (t.action==="followup" && !t.breakdown && t.citations.length && !t.candidate_only)
    content = t.citations.map(c=>c.focus).join("\n");
  if (t.decision?.conditional)
    content = "原文按不同情形列出要求，尚未判定你的情况适用哪一项。\n"+content;
  // Show only a confirmed refinement from this exact turn. Historical answers
  // must never acquire the condition from a later correction.
  const chosen = session.context.refinements?.find(item=>item.turn===t.revision);
  if (t.comparison && t.status==="source_only" && !content.includes("假设"))
    content = "本轮只作假设比较，后续追问仍沿用原条件。\n"+content;
  else if (chosen && t.status==="source_only" && t.action==="refine" &&
           !["document","version","purpose"].includes(chosen.slot))
    content = "本轮核对范围为“"+chosen.value+"”。\n"+content;
  const submitted = Object.entries(t.submitted_facts || {}).map(([k,v])=>factText(k,v));
  wrap.append(node("p",[t.message,...submitted].join("\n"),"message"),meta,answerBody(wrap,t,content));
  if (t.source_variants?.length) {
    const variants = node("div",undefined,"variants");
    const first = t.source_variants[0];
    variants.append(node("small",[first.title,first.label,first.code].filter(Boolean).join(" · ")));
    t.source_variants.forEach((source,index)=>{
      const url = new URL(source.url);
      if (url.protocol!=="https:" || !/(^|\.)caac\.gov\.cn$/i.test(url.hostname)) return;
      const page = source.page_start;
      let where = "";
      if (page) {
        const end = source.page_end;
        where = " · 第 "+page+(end && end!==page ? "–"+end : "")+" 页";
        if (/\.pdf$/i.test(url.pathname)) url.hash = "page="+page;
      }
      const a = node("a","核对原件 "+(index+1)+where);
      a.href = url.href;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      variants.append(a);
    });
    wrap.append(variants);
  }
  if (t.degraded && t.degraded!=="selection_unavailable") {
    const reason = {insufficient_path:"图谱路径不足，仅展示原文。",
      vector_unavailable:"向量服务暂时不可用，本轮已改用关键词检索。",
      keyword_unavailable:"关键词检索暂时不可用，本轮只使用向量检索。"};
    wrap.append(node("small",reason[t.degraded] || "图谱服务暂时不可用，本轮未完成图谱增强。","warning"));
  }
  if (t.agent?.tools.length || inference?.steps?.length) wrap.append(toolLog(t.agent));
  const first = t.citations[0];
  if (first && t.route==="report_case" && t.status==="clarify" && first.label==="第七十五条")
    wrap.append(node("p",first.focus,"provision"));
  if (first && t.route==="local_lookup" && t.status==="source_only")
    wrap.append(node("p",first.focus,"provision"));
  if (first && t.status==="scope_mismatch") wrap.append(node("p",first.focus,"provision"));
  if (t.route==="report_case" && t.citations.at(-1)?.label==="第十五条")
    wrap.append(node("p",t.citations.at(-1).focus,"provision"));
  if (t.route==="cross" && t.paths.length) wrap.append(routes(t));
  if (first) {
    const list = node("div",undefined,"evidence");
    for (const c of t.citations) list.append(sourceDetails(t,c));
    wrap.append(list);
  }
  if (t.route!=="cross" && t.paths.length) wrap.append(routes(t));
  return wrap;
}
function factText(k,v) {
  const [label, yes, no] = fields[k];
  return label + " · " + (v==null ? "待确认" : v ? yes : no);
}
function showConditions() {
  if (matchMedia("(max-width:760px)").matches) panel(true);
  const target = document.querySelector("#conditions .needed select") || document.querySelector("#conditions select");
  target?.focus();
}
function editFacts(ctx) {
  const table = node("section");
  const heading = node("h3","事件条件");
  heading.append(node("small",ctx.pending.length?"待补 "+ctx.pending.length+" 项":"可更正或撤回",
                      ctx.pending.length?"warning":""));
  table.append(heading);
  const changes = {};
  const submit = button("应用条件",()=>{
    send("更新事件条件",{action:"followup",facts:changes});
  },"primary");
  submit.id = "apply";
  submit.disabled = true;
  for (const [key,[label,yes,no]] of Object.entries(fields)) {
    const pending = ctx.pending.includes(key);
    const value = ctx.facts[key] ?? null;
    const row = node("label",undefined,pending?"needed":"");
    const name = node("span",label);
    const source = ctx.basis[key];
    const detail = pending?"待补充":source?"第 "+source.turn+" 轮":"尚未提供";
    const desc = node("small",detail);
    if (source) desc.title = "第 "+source.turn+" 轮 · "+source.phrase;
    name.append(desc);
    const sel = node("select");
    sel.id = "field-" + key;
    sel.setAttribute("aria-label",label);
    for (const [text,v] of [["待确认",null],[yes,true],[no,false]]) {
      const opt = node("option",text);
      opt.value = String(v);
      opt.selected = value===v;
      sel.append(opt);
    }
    sel.onchange = () => {
      const choice = JSON.parse(sel.value);
      if (choice===value) delete changes[key];
      else changes[key]=choice;
      desc.textContent = choice===value ? detail : "未应用";
      editing = !!Object.keys(changes).length;
      submit.disabled = busy || !editing;
    };
    row.append(name,sel);
    table.append(row);
  }
  table.append(submit);
  return table;
}
function chooseOption(label,items,current,action) {
  const select = node("select");
  select.setAttribute("aria-label",label);
  for (const [value,text] of items) {
    const opt = node("option",text);
    opt.value = value;
    opt.selected = value===current;
    select.append(opt);
  }
  select.onchange = ()=>{
    const next = select.value;
    select.value = current;
    action(next);
  };
  return select;
}
function pathPanel(c) {
  const path = c.path;
  const box = node("section");
  box.id = "traceControls";
  box.append(node("h3","跨条追溯"));
  const sendChange = msg=>send(msg,{action:"followup"});
  const hops = [1,2,3].map(i=>[i,i+" 跳"]);
  const filters = ["所有关系","仅看明文引用","仅看业务关联"];
  const current = filters[path.relations.length===3 ? 0 : path.relations.length];
  const depth = node("label",path.exact ? "从起点查" : "最多查");
  depth.append(chooseOption("从起点查几跳",hops,path.hops,i=>sendChange("改为"+i+"跳")));
  const kind = node("label","关系范围");
  kind.append(chooseOption("关系范围",filters.map(f=>[f,f]),current,sendChange));
  box.append(depth,kind);
  if (path.end) box.append(node("small","指定终点　"+path.end));
  if (path.focus) box.append(node("small","优先展示与“"+path.focus+"”相关的终点"));
  if (c.prefix?.length) box.append(node("small","沿已选路径继续，保留前 "+c.prefix.length+" 跳"));
  for (const [label,enabled] of [["上一组路径",c.previous_offsets?.length],["下一组路径",c.next_offset]]) {
    if (enabled) $("quick").append(button(label,()=>sendChange(label)));
  }
  if (c.options?.length>1) {
    const branches = c.options.map(a=>{
      const chain = a.labels.slice(1).map(n=>n.split("》").at(-1)).join(" → ");
      const repeated = c.options.some(b=>b!==a && b.labels.join("")===a.labels.join(""));
      const offsets = repeated ? "　引用位置 "+a.positions.map(p=>p+1).join(" / ") : "";
      return [a.option,"路径 "+a.option+"　"+chain+offsets];
    });
    $("quick").append(chooseOption("切换路径",branches,(path.offset || 0)+path.option,i=>sendChange("第"+i+"条路径")));
  }
  if (c.path_keys?.length && c.path_keys.length<3)
    $("quick").append(button("继续追一跳",()=>sendChange("继续追一跳")));
  if (matchMedia("(max-width:760px)").matches)
    $("quick").append(button("调整范围",()=>{panel(true);depth.querySelector("select").focus();}));
  return box;
}
function renderPanel(c) {
  $("scope").replaceChildren(node("small",c.root?"起始问题":"等待法规问题"),
    node("p",c.root || "提问后，这里会显示已知条件、待补信息和可追问的条款。"));
  for (const r of c.refinements || []) {
    $("scope").append(node("small","第 "+r.turn+" 轮补充"),node("p",r.value));
    if (r.detail) $("scope").append(node("small",r.detail));
  }
  if (c.clarification) {
    const q = c.clarification;
    $("scope").append(node("small","待确认"),node("p",q.question));
    for (const label of q.options)
      $("quick").append(button(label,()=>send(label,{action:"followup"})));
  }
  if (c.retry_turn) $("scope").append(node("small","待重试"),node("p",c.retry_turn.message));
  if (c.retry_query || c.retry_turn)
    $("quick").prepend(button("重试本题",()=>send("重试本题",{action:"auto"})));
  $("question").placeholder = c.clarification ?
    (c.clarification.slot==="document" ? "回复文件全名或文号，也可开启新话题…" :
     c.clarification.slot==="version" ? "选择版本，或输入年份、文号…" :
     c.clarification.measure ? "输入实际数值和单位，也可以说不确定…" : "点选上方选项，或直接补充查询范围…") :
    "输入民航问题、文件名或需要核对的条号…";
  $("conditions").replaceChildren();
  $("references").replaceChildren();
  editing = false;
  if (c.topic==="cross") $("scope").append(pathPanel(c));
  if (c.topic==="report" || c.topic==="cross" && c.business) {
    $("conditions").append(editFacts(c));
    if (c.pending.length===1) {
      const key = c.pending[0];
      for (const val of [true,false]) {
        const text = factText(key,val);
        $("quick").append(button(text,()=>send("补充事件条件",{action:"followup",facts:{[key]:val}})));
      }
    } else if (c.pending.length) {
      $("quick").append(button("补充事件条件",showConditions));
    } else if (c.topic==="report" && c.facts.emergency && c.facts.confirmed && c.facts.reportable && !c.facts.is_atc) {
      const compare = c.facts.domestic?"如果发生在境外呢？":"如果发生在境内呢？";
      $("quick").append(button(compare,()=>send(compare)),button("谁上传确认表？",()=>send("E2 中谁上传签字确认表？")));
      if (c.path_keys?.length) $("quick").append(button("继续追一跳",()=>send("继续追一跳",{action:"followup"})));
    }
  }
  if (c.refs?.length) {
    const list = node("section");
    list.append(node("h3",c.retry_query?"候选原文，待核对":"可追问条款"));
    for (const r of c.refs) {
      const b = button("",()=>send(r.ref,{action:"auto"}));
      b.append(node("b",r.ref),node("span",r.title+" · "+r.label));
      b.setAttribute("aria-pressed",String(c.focus===r.ref));
      list.append(b);
    }
    $("references").append(list);
  }
  const expanded = health.retrieval?.scope==="development";
  const retrieval = expanded ?
    "开发库覆盖 "+health.clauses.toLocaleString("zh-CN")+" 条条文。关键词检索全文，向量检索 "+
      health.pieces.toLocaleString("zh-CN")+" 个片段。\n" :
    "单条检索可查 "+health.clauses+" 条开发样本。\n";
  $("range").textContent = retrieval+"跨条追溯可从 "+health.cross.starts.toLocaleString("zh-CN")+" 条条文出发，沿 "+
    health.cross.edges.toLocaleString("zh-CN")+" 条候选关系查询，最多 3 跳。\n" +
    (health.live_models ? "明确的路径查询可直接查图。需要模型时，问题、有效条件和相关条文会发给 "+modelName(health.chat_model)+
      "。检索向量由百炼生成，在线请求可能产生费用。" :
     "在线模型已关闭。公开示例可回放模型决策，其他问题按本地规则检索。");
}
function render() {
  const items = session.history;
  $("start").hidden = items.length > 0;
  $("browse").hidden = !items.length;
  $("browse").textContent = "换个示例";
  $("browse").setAttribute("aria-expanded","false");
  $("quick").hidden = false;
  $("history").hidden = !items.length;
  $("history").replaceChildren(...items.map(renderTurn));
  $("quick").replaceChildren();
  const last = items.at(-1);
  if (last?.status==="conversation" && !session.context.root && !session.context.retry_turn && prompts.length &&
      ["greeting","presence","help"].includes(last.decision?.reason))
    $("history").lastElementChild.append(promptExamples());
  // A polite aside doesn't resolve a pending request to choose an E number.
  const activeReply = last?.status==="conversation" && session.context.refs?.length ?
    items.findLast(item=>item.status!=="conversation") : last;
  if (activeReply?.choices && !activeReply.candidate_only) {
    for (const c of activeReply.choices) $("quick").append(button(c.ref+" "+c.label,()=>send(c.ref)));
  }
  renderPanel(session.context);
  const thread = $("thread");
  const active = $("history").lastElementChild;
  thread.scrollTop = active ? Math.min(thread.scrollHeight - thread.clientHeight,
    active.offsetTop - thread.offsetTop - 12) : 0;
}
async function reconcile(body) {
  // A lost response may already have advanced the session. Only GET is safe
  // here. The server checks revision again before any later manual submission.
  lock(true);
  const notice = $("notice");
  notice.textContent = "连接中断，正在核对上一轮记录…";
  try {
    const current = await api("/sessions/current");
    if (current.revision!==body.revision) {
      session = current;
      render();
      const entry = current.history.find(t=>t.revision===body.revision+1);
      const same = entry?.message===body.message.trim() && (entry.submitted_action || "auto")===body.action &&
        entry.submitted_ref===body.ref && JSON.stringify(entry.submitted_facts || {})===JSON.stringify(body.facts || {});
      if (same && $("question").value===body.message) $("question").value = "";
      if (same) $("action").value = "auto";
      notice.textContent = same ? "已从会话记录恢复本轮结果，没有重复发送。" :
        "会话记录已更新，请核对最新一轮。输入已保留。";
      return;
    }
    notice.textContent = "暂未查到本轮记录。输入已保留，请稍后核对。";
  } catch {
    notice.textContent = "无法确认本轮是否已保存。输入已保留，网络恢复后请先核对记录。";
  } finally {
    lock(false);
  }
  notice.append(button("核对最新记录",()=>reconcile(body)));
}
async function send(message, extra={}) {
  if (busy || !session || !message.trim()) return;
  if (editing && message!=="更新事件条件") {
    $("notice").textContent = "有尚未应用的修改。请先应用条件，或将选项改回原值。";
    showConditions();
    return;
  }
  lock(true);
  $("notice").textContent = "";
  const body = {message,revision:session.revision,action:$("action").value,...extra};
  try {
    const data = await api("/sessions/turns","POST",body);
    session = data.session;
    if ($("question").value === message) $("question").value = "";
    $("action").value = "auto";
    panel(false);
    render();
  } catch (e) {
    if (!e.status || e.status>=500) {
      await reconcile(body);
    } else {
      $("notice").textContent = e.message+" 输入已保留。";
      if ([401,404,409].includes(e.status)) {
        try {
          await connect();
          render();
        } catch {
          $("notice").textContent = "暂时无法恢复会话，输入已保留。请检查连接。";
        }
      }
    }
  } finally {
    lock(false);
    if (matchMedia("(min-width:761px)").matches) $("question").focus();
  }
}
$("composer").onsubmit = e => { e.preventDefault(); send($("question").value); };
$("browse").onclick = () => {
  if (editing) {
    $("notice").textContent = "有尚未应用的修改，请先处理事件条件。";
    showConditions();
    return;
  }
  if (!$("start").hidden) { render(); return; }
  $("start").hidden = false;
  $("history").hidden = true;
  $("quick").hidden = true;
  $("browse").textContent = "返回对话";
  $("browse").setAttribute("aria-expanded","true");
  $("thread").scrollTop = 0;
  $("starters").firstElementChild.focus();
};
$("question").oninput = () => { $("send").disabled = busy || !$("question").value.trim(); };
$("question").onkeydown = e => {
  if (e.key==="Enter" && !e.shiftKey && !e.isComposing && e.keyCode!==229) {
    e.preventDefault();
    $("composer").requestSubmit();
  }
};
$("toggle").onclick = () => panel(!$("context").classList.contains("open"));
$("close").onclick = () => {panel(false); $("toggle").focus();};
matchMedia("(min-width:761px)").addEventListener("change",()=>panel(false));
document.addEventListener("keydown",e=>{ if(e.key==="Escape") panel(false); });
$("clear").onclick = () => $("confirm").showModal();
$("cancel").onclick = () => $("confirm").close();
$("delete").onclick = async () => {
  $("confirm").close();
  lock(true);
  try {
    await api("/sessions/current","DELETE");
    token = null;
    sessionStorage.removeItem(KEY);
    session = null;
    $("question").value = "";
    $("action").value = "auto";
    $("notice").textContent = "";
    panel(false);
    await connect();
    render();
  } catch {
    $("notice").textContent = "无法新建会话，请刷新后重试。";
  } finally { lock(false); }
};
async function init() {
  try {
    const [state, starters] = await Promise.all([api("/health"),api("/chat/examples")]);
    health = state;
    const expanded = state.retrieval?.scope==="development";
    $("mode").textContent = (expanded ? "开发库 · " : "开发样本 · ") +
      (state.live_models?modelName(state.chat_model)+" 实时":"在线模型已关闭");
    if (state.live_models) {
      document.querySelector("footer").textContent = modelName(state.chat_model)+
        (expanded ? " 实时 · 向量与关键词检索" : " 实时 · 百炼向量检索") +
        " · 在线调用消耗额度。开发资料仅供查证。";
    }
    await connect();
    prompts = starters.filter(s=>s.suggested);
    for (const s of starters)
      $("starters").append(starter(s,()=>send(s.message,{action:"new"})));
    render();
    lock(false);
  } catch {
    $("mode").textContent = "连接失败";
    $("notice").textContent = "暂时无法连接问答服务。请检查本地转发。";
    $("notice").append(button("重新连接",()=>location.reload()));
  }
}
init();

"use strict";
const $ = id => document.getElementById(id);
const KEY = "caac.conversation";
const names = {clarify:"待补充",source_only:"条文查证",insufficient_path:"路径不足",
  outside:"超出样本范围",empty:"未找到依据",scope_mismatch:"需重新核对条件",
  invalid_evidence:"依据核验失败",unavailable:"服务不可用"};
const modes = {local:"本地查证",replay:"模型回放",online:"在线检索"};
let session, token = sessionStorage.getItem(KEY), busy = false, health;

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
  const r = await fetch(path,{headers, method, body:data ? JSON.stringify(data) : undefined, cache:"no-store"});
  if (r.status === 204) return;
  const reply = await r.json();
  if (!r.ok) {
    const err = new Error(typeof reply.detail === "string" ? reply.detail : "无法提交，请检查输入内容。");
    err.status = r.status;
    throw err;
  }
  return reply;
}
function lock(value) {
  busy = value;
  $("send").firstChild.nodeValue = value ? "查证中…" : "发送";
  $("send").disabled = busy || !$("question").value.trim() || !session;
  $("question").disabled = busy || !session;
  $("clear").disabled = busy || !session?.history.length;
  $("action").disabled = busy;
  for (const b of document.querySelectorAll("#starters button,#quick button")) b.disabled = value;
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
function sourceDetails(t,c) {
  const box = node("details",undefined,"source");
  const title = node("summary");
  title.append(node("b",c.ref),node("span",c.title+" · "+c.label),node("span","查原文","hint"));
  const body = node("div",undefined,"sourceText");
  box.append(title,body);
  box.ontoggle = async () => {
    title.lastChild.textContent = box.open ? "收起" : "查原文";
    if (!box.open || box.dataset.loaded) return;
    box.dataset.loaded = "busy";
    body.replaceChildren(node("small","正在核对原文和文件版本…"));
    try {
      const {source,start,end,focus} = await api("/sessions/turns/"+t.revision+"/sources/"+c.ref);
      const chars = Array.from(source.span[2]);
      if (source.unit_id!==c.unit_id || chars.slice(start,end).join("")!==focus || focus!==c.focus)
        throw new Error("evidence mismatch");
      const text = node("p");
      if (start===0 && end===chars.length) text.textContent = focus;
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
      box.dataset.loaded = "yes";
    } catch {
      body.replaceChildren(node("small","该轮引文未能核对。请刷新会话后重新查证。","warning"));
      delete box.dataset.loaded;
    }
  };
  return box;
}
function renderTurn(t) {
  const wrap = node("article",undefined,"turn");
  wrap.setAttribute("aria-label","第 " + t.revision + " 轮");
  const meta = node("div",names[t.status] || "查证结果","meta" + (t.status==="source_only"?"":" warning"));
  meta.append(node("small","第 " + t.revision + " 轮 · " + modes[t.model_mode]));
  let content = t.answer;
  if (t.citations.length && t.status==="source_only" && (t.action==="source" || t.model_mode!=="local"))
    content = t.citations.map(c=>c.focus).join("\n");
  if (t.action==="followup" && t.citations.length)
    content = t.citations.map(c=>c.focus).join("\n");
  wrap.append(node("p",t.message,"message"),meta,node("p",content,"answer"));
  if (t.degraded) wrap.append(node("small","图谱服务暂时不可用，本轮未完成图谱增强。","warning"));
  const first = t.citations[0];
  if (first && t.route==="report_case" && t.status==="clarify" && first.label==="第七十五条")
    wrap.append(node("p",first.focus,"provision"));
  if (first && t.route==="local_lookup" && t.status==="source_only")
    wrap.append(node("p",first.focus,"provision"));
  if (first && t.status==="scope_mismatch") wrap.append(node("p",first.focus,"provision"));
  if (t.route==="report_case" && t.citations.at(-1)?.label==="第十五条")
    wrap.append(node("p",t.citations.at(-1).focus,"provision"));
  if (first) {
    const list = node("div",undefined,"evidence");
    for (const c of t.citations) list.append(sourceDetails(t,c));
    wrap.append(list);
  }
  return wrap;
}
function renderPanel(c) {
  $("scope").replaceChildren(node("small",c.root?"起始问题":"尚未开始"),
    node("p",c.root || "提问后，这里会显示已知条件、待补信息和可追问的条款。"));
  $("range").textContent = health.clauses + " 条开发条款。外来物损伤示例另有 3 条同版原文可供回查。\n" +
    (health.live_models ? "在线模式会将检索问题和相关条文发送至百炼。" :
     "模型回放模式。没有缓存的新问题使用本地条号或关键词查找。");
}
function render() {
  const items = session.history;
  $("start").hidden = items.length > 0;
  $("history").hidden = !items.length;
  $("history").replaceChildren(...items.map(renderTurn));
  $("quick").replaceChildren();
  const last = items.at(-1);
  if (last?.choices) {
    for (const c of last.choices) $("quick").append(button(c.ref+" "+c.label,()=>send(c.ref)));
  }
  renderPanel(session.context);
  const thread = $("thread");
  const active = $("history").lastElementChild;
  thread.scrollTop = active ? Math.min(thread.scrollHeight - thread.clientHeight,
    active.offsetTop - thread.offsetTop - 12) : 0;
}
async function send(message, extra={}) {
  if (busy || !session || !message.trim()) return;
  lock(true);
  $("notice").textContent = "";
  try {
    const body = {message,revision:session.revision,action:$("action").value,...extra};
    const data = await api("/sessions/turns","POST",body);
    session = data.session;
    $("question").value = "";
    $("action").value = "auto";
    panel(false);
    render();
  } catch (e) {
    if ([401,404,409].includes(e.status)) {
      await connect();
      render();
    }
    $("notice").textContent = (e.status ? e.message : "连接中断，请刷新并检查上一轮记录。") + " 输入已保留。";
  } finally {
    lock(false);
    if (matchMedia("(min-width:761px)").matches) $("question").focus();
  }
}
$("composer").onsubmit = e => { e.preventDefault(); send($("question").value); };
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
    $("mode").textContent = "开发样本 · " + (state.live_models?"在线模式":"模型回放");
    await connect();
    for (const s of starters) {
      const b = button("",()=>send(s.message,{action:"new"}),"starter");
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
      $("starters").append(b);
    }
    render();
    lock(false);
  } catch {
    $("mode").textContent = "连接失败";
    $("notice").textContent = "无法连接问答服务，请检查本地转发后刷新。";
  }
}
init();

// One explicit live turn plus a local reference follow-up. Supplied examples only.
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const path = require("node:path");
const base = "http://127.0.0.1:"+(process.argv.includes("--preview")?"18783":"18781");
const question = "运输机场开展残损航空器搬移综合性演练，最少多长时间举行一次？由哪一方牵头？";

async function run() {
  assert.ok(process.argv.includes("--live"),"Include --live to allow one public question to use model quota.");
  const status = await (await fetch(base+"/health")).json();
  assert.equal(status.chat_model,"deepseek-flash");
  assert.equal(status.live_models,true);
  const browser = await chromium.launch({channel:"chrome",headless:true});
  const p = await browser.newPage({viewport:{width:1360,height:1150}});
  const errors = [];
  p.on("pageerror",e=>errors.push(e.message));
  p.on("request",r=>{if(new URL(r.url()).origin!==base) errors.push("external browser request");});
  p.setDefaultTimeout(16000);
  const latest = p.locator(".turn").last();
  async function send(message,n) {
    const response = p.waitForResponse(r=>r.url()===base+"/sessions/turns",{timeout:110000});
    await p.fill("#question",message);
    await p.press("#question","Enter");
    const r = await response;
    assert.equal(r.status(),200);
    const data = (await r.json()).reply;
    await p.locator(".turn:nth-child("+n+")").waitFor();
    console.log(data.status,JSON.stringify(data.agent.inference),
                JSON.stringify(data.agent.tools.map(t=>[t.tool,t.by,t.status,t.backend])),
                data.agent.planner_errors);
    assert.equal(data.status,"source_only");
    assert.ok(data.citations.length);
    return data;
  }
  async function layout(){
    await p.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
    assert.equal(await p.evaluate(()=>[document.documentElement,document.querySelector("#thread"),
      ...document.querySelectorAll(".tool-log[open] li")].some(e=>e.scrollWidth>e.clientWidth+1)),false);
  }
  try {
    await p.goto(base+"/chat");
    await p.locator(".starter").first().waitFor();
    assert.match(await p.locator("#mode").innerText(),/DeepSeek Flash 实时/);
    const first = await send(question,1);
    const a = first.agent;
    assert.equal(a.inference.chat_model,"deepseek-flash");
    assert.equal(a.inference.failed,0);
    for (const name of ["parse","agent","select"]) assert.ok(a.inference.chat_stages.includes(name));
    assert.equal(a.inference.embeddings,1);
    assert.equal(a.mode,"model");
    assert.ok(a.tools.every(e=>e.by!=="replay"));
    assert.ok(first.citations.some(c=>c.label==="第二十四条"));
    assert.match(await latest.locator(".answer").innerText(),/搬移/);
    const details = latest.locator(".tool-log");
    await details.locator("summary").click();
    assert.match(await details.innerText(),/DeepSeek Flash · 理解问题/);
    assert.match(await details.innerText(),/选取原文/);
    await layout();
    if(process.argv.includes("--screens")){
      await p.mouse.move(0,0);
      await p.screenshot({path:path.join(__dirname,"../图片/05-01-DeepSeek实时调用.png"),animations:"disabled"});
    }
    await p.reload();
    await p.waitForSelector(".turn");
    assert.match(await latest.locator(".meta").innerText(),/DeepSeek Flash 实时/);
    await details.locator("summary").click();
    for(const [width,height] of [[820,840],[390,844],[320,700]]){
      await p.setViewportSize({width,height});
      await layout();
    }
    const follow = await send("E1 原文",2);
    assert.equal(follow.agent.inference.chat_stages.length,0);
    assert.equal(follow.agent.inference.embeddings,0);
    assert.deepEqual(follow.agent.tools.map(e=>e.tool),["get_clauses"]);
    await layout();
    assert.deepEqual(errors,[]);
    console.log("Live question, history, four viewports and zero-model E1 lookup verified.");
  } finally {
    // Only remove this new test session, never a user's existing conversation.
    if(await p.locator(".turn").count()){
      await p.locator("#clear").click();
      await p.locator("#delete").click();
      await p.locator(".starter").first().waitFor();
    }
    await browser.close();
  }
}
run().catch(e=>{console.error(e);process.exitCode=1;});

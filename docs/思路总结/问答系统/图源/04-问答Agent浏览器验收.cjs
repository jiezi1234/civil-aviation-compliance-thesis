// Run against our loopback development service. --screens saves only public example turns.
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const {chromium} = require("playwright");
const base = "http://127.0.0.1:"+(process.argv.includes("--preview") ? 18783 : 18781);
const screenshots = process.argv.includes("--screens");
const source = path.resolve(__dirname,"../../../开题报告/02-问答样例与需求/民航合规问答样例.md");
const questions = fs.readFileSync(source,"utf8").split(/\r?\n/).filter(s=>s.startsWith("**问题**"));
assert.equal(questions.length,5);
const q04 = questions[3].slice("**问题**".length).trim();

async function verify(browser,width,height,colorScheme) {
  const page = await browser.newPage({viewport:{width,height},colorScheme});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("request",r=>{if(new URL(r.url()).origin!==base) errors.push("external request");});
  const last = page.locator(".turn").last();
  const log = last.locator(".tool-log");
  const ready = async n=>{
    await page.waitForSelector(".turn:nth-child("+n+")");
    assert.equal(await page.locator("#notice").innerText(),"");
    assert.equal(await page.locator(".turn").count(),n);
    assert.equal(await page.locator("#send").isVisible(),true);
  };
  const layout = async ()=>{
    await page.evaluate(async ()=>{await document.fonts.ready;
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));});
    const issues = await page.evaluate(()=>[document.documentElement,document.querySelector("#thread"),
      ...document.querySelectorAll(".tool-log[open] li")].some(e=>e.scrollWidth>e.clientWidth+1));
    assert.equal(issues,false);
    assert.deepEqual(errors,[]);
  };
  const example = title=>page.locator(".starter").filter({hasText:title}).click();
  const inspect = async ()=>{
    await log.locator("summary").click();
    await layout();
    return log.locator("code").allTextContents();
  };
  const reset = async ()=>{
    await page.locator("#clear").click();
    await page.locator("#delete").click();
    await page.locator(".starter").first().waitFor();
    assert.equal(await page.locator(".turn").count(),0);
  };
  const shot = async (filename,h)=>{
    if(!screenshots || width!==1360) return;
    await page.setViewportSize({width,height:h});
    await last.evaluate(e=>e.scrollIntoView({block:"start"}));
    await page.mouse.move(0,0);
    await layout();
    await page.screenshot({path:path.join(__dirname,"../图片/"+filename+".png"),animations:"disabled"});
    await page.setViewportSize({width,height});
  };
  try {
    await page.goto(base+"/chat");
    await example("Agent 查证");
    await ready(1);
    const names = await inspect();
    assert.equal(names[0],"search_clauses");
    assert.equal(names.at(-1),"get_clauses");
    assert.ok(names.includes("find_clause_paths"));
    assert.equal(await last.locator(".source").count(),5);
    assert.match(await log.innerText(),/Neo4j/);
    assert.match(await log.innerText(),/SQLite/);
    assert.match(await log.innerText(),/5 条原文 · 8 处证据/);
    assert.match(await log.innerText(),/模型回放/);
    assert.match(await log.innerText(),/到达 2 跳/);
    assert.match(await last.locator(".answer").innerText(),/签字确认表是另一份材料/);
    await last.locator(".routes > summary").click();
    assert.equal(await last.locator(".hop").count(),2);
    await layout();
    await shot("04-01-工具选择与两跳取证",1510);
    await page.reload();
    await ready(1);
    assert.deepEqual(await inspect(),names);
    await page.fill("#question","E3 原文");
    await page.press("#question","Enter");
    await ready(2);
    assert.deepEqual(await inspect(),["get_clauses"]);
    assert.match(await last.locator(".source").first().innerText(),/第十四条/);
    await page.locator("#browse").click();
    await example("事件报告");
    await ready(3);
    assert.equal((await inspect()).includes("find_clause_paths"),false);
    assert.equal(await last.locator(".routes").count(),0);
    assert.match(await last.locator(".answer").innerText(),/还不能确定/);
    assert.doesNotMatch(await last.locator(".answer").innerText(),/12小时/);
    await reset();
    await page.fill("#question",q04);
    await page.press("#question","Enter");
    await ready(1);
    assert.deepEqual(await inspect(),["search_clauses","lookup_entities","find_clause_paths","get_clauses"]);
    assert.equal(await last.locator(".hop").count(),1);
    assert.match(await last.locator(".answer").innerText(),/机场管理机构上传/);
    assert.match(await last.locator(".answer").innerText(),/空管单位是否/);
    assert.doesNotMatch(await last.innerText(),/12小时|第十四条/);
    await last.locator(".routes > summary").click();
    await shot("04-02-先核对上传主体再补问条件",1360);
    await page.fill("#question","否");
    await page.press("#question","Enter");
    await ready(2);
    assert.deepEqual(await inspect(),["search_clauses","lookup_entities","find_clause_paths",
      "find_clause_paths","get_clauses"]);
    assert.equal(await last.locator(".hop").count(),2);
    assert.match(await last.locator(".answer").innerText(),/12小时/);
    await reset();
    await layout();
    console.log(width,height,colorScheme,"5 turns, tool choices, restore, citation, ask, replan and reset OK");
  } finally { await page.close(); }
}

(async()=>{
  assert.equal((await (await fetch(base+"/health")).json()).live_models,false);
  const browser=await chromium.launch({channel:"chrome",headless:true});
  try {
    for(const view of [[1360,980,"light"],[820,840,"light"],[390,844,"dark"],[320,700,"light"]])
      await verify(browser,...view);
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});

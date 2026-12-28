// Run with the project's existing Playwright tooling and Chrome. Development samples only.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright");
const origin = process.argv.includes("--preview") ? "http://127.0.0.1:18783" : "http://127.0.0.1:18781";
const images = path.resolve(__dirname, "../图片");
const capture = process.argv.includes("--screens");

async function scenario(browser, width, height, colorScheme) {
  const page = await browser.newPage({viewport:{width,height},colorScheme});
  const failures = [];
  page.setDefaultTimeout(9000);
  page.on("pageerror", e=>failures.push(e.message));
  page.on("request", r=>{ if (new URL(r.url()).origin!==origin) failures.push("external query"); });
  const turns = page.locator(".turn");
  const latest = turns.last();
  const onPhone = width<=760;
  const click = s=>page.locator(s).click();
  const check = async n=>{
    await page.waitForSelector(".turn:nth-child("+n+")");
    assert.equal(await turns.count(),n);
    assert.equal(await page.locator("#notice").innerText(),"");
    assert.deepEqual(await page.evaluate(()=>[scrollY,document.documentElement.scrollWidth,
      document.documentElement.scrollHeight]),[0,width,height]);
    assert.equal(await page.locator("#send").isVisible(),true);
  };
  const say = async (text,n)=>{
    await page.fill("#question",text);
    await page.press("#question","Enter");
    await check(n);
  };
  const snap = async name=>{
    if (!capture || width!==1360) return;
    await page.mouse.move(2,2);
    await page.evaluate(()=>document.fonts.ready);
    await page.screenshot({path:path.join(images,"02-"+name+".png"),animations:"disabled"});
  };
  try {
    await page.goto(origin+"/chat");
    await page.locator(".starter").first().click();
    await check(1);
    assert.match(await latest.innerText(), /还不能确定填报时限/);
    assert.equal(await page.locator(".needed select").count(),3);
    assert.equal(await page.inputValue("#field-domestic"),"true");
    await snap("01-疑似损伤与待补条件");
    if (onPhone) await click("#toggle");
    await page.selectOption("#field-confirmed","true");
    await page.selectOption("#field-reportable","true");
    await click("#apply");
    await check(2);
    await page.reload();
    await check(2);
    assert.equal(await page.inputValue("#field-reportable"),"true");
    await say("是",3);
    assert.match(await latest.innerText(),/空管/);
    await say("否",4);
    assert.match(await latest.innerText(),/事件发生后12小时内/);
    await latest.locator(".routes > summary").click();
    await page.waitForFunction(()=>document.querySelector(".routes[open] ol").getBoundingClientRect().bottom
       <=document.querySelector(".dock").getBoundingClientRect().top+1);
    assert.match(await latest.locator(".routes").innerText(),/Neo4j 跨条路径.*2 跳/);
    assert.equal(await latest.locator(".hop").count(),2);
    assert.equal(await latest.locator(".support").count(),2);
    await snap("02-补齐条件后的两跳路径");
    await say("如果改成境外呢？",5);
    assert.match(await latest.innerText(), /事件发生后24小时内/);
    assert.equal(await page.inputValue("#field-domestic"),"true");
    await say("看第二个依据",6);
    assert.match(await latest.innerText(),/第二十八条/);
    if (onPhone) await click("#toggle");
    await page.selectOption("#field-emergency","null");
    await click("#apply");
    await check(7);
    assert.equal(await latest.locator(".routes").count(),0);
    assert.equal(await page.inputValue("#field-emergency"),"null");
    await page.fill("#question","未发送的草稿");
    await click("#browse");
    await page.locator(".starter").nth(1).click();
    await check(8);
    assert.equal(await page.inputValue("#question"),"未发送的草稿");
    assert.equal(await page.locator("#field-domestic").count(),0);
    await page.fill("#question","");
    await latest.locator(".routes summary").click();
    assert.match(await latest.locator(".routes").innerText(),/Neo4j 候选路径/);
    assert.equal(await latest.locator(".pathFocus mark").count(),5);
    assert.notEqual(await latest.locator(".pathFocus").nth(0).innerText(),
                    await latest.locator(".pathFocus").nth(1).innerText());
    await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    await snap("03-演练主体与候选关系");
    await say("能否合并实施？",9);
    assert.match(await latest.innerText(),/合并实施/);
    await latest.locator(".source summary").first().click();
    await latest.locator("mark").first().waitFor();
    assert.match(await latest.locator("mark").first().innerText(),/合并实施/);
    await turns.first().locator(".source summary").first().click();
    await turns.first().locator(".origin").first().waitFor();
    assert.match(await turns.first().locator(".sourceText").first().innerText(),/第七十五条/);
    await click("#clear");
    await click("#cancel");
    assert.equal(await turns.count(),9);
    await click("#clear");
    await click("#delete");
    await page.locator(".starter").first().waitFor();
    assert.equal(await turns.count(),0);
    assert.deepEqual(failures,[]);
    console.log(width,height,colorScheme,"9 turns, reload, original, case changes and clear OK");
  } finally {
    await page.context().close();
  }
}

(async()=>{
  const health = await (await fetch(origin+"/health")).json();
  assert.equal(health.live_models,false);
  assert.equal(health.published,false);
  if (capture) fs.mkdirSync(images,{recursive:true});
  const browser = await chromium.launch({channel:"chrome", headless:true});
  try {
    for (const view of [[1360,960,"light"],[820,840,"light"],[390,844,"dark"],[320,700,"light"]])
      await scenario(browser,...view);
  } finally { await browser.close(); }
})().catch(e=>{console.error(e); process.exitCode=1;});

// Run against the loopback-only server after loading the candidate projection.
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright");
const base = process.argv.includes("--preview") ? "http://127.0.0.1:18783" : "http://127.0.0.1:18781";
const images = path.resolve(__dirname,"../图片");

async function test(browser,width,height,colorScheme) {
  const p = await browser.newPage({viewport:{width,height},colorScheme});
  const errors = [];
  p.setDefaultTimeout(10000);
  p.on("pageerror",e=>errors.push(e.message));
  p.on("request",r=>{ if (new URL(r.url()).origin!==base) errors.push("unexpected external request"); });
  const turns = p.locator(".turn");
  const current = turns.last();
  const click = locator=>p.locator(locator).click();
  const choice = label=>p.locator('select[aria-label="'+label+'"]');
  const ready = async n=>{
    await p.waitForSelector(".turn:nth-child("+n+")");
    assert.equal(await turns.count(),n);
    assert.equal(await p.locator("#notice").innerText(),"");
    assert.equal(await p.locator("#send").isVisible(),true);
    assert.deepEqual(await p.evaluate(()=>[scrollY,document.documentElement.scrollWidth,
      document.documentElement.scrollHeight,document.querySelector("#thread").scrollWidth>
      document.querySelector("#thread").clientWidth+1]),[0,width,height,false]);
    assert.deepEqual(errors,[]);
  };
  const say = async (q,n)=>{
    await p.fill("#question",q);
    await p.press("#question","Enter");
    await ready(n);
  };
  const controls = async (field,value,n)=>{
    if (width<=760) await click("#toggle");
    await choice(field).selectOption(value);
    await ready(n);
  };
  const shot = async name=>{
    if (width!==1360 || !process.argv.includes("--screens")) return;
    await p.mouse.move(1,1);
    const captureHeight = name.startsWith("03-") ? 1456 : name.startsWith("02-") ? 1210 : height;
    if (captureHeight!==height) await p.setViewportSize({width,height:captureHeight});
    await p.evaluate(async ()=>{
      await document.fonts.ready;
      await new Promise(f=>requestAnimationFrame(()=>requestAnimationFrame(f)));
    });
    await current.evaluate(el=>el.scrollIntoView({block:"start"}));
    await p.screenshot({path:path.join(images,"03-"+name+".png"),animations:"disabled"});
    if (captureHeight!==height) await p.setViewportSize({width,height});
  };
  try {
    await p.goto(base+"/chat");
    await p.locator(".starter").filter({hasText:"跨文件追溯"}).click();
    await ready(1);
    assert.equal(await current.locator(".hop").count(),2);
    assert.equal(await choice("切换路径").locator("option").count(),4);
    assert.match(await current.locator(".answer").innerText(),/第四十七条/);
    await current.locator(".hop > summary").first().click();
    assert.match(await current.locator(".hop[open]").innerText(),/《民用航空危险品运输管理规定》第八十三条/);
    await shot("01-跨文件引用");
    await current.locator(".hop[open] .jump").last().click();
    const spans = current.locator(".source[open] .sourceText mark");
    await spans.first().waitFor();
    assert.equal(await spans.count(),2);
    assert.match(await spans.nth(1).innerText(),/本规定第四十七条/);
    await choice("切换路径").selectOption("2");
    await ready(2);
    assert.match(await current.locator(".answer").innerText(),/第四十八条/);
    await p.reload();
    await ready(2);
    assert.equal(await choice("切换路径").inputValue(),"2");
    const earlier = turns.first().locator(".source").last();
    await earlier.locator("summary").click();
    await earlier.locator(".origin").waitFor();
    assert.match(await earlier.locator(".sourceText").innerText(),/第四十七条/);
    await p.getByRole("button",{name:"继续追一跳"}).click();
    await ready(3);
    assert.match(await current.innerText(),/仍保留上次选中的路径/);
    assert.equal(await current.locator(".source").count(),0);
    await controls("关系范围","仅看业务关联",4);
    assert.equal(await p.locator("#references button").count(),0);
    await controls("关系范围","所有关系",5);
    assert.equal(await current.locator(".hop").count(),2);
    await click("#browse");
    await p.locator(".starter").filter({hasText:"款项限定"}).click();
    await ready(6);
    assert.equal(await current.locator(".hop").count(),3);
    await controls("从起点查几跳","1",7);
    assert.match(await current.locator(".answer").innerText(),/第八条/);
    await choice("切换路径").selectOption("2");
    await ready(8);
    assert.match(await current.locator(".answer").innerText(),/第九条/);
    for (const n of [9,10]) {
      await p.getByRole("button",{name:"继续追一跳"}).click();
      await ready(n);
    }
    assert.equal(await current.locator(".hop").count(),3);
    assert.equal(await current.locator(".source").count(),4);
    assert.match(await current.locator(".answer").innerText(),/第三条/);
    await current.locator(".hop > summary").last().click();
    assert.match(await current.locator(".hop[open]").innerText(),/本规定第三条第（三）项/);
    await shot("02-第三跳的款项限定");
    await say("从 E2 追溯一跳",11);
    assert.match(await current.locator(".answer").innerText(),/第五条/);
    await say("境内运输机场已确认航空器受到外来物损伤，事件符合报告标准，已判定为紧急事件。谁上传签字确认表？",12);
    assert.match(await current.innerText(),/空管单位/);
    await say("否",13);
    assert.match(await current.locator(".answer").innerText(),/事件发生后12小时内/);
    assert.equal(await current.locator(".support").count(),2);
    await current.locator(".routes > summary").click();
    await current.locator(".hop > summary").first().click();
    assert.match(await current.locator(".hop[open]").innerText(),/表单简称定义/);
    assert.match(await current.locator(".hop[open]").innerText(),/外来物损伤航空器信息确认表/);
    await shot("03-报告路径与佐证");
    await p.getByRole("button",{name:"继续追一跳"}).click();
    await ready(14);
    assert.equal(await current.locator(".hop").count(),3);
    assert.match(await current.locator(".source").nth(3).innerText(),/第十七条/);
    await say("更正为非紧急事件",15);
    assert.match(await current.locator(".source").nth(2).innerText(),/第十五条/);
    assert.doesNotMatch(await current.innerText(),/12小时/);
    await click("#clear");
    await click("#delete");
    await p.locator(".starter").first().waitFor();
    assert.equal(await turns.count(),0);
    assert.deepEqual(errors,[]);
    console.log(width,height,colorScheme,"15 turns, branch, prefix, source, conditions and reset OK");
  } finally { await p.close(); }
}

(async()=>{
  assert.equal((await (await fetch(base+"/health")).json()).live_models,false,
    "Run this regression on a replay service to avoid live model charges.");
  const browser = await chromium.launch({channel:"chrome",headless:true});
  try {
    for (const view of [[1360,1110,"light"],[820,840,"light"],[390,844,"dark"],[320,700,"light"]])
      await test(browser,...view);
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});

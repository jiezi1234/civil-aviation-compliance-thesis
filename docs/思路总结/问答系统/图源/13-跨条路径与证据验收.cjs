// Offline by default, with the public, sanitized capture from link_regression --capture.
// --live uses one new disposable session. --screens writes the three thesis illustrations.
const path = require("node:path");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const live = process.argv.includes("--live");
const origin = "http://127.0.0.1:18781";
const web = path.join(root,"scripts","qa_dev","web");
const input = process.env.CAAC_LINK_FIXTURE || path.resolve(__dirname,"../附件/13-跨条验证/ui.jsonl");
const [header,...steps] = fs.readFileSync(input,"utf8").trim().split("\n").map(s=>JSON.parse(s));
const state = {context:{},revision:0,history:[]};
const reply = (req,value,status=200)=>req.respond({status,contentType:"application/json",body:JSON.stringify(value)});

function emulate(req,route) {
  if (route==="/health") return reply(req,header.health);
  if (route==="/chat/examples") return reply(req,[]);
  if (route==="/sessions") return reply(req,{token:"offline-fixture",session:state},201);
  if (route==="/sessions/current") return reply(req,state);
  if (route==="/sessions/turns") {
    const data = JSON.parse(req.postData()), sample = steps[state.revision];
    if (!sample || data.revision!==state.revision) return reply(req,{detail:"revision"},409);
    const number = s=>s.replace("第二条路径","第2条路径").replace("第五条路径","第5条路径").replace("再追一跳","继续追一跳");
    if (number(data.message)!==number(sample.entry.message)) return reply(req,{detail:"message"},409);
    state.revision++;
    state.history.push(sample.entry);
    state.context = sample.context;
    return reply(req,{session:state,reply:sample.entry});
  }
  const ref = route.match(/^\/sessions\/turns\/(\d+)\/sources\/(E[1-5])$/);
  if (ref) return reply(req,steps[Number(ref[1])-1].sources[ref[2]]);
  const file = {"/chat":["index.html","text/html"],"/chat/main.js":["main.js","text/javascript"],
    "/chat/style.css":["style.css","text/css"]}[route];
  if (file) return req.respond({status:200,contentType:file[1]+"; charset=utf-8",body:fs.readFileSync(path.join(web,file[0]))});
  return req.respond({status:404,body:""});
}
async function checkReport(browser) {
  const page = await browser.newPage();
  const errors = [];
  try {
    page.on("pageerror",e=>errors.push(e.message));
    await page.setRequestInterception(true);
    page.on("request",q=>q.url().startsWith("file:")?q.continue():q.abort());
    const report = path.resolve(__dirname,"../附件/13-跨条验证/逐题核对.html");
    await page.setViewport({width:1536,height:962});
    await page.goto(require("node:url").pathToFileURL(report).href);
    await page.waitForSelector("#detail .source",{timeout:5000});
    const text = selector=>page.$eval(selector,e=>e.innerText);
    assert.equal(await page.$$eval("#choices button",els=>els.length),23);
    assert.equal(await page.$eval("#set",el=>el.value),"failed");
    await page.click("#choices [data-id='G05']");
    assert.match(await text(".reason"),/省略文件名/);
    assert.match(await text(".turn"),/第183\.53条.*第183\.61条\(a\)\(3\)/);
    assert.equal(await page.$$eval(".source",els=>els.length),3);
    assert.equal(await page.$$eval(".compare .pane",els=>els.length),3);
    if (process.argv.includes("--screens")) {
      await page.evaluate(()=>document.fonts.ready);
      await page.screenshot({path:path.resolve(__dirname,"../图片/13-03-逐题核对.png")});
    }
    await page.click("#initial");
    assert.match(await text(".turn"),/未通过/);
    await page.click("#latest");
    assert.match(await text(".turn"),/第183\.61条/);
    await page.click("#statsbtn");
    assert.equal(await page.$$eval("#overview tbody tr",els=>els.length),8);
    await page.click("#statsbtn");
    await page.click("#reset");
    assert.equal(await page.$$eval("#choices button",els=>els.length),75);
    await page.type("#search","B02");
    assert.equal(await page.$$eval(".turn",els=>els.length),4);
    await page.click("#reset");
    await page.select("#group","追溯边界");
    assert.equal(await page.$$eval("#choices button",els=>els.length),10);
    await page.click("#choices [data-id='X06']");
    assert.match(await text("#detail"),/条之一/);
    for (const width of [1360,820,390,320]) {
      await page.setViewport({width,height:900});
      await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:width===390?"dark":"light"}]);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
    }
    await page.click("#reopen");
    await page.click("#choices [data-id='X09']");
    assert.match(await text(".reason"),/遗漏终点/);
    assert.deepEqual(errors,[]);
    console.log("Review verified: 75 cases, 23 previous errors, 8 groups, both captures, filters and small screens");
  } finally {await page.close()}
}

async function main() {
  const browser = await puppeteer.launch({headless:true,executablePath:process.env.CHROME_PATH ||
    "C:/Program Files/Google/Chrome/Application/chrome.exe",args:["--disable-background-networking","--disable-component-update"]});
  const page = await browser.newPage();
  const issues = [], read = [];
  let testToken;
  try {
    if (!live) await checkReport(browser);
    page.on("pageerror",e=>issues.push(e.message));
    await page.setRequestInterception(true);
    page.on("request",req=>{
      const u = new URL(req.url());
      if (u.origin!==origin) {issues.push("External request");return req.abort()}
      if (u.pathname.includes("/sources/")) read.push(u.pathname);
      return live ? req.continue() : emulate(req,u.pathname);
    });
    const view = async (width,theme="light")=>{
      await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:theme}]);
      await page.setViewport({width,height:width>900 ? 1240 : 850});
      await page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
    };
    const photo = async name=>{
      if (!process.argv.includes("--screens")) return;
      await page.evaluate(()=>document.fonts.ready);
      await page.screenshot({path:path.resolve(__dirname,"../图片/"+name+".png")});
    };
    const ready = ()=>page.waitForSelector("#question:not(:disabled)",{timeout:20000});
    const text = selector=>page.$eval(selector,e=>e.innerText);
    const go = async target=>{
      const control = await page.evaluateHandle(label=>[...document.querySelectorAll("#quick button")].find(b=>b.textContent===label),target);
      assert.ok(control.asElement(),target);
      await control.asElement().click();
    };
    const step = ".turn:last-child";
    const overflow = async ()=>assert.deepEqual(await page.evaluate(()=>
      [document.documentElement,...document.querySelectorAll("#thread, #quick, .answer, .source, .routes, .hop")]
        .filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+2)
        .map(e=>[e.id || e.className,e.clientWidth,e.scrollWidth])),[]);
    const resetScroll = async ()=>page.evaluate(()=>{
      const t=document.getElementById("thread"), a=document.querySelector(".turn:last-child");
      t.scrollTop+=a.getBoundingClientRect().top-t.getBoundingClientRect().top;
    });
    await view(1360);
    const start = page.waitForResponse(r=>r.url()===origin+"/sessions" && r.request().method()==="POST");
    await page.goto(origin+"/chat");
    const created=await start;
    assert.equal(created.status(),201);
    testToken=(await created.json()).token;
    assert.ok(testToken);
    await ready();
    for (const [i,sample] of steps.entries()) {
      const t=sample.entry;
      const posted=page.waitForResponse(r=>r.url()===origin+"/sessions/turns",{timeout:60000});
      if ([4,5,9,10].includes(i)) await go(i<9?t.message:"继续追一跳");
      else if ([6,8].includes(i)) await page.select("#quick select[aria-label='切换路径']",i===6?"5":"2");
      else {
        await page.focus("#question");
        await page.keyboard.sendCharacter(t.message);
        await page.click("#send");
      }
      const res=await posted;
      assert.equal(res.status(),200);
      const data=await res.json();
      const latest=data.session.history.at(-1);
      assert.equal(latest.revision,i+1);
      for (const key of ["answer","coverage","status","link_release","paths"])
        assert.deepEqual(latest[key],t[key],key+" turn "+(i+1));
      await page.waitForSelector("#history .turn:nth-child("+(i+1)+")");
      await ready();
      assert.equal(await page.$eval(step+" .answer",e=>e.textContent),t.answer);
      assert.equal(await page.$$eval(step+" .routes .stats",e=>e.length),1);
      assert.equal(await page.$$eval(step+" .hop",e=>e.length),t.paths.reduce((a,b)=>a+b.steps.length,0));
      await resetScroll();
      if (!i) {
        await page.click(step+" .hop:last-of-type summary");
        await page.waitForSelector(step+" .hop[open] .proof");
        assert.match(await text(step+" .hop[open]"),/第183.61条\(a\)\(3\)/);
        await resetScroll();
        await photo("13-01-逐跳核对");
        const selector=step+" .answerRef[aria-label*='E3']";
        await page.focus(selector);
        await page.keyboard.press("Enter");
        await page.waitForSelector(step+" .source[data-ref='E3'] mark");
        assert.equal(read.at(-1),"/sessions/turns/1/sources/E3");
        assert.match(await text(step+" .source[open]"),/签名式样/);
      }
      if (i===1) {
        assert.equal(latest.paths.length,2);
        await page.click(step+" .routes>summary");
        await page.waitForSelector(step+" .routes[open] .hop");
        assert.match(await text(step+" .answer"),/第六条.*\n.*第七条/);
      }
      if (i===3) {
        assert.equal(latest.status,"partial");
        assert.match(await text(step+" .meta"),/已核对部分路径/);
        assert.equal(latest.coverage.next_offset,4);
        await page.setViewport({width:1360,height:1020});
        await resetScroll();
        await photo("13-02-分组追溯");
      }
      if (i===4) {
        await page.reload();
        await ready();
        assert.match(await text(step+" .answer"),/第 5 至 7 条/);
        assert.equal(await page.$$eval(step+" .routes ol",els=>els.length),3);
        await page.click(".turn:first-child .answerRef[aria-label*='E3']");
        await page.waitForSelector(".turn:first-child .source[open] mark");
        assert.equal(read.at(-1),"/sessions/turns/1/sources/E3");
      }
      for (const width of [1360,820,390,320]) {
        await view(width,width===390?"dark":"light");
        await overflow();
      }
      await view(1360);
    }
    assert.match(await text(step+" .answer"),/3 跳明文引用/);
    assert.deepEqual(issues,[]);
    console.log(live?"Live":"Offline",steps.length,"turns, four widths, two themes, history, pages and evidence verified");
  } finally {
    try {
      if (live && testToken) {
        const res=await fetch(origin+"/sessions/current",{method:"DELETE",headers:{Authorization:"Bearer "+testToken}});
        assert.equal(res.status,204);
        console.log("Test session removed");
      }
    } finally {await browser.close()}
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});

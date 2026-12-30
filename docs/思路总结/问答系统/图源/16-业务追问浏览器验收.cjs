// Replay first turns from the frozen run. --live also tries two ways of answering, then removes test sessions.
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const read=(file)=>fs.readFileSync(path.join(__dirname,"../附件",file),"utf8");
const questions=JSON.parse(read("15-第二轮独立评估/cases.json"));
const [start,...rows]=read("16-业务条件缺失识别与主动追问/patch-conversations.jsonl").trim().split("\n").map(JSON.parse);
const starters=JSON.parse(read("14-问候与使用帮助/after.json")).starters;
const live = process.argv.includes("--live");
const origin = "http://127.0.0.1:18781";

async function run(browser,key) {
  const message=questions.find(q=>q.id===key).question;
  const first=rows.find(q=>q.key===key).turns[0];
  const session={context:{},history:[],revision:0};

  function emulate(req,url) {
    const route = url.pathname;
    const send = (body,status=200)=>req.respond({status,contentType:"application/json",body:JSON.stringify(body)});
    if (route==="/health") return send(start.health);
    if (route==="/chat/examples") return send(starters);
    if (route==="/sessions") return send({token:"offline",session},201);
    if (route==="/sessions/current") return send(session);
    if (route==="/sessions/turns") {
      const item={...first,revision:1,message,agent:{...first.runtime,
        release_id:start.health.release_id,elapsed_ms:first.ms}};
      const input=JSON.parse(req.postData());
      if (session.revision!==0 || input.revision!==0 || input.message!==message) return send({},409);
      session.history.push(item);
      session.context={topic:"query",root:message,clarification:first.clarification,refs:[]};
      session.revision++;
      return send({session,reply:item});
    }
    const file = {"/chat":["index.html","text/html"],"/chat/main.js":["main.js","text/javascript"],
                  "/chat/style.css":["style.css","text/css"]}[route];
    if (!file) return req.respond({status:404,body:""});
    return req.respond({status:200,contentType:file[1]+"; charset=utf-8",
      body:fs.readFileSync(path.join(root,"scripts/qa_dev/web",file[0]))});
  }
  const page=await browser.newPage();
  const errors=[];
  let calls=0, testToken;
  try {
    page.setDefaultTimeout(live?59000:6000);
    page.on("pageerror",e=>errors.push(e.message));
    await page.setRequestInterception(true);
    page.on("request",req=>{
      const url=new URL(req.url());
      if (url.origin!==origin) return req.abort();
      if (url.pathname==="/sessions/turns") calls++;
      return live ? req.continue() : emulate(req,url);
    });
    const ready=()=>page.waitForSelector("#question:not(:disabled)");
    const latest=".turn:last-child";
    const text=selector=>page.$eval(selector,el=>el.textContent);
    const fill=message=>page.$eval("#question",(el,msg)=>{
      el.value=msg;
      el.dispatchEvent(new Event("input"));
    },message);
    const screenshot=async name=>{
      if (live || !process.argv.includes("--screens")) return;
      await page.evaluate(()=>document.fonts.ready);
      await page.screenshot({path:path.resolve(__dirname,"../图片/"+name+".png")});
    };
    const next=async (n,word)=>{
      if (word) {
        await fill(word);
        await page.click("#send");
      }
      await page.waitForSelector("#history article:nth-child("+n+")");
      await ready();
      assert.equal(n,calls);
      return text(latest+" .answer");
    };
    const options=()=>page.$$eval("#quick button",els=>els.map(el=>el.textContent));
    const numeric=key==="C03";
    await page.setViewport({width:1260,height:810});
    await page.goto(origin+"/chat");
    await ready();
    testToken=await page.evaluate(()=>sessionStorage.getItem("caac.conversation"));
    assert.ok(testToken);
    assert.equal(await next(1,message),first.answer);
    assert.equal(await page.$(latest+" .evidence"),null);
    await page.reload();
    await ready();
    assert.equal(await text(latest+" .answer"),first.answer);
    assert.deepEqual(await options(),first.clarification.options);
    assert.match(await page.$eval("#question",el=>el.placeholder),numeric?/单位.*不确定/:/选项/);
    assert.equal(calls,1);
    if (numeric) await screenshot("16-01-数值追问");
    for (const width of [1024,760,390,320]) {
      await page.setViewport({width,height:844});
      await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:width===390?"dark":"light"}]);
      await page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
      assert.deepEqual(await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(
        "#thread,.turn,#quick,#composer")].filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1)
        .map(el=>el.tagName+"."+el.className)),[]);
      if (width===390 && !numeric) await screenshot("16-02-环节追问");
    }
    if (live) {
      await page.setViewport({width:1024,height:790});
      if (numeric) {
        assert.match(await next(2,"2000"),/还缺单位/);
        assert.equal(await page.$(latest+" .evidence"),null);
        const answer=await next(3,"2000万元");
        assert.match(answer,/本轮核对范围.*2000万元/);
        assert.match(answer,/较大/);
      } else {
        await page.click("#quick button:last-child");
        const answer=await next(2);
        assert.match(answer,/本轮核对范围.*许可证交回/);
        assert.match(answer,/机场关闭运营后的5\s*日内/);
      }
      assert.ok(await page.$(latest+" .evidence"));
      const answer=await text(latest+" .answer");
      await page.reload();
      await ready();
      assert.equal(await text(latest+" .answer"),answer);
    }
    assert.deepEqual(errors,[]);
    console.log(live?"Live":"Offline",key,"turns",calls,"verified pending question, reload, controls and five widths");
  } finally {
    try {
      if (live && testToken) {
        const res=await fetch(origin+"/sessions/current",{method:"DELETE",headers:{Authorization:"Bearer "+testToken}});
        assert.equal(res.status,204);
        console.log("Test session removed");
      }
    } finally {await page.close()}
  }
}

async function main() {
  const browser=await puppeteer.launch({headless:true,executablePath:process.env.CHROME_PATH ||
     "C:/Program Files/Google/Chrome/Application/chrome.exe",args:["--disable-background-networking"]});
  try {
    for (const key of ["C03","C07"]) await run(browser,key);
  } finally {await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});

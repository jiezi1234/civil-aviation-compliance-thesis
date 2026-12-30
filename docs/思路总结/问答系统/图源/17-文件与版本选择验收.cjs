// Replay sanitized server responses. --live uses the actual API and deletes only its new sessions.
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const read=(file)=>fs.readFileSync(path.join(__dirname,"../附件",file),"utf8");
const recorded=JSON.parse(read("17-文件与版本定位/examples.json"));
const starters=JSON.parse(read("14-问候与使用帮助/after.json")).starters;
const live = process.argv.includes("--live");
const origin = "http://127.0.0.1:18781";

async function run(browser,key) {
  const turns=recorded.runs[key];
  const session={context:{},history:[],revision:0};

  function emulate(req,url) {
    const route = url.pathname;
    const send = (body,status=200)=>req.respond({status,contentType:"application/json",body:JSON.stringify(body)});
    if (route==="/health") return send(recorded.health);
    if (route==="/chat/examples") return send(starters);
    if (route==="/sessions") return send({token:"offline",session},201);
    if (route==="/sessions/current") return send(session);
    if (route==="/sessions/turns") {
      const expected=turns[session.revision];
      const input=JSON.parse(req.postData());
      if (!expected || input.revision!==session.revision || input.message!==expected.entry.message ||
          input.action!==(expected.entry.submitted_action||"auto")) return send({},409);
      session.history.push(expected.entry);
      session.context=expected.context;
      session.revision++;
      return send({session,reply:expected.entry});
    }
    const ref=route.match(/^\/sessions\/turns\/(\d+)\/sources\/(E\d+)$/);
    if (ref) return send(turns[Number(ref[1])-1].sources[ref[2]]);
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
    const sizes=[1260,1024,760,390,320];
    const size=async width=>{
      await page.setViewport({width,height:width>760?856:844});
      await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:width===390?"dark":"light"}]);
      await page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
      assert.deepEqual(await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(
        "#thread,.turn,#quick,#composer,.variants,.publication")].filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1)
        .map(el=>el.tagName+"."+el.className)),[]);
    };
    await page.setViewport({width:1260,height:856});
    await page.goto(origin+"/chat");
    await ready();
    testToken=await page.evaluate(()=>sessionStorage.getItem("caac.conversation"));
    assert.ok(testToken);
    for (let i=0;i<turns.length;i++) {
      const {entry,context}=turns[i];
      const click=entry.submitted_action==="followup";
      if (click) {
        const pos=(await options()).indexOf(entry.message);
        assert.ok(pos>=0,entry.message);
        await page.click("#quick button:nth-child("+(pos+1)+")");
      }
      const answer=await next(i+1,click?undefined:entry.message);
      if (context.clarification) {
        assert.equal(answer,entry.answer);
        assert.deepEqual(await options(),context.clarification.options);
        assert.equal(await page.$(latest+" .evidence"),null);
      }
      if (entry.document_info) {
        const shown=await text(latest+" .evidence");
        for (const data of Object.values(entry.document_info)) {
          for (const part of [data.code,data.listed].filter(Boolean)) assert.ok(shown.includes(part),shown);
          if (data.amendment) assert.ok(shown.includes("修改决定"));
          if (data.copies>1) assert.ok(shown.includes("处正文一致"));
        }
      }
      if (entry.source_variants) {
        const hrefs=await page.$$eval(latest+" .variants a",items=>items.map(a=>a.href));
        assert.deepEqual(hrefs,entry.source_variants.map(r=>r.url+"#page="+r.page_start));
        assert.equal(await page.$(latest+" .evidence"),null);
      }
      await page.reload();
      await ready();
      assert.equal(await text(latest+" .answer"),answer);
      if (context.clarification) assert.deepEqual(await options(),context.clarification.options);
      assert.equal(calls,i+1);
      for (const width of sizes) {
        await size(width);
        if (key==="click" && i===0 && width===1260) await screenshot("17-01-同名文件选择版本");
        if (key==="click" && i===1 && width===390) await screenshot("17-02-版本内继续确认部位");
        if (key==="demo-T11" && width===1024) await screenshot("17-03-同条多来源核对");
        if (key==="demo-P20" && i===1 && width===1260 && !live) {
          await page.setViewport({width:1260,height:1238});
          await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
          await screenshot("17-04-追溯版本与原文");
        }
      }
      await size(1260);
      for (const c of entry.citations) {
        const box=latest+' details.source[data-ref="'+c.ref+'"]';
        await page.click(box+" summary");
        await page.waitForSelector(box+" .sourceText p");
        const actual=(await text(box+" .sourceText p")).replace(/\s+/g,"");
        const body=turns[i].sources[c.ref].source.span[2].replace(/\s+/g,"");
        assert.equal(actual,body);
        await page.click(box+" summary");
      }
    }
    assert.deepEqual(errors,[]);
    console.log(live?"Live":"Offline",key,"turns",calls,"verified history, sources, controls and five widths");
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
    for (const key of ["click","demo-V09","demo-T11","demo-P20","demo-T10","combined"]) await run(browser,key);
  } finally {await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});

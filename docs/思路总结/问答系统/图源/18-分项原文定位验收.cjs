// Replay sanitized server responses. --live uses the actual API and deletes only its new sessions.
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const read=(file)=>fs.readFileSync(path.join(__dirname,"../附件",file),"utf8");
const recorded=JSON.parse(read("18-比较型问题/examples.json"));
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
  let calls=0, testToken, jumped=0;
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
      await page.setViewport({width,height:width>760?1010:936});
      await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:width===390?"dark":"light"}]);
      await page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
      assert.deepEqual(await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(
        "#thread,.turn,#quick,#composer,.comparison,.sourceText,.publication")].filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1)
        .map(el=>el.tagName+"."+el.className)),[]);
    };
    await page.setViewport({width:1260,height:856});
    await page.goto(origin+"/chat");
    await ready();
    testToken=await page.evaluate(()=>sessionStorage.getItem("caac.conversation"));
    assert.ok(testToken);
    for (let i=0;i<turns.length;i++) {
      const reference=turns[i].entry;
      let {entry,context}=turns[i];
      const response=page.waitForResponse(r=>r.url()===origin+"/sessions/turns" && r.status()===200);
      const click=entry.submitted_action==="followup";
      if (click) {
        const pos=(await options()).indexOf(entry.message);
        assert.ok(pos>=0,entry.message);
        await page.click("#quick button:nth-child("+(pos+1)+")");
      }
      const answer=await next(i+1,click?undefined:entry.message);
      const payload=await (await response).json();
      ({context}=payload.session);
      entry=payload.session.history[i];
      assert.equal(entry.status,reference.status,key);
      assert.equal(entry.message,reference.message);
      assert.deepEqual(entry.citations.map(c=>c.unit_id),reference.citations.map(c=>c.unit_id));
      if (entry.breakdown || reference.breakdown) {
        assert.equal(answer,entry.answer);
        const b=entry.breakdown;
        assert.equal(b.complete,reference.breakdown.complete);
        assert.equal(b.items.length,reference.breakdown.items.length);
        assert.deepEqual(b.items.map(r=>!!r.evidence.length),reference.breakdown.items.map(r=>!!r.evidence.length));
        assert.equal(await page.$$eval(latest+" .comparison strong.warning",els=>els.length),
                     b.items.filter(r=>!r.evidence.length).length);
        for (const item of b.items) assert.ok(answer.includes(item.label));
      }
      if (context.clarification) {
        assert.equal(answer,entry.answer);
        assert.deepEqual(await options(),context.clarification.options);
        assert.equal(await page.$(latest+" .evidence"),null);
      }
      await page.reload();
      await ready();
      assert.equal(await text(latest+" .answer"),answer);
      if (context.clarification) assert.deepEqual(await options(),context.clarification.options);
      assert.equal(calls,i+1);
      for (const width of sizes) {
        await size(width);
        const values=await page.$$eval(latest+" .comparison .measurement",els=>els.map(el=>
          ({lines:el.getClientRects().length,value:el.textContent})));
        assert.ok(values.every(el=>el.lines===1));
        if (key==="version" && i===1) assert.ok(values.some(el=>el.value==="５０厘米"));
        if (key==="order" && i===0 && width===1260) await screenshot("18-01-比较两个处理阶段");
        if (key==="gap" && width===1260) await screenshot("18-02-缺证分项保留");
        if (key==="version" && i===1 && width===390 && !live && process.argv.includes("--screens")) {
          await page.setViewport({width,height:1420});
          await page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
          await screenshot("18-04-选择版本后比较");
        }
        if (key==="third" && width===1024) await screenshot("18-05-三个条件分别回答");
        if (key==="document" && i===0 && width===1260) await screenshot("18-06-先选文件再比较");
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
      if (!entry.breakdown) continue;
      const b=entry.breakdown;
      const anchors=[...b.common,...b.items.flatMap(it=>it.evidence)];
      const controls=await page.$$(latest+" .comparison .answerRef");
      assert.equal(controls.length,anchors.length);
      for (const [idx,part] of anchors.entries()) {
        const box=latest+' details.source[data-ref="'+part.ref+'"]';
        assert.equal(await controls[idx].evaluate(b=>b.textContent),"["+part.ref+"]");
        const body=turns[i].sources[part.ref].source.span[2];
        const focus=Array.from(body).slice(part.start,part.end).join("");
        assert.ok(answer.includes(focus));
        await controls[idx].click();
        const active=box+'[open] mark.picked[data-pos="'+part.start+"-"+part.end+'"]';
        await page.waitForSelector(active);
        assert.equal(await text(active),focus);
        assert.equal((await page.$$(box+" mark.picked")).length,1);
        assert.equal(await page.$eval(active,el=>{
          const t=document.getElementById("thread").getBoundingClientRect();
          const rect=el.getBoundingClientRect();
          return rect.top<t.bottom && rect.bottom>t.top;
        }),true);
        jumped++;
        if (key==="order" && i===0 && idx===1) await screenshot("18-03-同条定位第二处原文");
      }
      assert.equal(calls,i+1);
    }
    assert.deepEqual(errors,[]);
    console.log(live?"Live":"Offline",key,"turns",calls,"proof links",jumped,"history and five widths checked");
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
    for (const key of Object.keys(recorded.runs)) await run(browser,key);
  } finally {await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});

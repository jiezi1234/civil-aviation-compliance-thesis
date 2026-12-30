// Run without a server to replay the three archived turns. --live uses its own short-lived session.
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const proof = JSON.parse(fs.readFileSync(path.resolve(__dirname,"../附件/14-问候与使用帮助/after.json"),"utf8"));
const live = process.argv.includes("--live");
const origin = "http://127.0.0.1:18781";
const session = {context:{},history:[],revision:0};

function emulate(req,url) {
  const route = url.pathname;
  const send = (body,status=200)=>req.respond({status,contentType:"application/json",body:JSON.stringify(body)});
  if (route==="/health") return send(proof.health);
  if (route==="/chat/examples") return send(proof.starters);
  if (route==="/sessions") return send({token:"offline",session},201);
  if (route==="/sessions/current") return send(session);
  if (route==="/sessions/turns") {
    const item = proof.turns[session.revision], input = JSON.parse(req.postData());
    if (input.revision!==session.revision || input.message!==item?.message) return send({},409);
    session.history.push(item);
    session.revision++;
    return send({session,reply:item});
  }
  const file = {"/chat":["index.html","text/html"],"/chat/main.js":["main.js","text/javascript"],
                "/chat/style.css":["style.css","text/css"]}[route];
  if (!file) return req.respond({status:404,body:""});
  return req.respond({status:200,contentType:file[1]+"; charset=utf-8",
    body:fs.readFileSync(path.join(root,"scripts/qa_dev/web",file[0]))});
}

async function main() {
  const browser=await puppeteer.launch({headless:true,executablePath:process.env.CHROME_PATH ||
     "C:/Program Files/Google/Chrome/Application/chrome.exe",args:["--disable-background-networking"]});
  const page=await browser.newPage();
  const errors=[];
  let calls=0, testToken;
  try {
    page.setDefaultTimeout(10000);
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
    const value=()=>page.$eval("#question",el=>el.value);
    const fill=message=>page.$eval("#question",(el,msg)=>{
      el.value=msg;
      el.dispatchEvent(new Event("input"));
    },message);
    const screenshot=async name=>{
      if (!process.argv.includes("--screens")) return;
      await page.evaluate(()=>document.fonts.ready);
      await page.screenshot({path:path.resolve(__dirname,"../图片/"+name+".png")});
    };
    const send=async index=>{
      const expected=proof.turns[index];
      await fill(expected.message);
      await page.click("#send");
      await page.waitForSelector("#history article:nth-child("+(index+1)+")");
      await ready();
      assert.equal(await text(latest+" .answer"),expected.answer);
      assert.match(await text(latest+" .meta"),/本地回复/);
      assert.doesNotMatch(await text(latest+" .meta"),/范围|次模型调用|条文查证/);
      assert.equal(await page.$$eval(latest+" :is(.warning,.evidence,.tools,.routes)",els=>els.length),0);
      assert.equal(calls,index+1);
    };
    await page.setViewport({width:1260,height:845});
    await page.goto(origin+"/chat");
    await ready();
    testToken=await page.evaluate(()=>sessionStorage.getItem("caac.conversation"));
    assert.ok(testToken);
    await send(0);
    const options=proof.starters.filter(s=>s.suggested);
    assert.equal(options.length,2);
    const list=".suggestions button";
    assert.equal(await page.$$eval(list,els=>els.length),2);
    await screenshot("14-02-问候与示例");
    await page.focus(list);
    await page.keyboard.press("Enter");
    assert.equal(await value(),options[0].message);
    assert.equal(await page.evaluate(()=>document.activeElement.id),"question");
    assert.equal(calls,1);
    await page.click(list+":last-child");
    assert.equal(await value(),options[1].message);
    await fill("尚未发送的草稿");
    await page.click(list);
    assert.equal(await value(),"尚未发送的草稿");
    assert.match(await text("#notice"),/草稿/);
    assert.equal(calls,1);
    await send(1);
    await page.reload();
    await ready();
    assert.equal(await page.$$eval("#history article",els=>els.length),2);
    assert.equal(await page.$$eval(list,els=>els.length),2);
    assert.equal(await text(latest+" .answer"),proof.turns[1].answer);
    for (const width of [1024,760,390,320]) {
      await page.setViewport({width,height:844});
      await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:width===390?"dark":"light"}]);
      await page.evaluate(()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok))));
      assert.deepEqual(await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(
        "#thread,.turn,.suggestions,.starter,#composer")].filter(el=>el.clientWidth && el.scrollWidth>el.clientWidth+1)
        .map(el=>el.tagName+"."+el.className)),[]);
      if (width===390) {
        await page.evaluate(()=>{
          const thread=document.querySelector("#thread");
          thread.scrollTop=document.querySelector("#history .turn:last-child").offsetTop-thread.offsetTop-12;
        });
        await screenshot("14-03-使用帮助");
      }
    }
    await send(2);
    assert.equal(await page.$$eval(list,els=>els.length),0);
    assert.deepEqual(errors,[]);
    console.log(live?"Live":"Offline","conversation, help, thanks, unsent drafts, keyboard, reload and five widths verified");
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

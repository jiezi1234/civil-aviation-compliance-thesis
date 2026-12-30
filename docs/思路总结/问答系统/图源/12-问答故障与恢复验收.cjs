// Replays public, fault-injected HTTP sessions locally. No key, network or model calls.
// Pass --capture to regenerate the two images used in chapter 12.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const sources = path.resolve(__dirname,"../附件");
const fixture = name=>fs.readFileSync(path.join(sources,name),"utf8");
const archive = fixture("12-稳定性验证/final-drill.jsonl").trim().split("\n").map(line=>JSON.parse(line));
const articles = {...JSON.parse(fixture("10-独立评估/articles.json")),...JSON.parse(fixture("12-稳定性验证/extras.json"))};
const origin = "http://127.0.0.1:18781";
const web = path.join(root,"scripts","qa_dev","web");
const capture = process.argv.includes("--capture");
const files = {"/chat":["index.html","text/html"],"/chat/main.js":["main.js","text/javascript"],
               "/chat/style.css":["style.css","text/css"]};
const issues = [];

async function scenario(browser,key,width,height,dark=false) {
  const page = await browser.newPage();
  const job = archive.find(t=>t.key===key);
  const states = [{revision:0,history:[],context:{}},...job.states];
  let cursor=0, posts=0, restore=0, failure;
  const mobile = width<761;
  const handle = async req=>{
    const {origin:host,pathname:url} = new URL(req.url());
    assert.equal(host,origin,"No outside requests permitted");
    const json=(value,status=200)=>req.respond({status,contentType:"application/json",body:JSON.stringify(value)});
    if (files[url]) {
      const [name,type] = files[url];
      return req.respond({status:200,contentType:type+"; charset=utf-8",body:fs.readFileSync(path.join(web,name))});
    }
    if (url==="/favicon.ico") return req.respond({status:204});
    if (url==="/health") return json(archive[0].health);
    if (url==="/chat/examples") return json([]);
    if (url==="/sessions") return json({session:states[0],token:"test-only"},201);
    if (url==="/sessions/current") {
      restore++;
      return json(states[cursor]);
    }
    if (url==="/sessions/turns") {
      const body = JSON.parse(req.postData());
      posts++;
      const stage=failure;
      failure=null;
      if (stage==="busy") return json({detail:"服务已满。本次未提交，请稍后重试。"},429);
      if (stage==="before") return req.abort("connectionfailed");
      assert.equal(body.revision,cursor);
      assert.equal(body.message,states[cursor+1].history.at(-1).message);
      assert.equal(body.action,states[cursor+1].history.at(-1).submitted_action || "auto");
      cursor++;
      if (stage==="after") return req.abort("connectionreset");
      return json({session:states[cursor]});
    }
    const match=url.match(/^\/sessions\/turns\/(\d+)\/sources\/(E\d+)$/);
    if (match) {
      const c=states[cursor].history[Number(match[1])-1].citations.find(c=>c.ref===match[2]);
      const row=articles[c.unit_id];
      const source={...row,span:[0,Array.from(row.body_text).length,row.body_text]};
      return json({source,focus:c.focus,start:c.start,end:c.end});
    }
    throw Error("Unexpected request "+url);
  };
  const step=async (selector,fn)=>page.$eval(selector,fn);
  const content=selector=>step(selector,e=>e.innerText);
  const ready=()=>page.waitForSelector("#question:not(:disabled)",{timeout:5000});
  const snap=async name=>{
    if (capture) await page.screenshot({path:path.join(__dirname,"../图片",name+".png")});
  };
  const checkWidth=async()=>{
    const overflow=await page.evaluate(()=>[...document.querySelectorAll("body,.workspace,.turn,.tool-log,.source,.dock,#quick,#notice")]
      .filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+2).map(e=>e.className||e.id||e.tagName));
    assert.deepEqual(overflow,[]);
  };
  const clickText=async (root,text)=>{
    const element=await page.evaluateHandle((root,text)=>[...document.querySelectorAll(root+" button")]
      .find(b=>b.textContent===text),root,text);
    assert.ok(element.asElement(),text);
    if (mobile) await element.asElement().tap();
    else {await element.asElement().focus();await page.keyboard.press("Enter");}
  };
  const write=async message=>{
    await page.focus("#question");
    await page.keyboard.sendCharacter(message);
  };
  const waitTurn=async n=>{
    await page.waitForSelector(".turn:nth-child("+n+")",{timeout:5500});
    await ready();
  };
  try {
    page.on("pageerror",e=>issues.push(e.message));
    await page.setViewport({width,height,isMobile:mobile,hasTouch:mobile});
    await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:dark?"dark":"light"}]);
    await page.setRequestInterception(true);
    page.on("request",req=>handle(req).catch(e=>{issues.push(e.message);return req.abort()}));
    await page.goto(origin+"/chat");
    await ready();
    const first=states[1].history[0].message;
    await write(first);
    if (key==="N49") {
      for (const mode of ["busy","before"]) {
        failure=mode;
        await page.click("#send");
        await page.waitForFunction(word=>document.getElementById("notice").innerText.includes(word),
          {timeout:4500},mode==="busy"?"服务已满":"核对最新记录");
        await ready();
        assert.equal(await step("#question",e=>e.value),first);
        assert.equal(cursor,0);
        await checkWidth();
      }
      await clickText("#notice","核对最新记录");
      await ready();
      assert.equal(posts,2);
      assert.equal(restore,2);
    }
    await page.keyboard.press("Tab");
    await page.click("#send");
    await waitTurn(1);
    if (key==="C09") {
      await write(states[2].history[1].message);
      await page.keyboard.press("Enter");
      await waitTurn(2);
    }
    assert.match(await content("#quick"),/重试本题/);
    const turn=".turn:last-child";
    if (key!=="G04") {
      assert.match(await content(turn+" .meta"),/模型响应超时/);
      assert.match(await content(turn+" .source summary"),/候选/);
      await page.click(turn+" .tool-log > summary");
      assert.match(await content(turn+" .tool-log"),/选取原文.*超时/);
      await checkWidth();
      if (key==="N49" && !mobile) {
        await page.$eval("#thread",e=>{e.scrollTop=0});
        await snap("12-01-选句超时与候选条文");
      }
      await page.click(turn+" .tool-log > summary");
      await page.click(turn+" .source summary");
      await page.waitForSelector(turn+" .source[data-loaded=yes]",{timeout:5000});
      assert.match(await content(turn+" .source"),/原文已核对/);
      await checkWidth();
      if (key==="C09" && dark) await snap("12-02-补充条件后查阅候选原文");
    } else {
      assert.match(await content(turn+" .meta"),/图谱暂不可用/);
      assert.equal(await page.$(turn+" .source"),null);
    }
    if (key==="N49") failure="after";
    await clickText("#quick","重试本题");
    await waitTurn(states.length-1);
    assert.match(await content(turn+" .meta"),/条文查证/);
    assert.doesNotMatch(await content("#quick"),/重试本题/);
    if (key==="N49") {
      assert.match(await content("#notice"),/没有重复发送/);
      assert.equal(posts,4);
      assert.equal(restore,3);
    }
    if (key==="C09") assert.match(await content("#scope"),/通用机场/);
    await checkWidth();
    await page.reload();
    await ready();
    assert.equal(await page.$$eval(".turn",items=>items.length),states.length-1);
    assert.equal(posts,(key==="N49"?2:0)+states.length-1);
    await checkWidth();
    console.log(key,width,dark?"dark":"light","ok",posts,"submits",restore,"reads");
  } finally {await page.close();}
}

async function main() {
  const browser=await puppeteer.launch({headless:true,executablePath:process.env.CHROME_PATH||
    "C:/Program Files/Google/Chrome/Application/chrome.exe",args:["--disable-background-networking","--disable-component-update"]});
  try {
    await scenario(browser,"N49",1360,1070);
    await scenario(browser,"N49",360,800,true);
    await scenario(browser,"C09",412,915,true);
    await scenario(browser,"G04",900,800);
    assert.deepEqual(issues,[]);
  } finally {await browser.close();}
}
main().catch(e=>{console.error(e);process.exitCode=1});

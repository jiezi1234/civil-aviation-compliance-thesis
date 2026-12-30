// Exercise the exported file while offline. Pass --capture to update the figures for section 15.
const path = require("node:path");
const fs = require("node:fs");
const {pathToFileURL} = require("node:url");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const report = path.resolve(__dirname,"../附件/15-第二轮独立评估");
const url = pathToFileURL(path.join(report,"逐题核对.html")).href;
const captures = process.argv.includes("--capture");
const read = name=>JSON.parse(fs.readFileSync(path.join(report,name+".json"),"utf8"));
const originals = read("articles");
const grades = read("scores");
const logged = Object.fromEntries(["after","before"].map(name=>[name,Object.fromEntries(
  fs.readFileSync(path.join(report,name+".jsonl"),"utf8").trim().split(/\r?\n/)
    .map(line=>JSON.parse(line)).filter(r=>r.key).map(r=>[r.key,r.turns]))]));

async function run(){
 const browser = await puppeteer.launch({headless:true,executablePath:process.env.CHROME_PATH||
   "C:/Program Files/Google/Chrome/Application/chrome.exe",args:["--disable-background-networking"]});
 try{
  const page=await browser.newPage();
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  page.on("request",r=>{if(/^https?:/.test(r.url()))errors.push(r.url())});
  page.on("console",m=>{if(m.type()==="error")errors.push(m.text())});
  await page.setOfflineMode(true);
  const view = width=>page.setViewport({width,height:width<700?860:960,deviceScaleFactor:1});
  const shoot=async filename=>{
   if(!captures)return;
   await page.evaluate(async()=>{await document.fonts.ready;window.scrollTo(0,0)});
   await page.screenshot({path:path.resolve(__dirname,"../图片",filename+".png")});
  };
  const count=()=>page.$$eval("#choices button",a=>a.length);
  const value=s=>page.$eval(s,n=>n.textContent);
  const safe=async()=>{
    assert.deepEqual(await page.evaluate(()=>[...document.querySelectorAll(
      'body, main, #picker, #detail, .pane, .answer, .original, article details, #overview'
    )].filter(n=>n.clientWidth&&n.scrollWidth>n.clientWidth+2).map(n=>n.className||n.id||n.tagName)),[]);
  };
  const open=async key=>{
    await page.goto(url+(key?"#"+key:""),{waitUntil:"load"});
    assert.deepEqual(errors,[]);
    await page.waitForSelector("#pickers button",{timeout:4500});
    if(key)assert.equal(await page.evaluate(()=>location.hash),"#"+key);
  };
  await view(1480);
  await open();
  assert.equal(await count(),21);
  assert.equal(await page.$eval("#set",e=>e.value),"failed");
  assert.equal(await page.$eval("#choices [aria-current=true]",e=>e.dataset.key),"C01");
  assert.deepEqual(await page.$$eval(".pane h3",els=>els.map(n=>n.textContent)),["实际回答","参考要点","条文原文"]);
  await page.click("#statsbtn");
  assert.equal(await page.$$eval("#overview table",els=>els.length),2);
  assert.match(await value("#overview"),/5 组由错转对，0 组由对转错/);
  await safe();await shoot("15-01-同题对照成绩");
  await page.click("#statsbtn");
  for(const [v,n] of Object.entries({all:120,loss:0,gain:5,neither:21,family:17,other:99,S:14,R:16,K:16,failed:21})){
   await page.select("#set",v);
   assert.equal(await count(),n,v);
   if(v==="loss"){
    await page.click("#allCases");
    assert.equal(await count(),120);
   }
  }
  await page.select("#group","C");
  assert.equal(await count(),13);
  await page.select("#reason","补充被当成新题");
  assert.equal(await count(),Object.keys(grades.after).filter(k=>k.startsWith("C")&&grades.after[k].some(t=>!t.correct)&&
    ["after","before"].some(a=>grades[a][k].some(t=>t.symptom==="补充被当成新题"))).length);
  await page.type("#search","C03");
  assert.equal(await count(),1);
  await page.hover("[data-key=C03]");
  await page.click("[data-key=C03]");
  await safe();
  await page.click("[data-arm=before]");
  assert.equal(await page.$eval("[data-arm=before]",e=>e.getAttribute("aria-pressed")),"true");
  await page.click("[data-related=S03]");
  assert.match(await value(".scene"),/^S03/);
  await page.click("#back");
  assert.equal(await count(),1);
  assert.equal(await page.$eval("#search",e=>e.value),"C03");
  assert.equal(await page.$eval("#pickers [aria-pressed=true]",n=>n.dataset.arm),"before");
  await page.type("#search","无匹配");
  assert.equal(await count(),0);
  await page.click("#reset");
  assert.equal(await count(),21);
  await page.click("#next");
  assert.match(await value(".scene"),/^C03/);
  await page.click("#prev");
  assert.match(await value(".scene"),/^C01/);
  await page.click("[data-key=C03]");
  await shoot("15-02-补充条件未承接");
  await page.select("#set","gain");
  await page.click("[data-key=G07]");
  await shoot("15-03-两跳依据与原文");
  await page.focus("#detail summary");
  await page.keyboard.press("Enter");
  assert(await page.$("#detail details[open]"));
  await safe();
  await open("K03");
  assert.match(await value(".reason"),/跨款/);
  await open("C06");
  await page.focus("[data-arm=before]");await page.keyboard.press("Space");
  assert.equal(await page.$eval("#pickers [aria-pressed=true]",n=>n.dataset.arm),"before");
  await page.click("[data-arm=after]");
  await page.evaluate(()=>{location.hash="G07"});
  await page.waitForFunction(()=>document.querySelector(".scene").textContent.startsWith("G07"));
  // Compare actual DOM text and marked spans for all 384 turns against the independent log and archive.
  const observed=await page.evaluate(()=>{
   const list=[];
   for(const set of ["all","R","S","K"]){
    const mode=document.querySelector("#set");mode.value=set;mode.dispatchEvent(new Event("change"));
    for(const b of document.querySelectorAll("#choices button")){
     b.click();
     for(const variant of ["after","before"]){
      document.querySelector('[data-arm="'+variant+'"]').click();
      const article=document.querySelector("#detail");
      list.push({key:b.dataset.key,variant,
       texts:[...article.querySelectorAll(".answer")].map(n=>n.textContent),
       verdict:article.querySelector('[aria-pressed=true]').textContent.endsWith("· 通过"),
       marks:[...article.querySelectorAll(".original mark")].map(n=>n.textContent),
       bodies:[...article.querySelectorAll(".original")].map(n=>n.textContent),
       overflow:[article,...article.querySelectorAll(".text,.pane")].some(n=>n.scrollWidth>n.clientWidth+2)});
     }
    }
   }
   return list;
  });
  assert.equal(new Set(observed.map(x=>x.key+x.variant)).size,332);
  let turns=0;
  for(const r of observed){
   const pair=logged[r.variant][r.key],id=r.variant+" "+r.key;
   assert.equal(r.overflow,false,id);
   assert.equal(r.verdict,grades[r.variant][r.key].every(x=>x.correct),id);
   assert.deepEqual(r.texts,pair.map(t=>t.answer),id);
   for(const t of pair){
    turns++;
    for(const c of t.citations){
     const article=originals[c.unit_id].body_text;
     assert(r.bodies.includes(article),id+" missing article");
     const excerpt=Array.from(article).slice(c.start,c.end).join("");
     assert(r.marks.some(text=>text.includes(excerpt))||r.marks.join("").includes(excerpt),id+" missing highlight");
    }
   }
  }
  assert.equal(turns,384);
  await open("C03");
  for (const width of [1280,1100,1024,950,830,700,390,320]){
   await view(width);
   await safe();
   await page.click("#statsbtn");await safe();await page.click("#statsbtn");
   if(width<=1010){
    assert.equal(await page.$eval("#choices",n=>getComputedStyle(n).display),"none");
    await page.click("#reopen");
    await safe();
    await page.click("[data-key=C03]");
    assert.equal(await page.$eval("#choices",n=>getComputedStyle(n).display),"none");
   }
  }
  await view(390);
  await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:"dark"}]);
  await open("K11");await safe();
  await page.click("#detail summary");await safe();
  await open("A01");await safe();
  await page.click("#reopen");await page.click("#reset");await safe();
  assert.deepEqual(errors,[]);
  console.log("Passed offline. 332 sessions,",turns,"turns, filters, deep links, text, spans, keyboard, dark mode and 9 widths.");
 }finally{await browser.close()}
}
run().catch(err=>{console.error(err);process.exitCode=1});

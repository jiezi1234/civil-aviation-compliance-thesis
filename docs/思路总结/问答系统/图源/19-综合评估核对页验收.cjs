// Recreate the offline evidence screenshots and exercise the comparison paths.
const path = require("node:path");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const { pathToFileURL } = require("node:url");
const root = path.resolve(__dirname,"../../../..");
const puppeteer = require(require.resolve("puppeteer-core",{paths:[__dirname,path.join(root,".dev/notes-build")]}));
const base = path.resolve(__dirname,"../附件/19-无定位与多轮综合评估");
const target = pathToFileURL(path.join(base,"逐题核对.html")).href;
const figures = path.resolve(__dirname,"../图片");
const stats = JSON.parse(fs.readFileSync(path.join(base,"report.json"),"utf8")).stats;
const capture = process.argv.includes("--capture");

async function check(browser,width,height,dark=false){
 const page = await browser.newPage();
 const modes = [];
 const errors = [], access=[];
 page.on("pageerror",err=>errors.push(err.message));
 page.on("request",request=>{ if(request.url().startsWith("http")) access.push(request.url()) });
 await page.setViewport({width,height});
 await page.emulateMediaFeatures([{name:"prefers-color-scheme",value:dark?"dark":"light"},{name:"prefers-reduced-motion",value:"reduce"}]);
 const open = async address=>{
  await page.goto(address);
  await page.evaluate(()=>document.fonts.ready);
 };
 const verify = async (expected,sel="#detail")=>{
  const state = await page.evaluate(s=>({
   active:location.hash, width:document.documentElement.scrollWidth, found:!!document.querySelector(s),
   conflict:[...document.querySelectorAll("button,td,th,.pane,.text")].filter(q=>q.offsetWidth>0&&q.scrollWidth>q.clientWidth+2).map(q=>q.textContent.slice(0,30))
  }),sel);
  assert.equal(state.active,expected);
  assert.ok(state.found);
  assert.ok(state.width<=width);
  assert.deepEqual(state.conflict,[]);
 };
 const shot=async (name)=>{
  if(!capture || dark || width!==1480) return;
  await page.mouse.move(0,0);
  await page.evaluate(()=>{window.scrollTo(0,0);document.activeElement.blur()});
  await page.screenshot({path:path.join(figures,name+".png")});
 };
 const mobile=width<=1010;
 const reveal=async()=>{
  if(mobile&&!await page.$("#picker.opened")) await page.click("#reopen");
 };
 const count=async()=>page.$$eval("#choices button",nodes=>nodes.length);
 await open(target);
 await verify("#I16-3-after");
 assert.equal(await count(),stats.paired.n-stats.paired.after);
 await shot("19-01-闲聊后追问");
 await page.click('[data-turn="1"]');
 await verify("#I16-2-after");
 assert.match(await page.$eval(".pane p",p=>p.textContent),/超出/);
 await page.click('[data-turn="2"]');
 await page.click('[data-jump="B16"]');
 await verify("#B16-2-after",".pane mark");
 await shot("19-02-去掉闲聊");
 await page.click("#back");
 await verify("#I16-3-after");
 await page.click('[data-arm="before"]');
 await verify("#I16-3-before");
 await page.click('[data-arm="after"]');
 await page.click("#statsbtn");
 await verify("#I16-3-after","#overview:not([hidden])");
 assert.equal(await page.$$eval("#overview table",list=>list.length),4);
 await page.click("#statsbtn");
 await reveal();
 await page.select("#mode","paired");
 assert.equal(await count(),stats.arms.after.dialogue.interruptions.all.next_pair.cells.loss.length);
 await page.select("#mode","all");
 await page.select("#group","M");
 assert.equal(await count(),16);
 await page.type("#search","空白关键词404");
 assert.equal(await count(),0);
 await page.click("#emptyreset");
 await reveal();
 await page.select("#mode","loss");
 assert.equal(await count(),stats.paired.cells.loss.length);
 await page.select("#mode","every");
 assert.equal(await count(),184);
 for(const k of ["gain","neither","extras","post","failed"]){
  await page.select("#mode",k);
  assert.ok(await count());
  modes.push(k);
 }
 await page.select("#mode","every");
 await page.select("#reason","social");
 assert.ok(await count());
 await page.click("#reset");
 await page.click("#next");
 await verify("#I17-3-after");
 await page.click("#prev");
 await verify("#I16-3-after");
 await page.focus('[data-turn="1"]');
 await page.keyboard.press("Enter");
 await verify("#I16-2-after");
 await open(target+"#G04-1-after");
 await page.waitForSelector('[data-key="G04"][aria-current="true"]');
 await verify("#G04-1-after");
 await page.click("details:last-child summary");
 await verify("#G04-1-after","details[open]");
 await open(target+"#M16-1-before");
 await page.waitForSelector('[data-key="M16"][aria-current="true"]');
 await verify("#M16-1-before");
 await open(target+"#V08-2-after");
 await page.waitForSelector('[data-key="V08"][aria-current="true"]');
 await verify("#V08-2-after");
 await page.reload();
 await verify("#V08-2-after");
 assert.deepEqual(errors,[]);
 assert.deepEqual(access,[]);
 console.log(width,height,dark?"dark":"light","passed",modes.length,"filters");
 await page.close();
}
(async()=>{
 const browser=await puppeteer.launch({headless:true,executablePath:process.env.CHROME_PATH ||
   "C:/Program Files/Google/Chrome/Application/chrome.exe",args:["--disable-background-networking"]});
 try{
  for(const viewport of [[1480,940],[1176,788,true],[820,1030],[390,844],[360,800,true]])await check(browser,...viewport);
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});

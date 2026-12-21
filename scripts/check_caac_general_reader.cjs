const {chromium}=require("playwright");
const path=require("path"),fs=require("fs"),assert=require("node:assert/strict");
const {pathToFileURL}=require("url");
const dir=path.resolve("docs/思路总结/知识图谱");
const href=pathToFileURL(path.join(dir,"附件/42-独立文件逐条核验.html")).href;
const screenshots=process.argv.includes("--screens");
const view=path.resolve("tmp/generalization-v1");
(async()=>{
 const browser=await chromium.launch({channel:"chrome",headless:true});
 const errors=[],remote=[];
 try{
  if(screenshots)fs.mkdirSync(view,{recursive:true});
  for(const [width,scheme] of [[1360,"light"],[748,"dark"],[320,"light"]]){
   const p=await browser.newPage({viewport:{width,height:920},colorScheme:scheme});
   p.on("pageerror",x=>errors.push(String(x)));
   p.on("request",r=>{if(!r.url().startsWith("file://"))remote.push(r.url().split(":")[0])});
   await p.goto(href+"#G27");
   await p.waitForSelector("#choices button",{timeout:8000});
   await p.selectOption("#jump","G01");
   assert(await p.locator("#prev").isDisabled());
   await p.locator("#next").click();
   assert.equal(await p.locator("#jump").inputValue(),"G02");
   await p.locator("#prev").click();
   await p.selectOption("#jump","G30");
   assert(await p.locator("#next").isDisabled());
   await p.selectOption("#jump","G27");
   await p.locator("#choices button").filter({hasText:"无需提供"}).first().click();
   assert.equal(await p.locator("#text mark").innerText(),"无需提供");
   let link=p.url();
   await p.reload();
   assert.equal(await p.locator("#text mark").innerText(),"无需提供");
   assert((await p.locator("#paired").innerText()).includes("要求 · 禁"));
   await p.getByText("查看该候选的复核意见",{exact:true}).click();
   assert.equal(await p.locator("#text mark").innerText(),"提供");
   assert((await p.locator("#votes").innerText()).includes("支持"));
   await p.goto(link);
   await p.waitForFunction(()=>document.querySelector("#text mark")?.textContent==="无需提供");
   await p.locator("#probeBox summary").click();
   assert.equal(await p.locator("#answers .side").count(),2);
   await p.locator("#rawBox summary").click();
   await p.locator("#views button").nth(1).click();
   assert(Array.isArray(JSON.parse(await p.locator("#raw").innerText()).rules));
   if(screenshots){
    await p.locator("#rawBox summary").click();
    await p.evaluate(()=>scrollTo(0,0));
    await p.screenshot({path:path.join(view,"reader-"+width+".png")});
   }
   const r=await p.evaluate(expand=>{
    const check=(v,n)=>{if(!v)throw Error(n)};
    const $=id=>document.getElementById(id);
    const data=JSON.parse($("archive").textContent);
    let count=0,actions=0,hits=0,cards=0,refs=0,probes=0,measurements=0,marks=0;
    const overflow=id=>{measurements++;check(document.documentElement.scrollWidth<=innerWidth+1,id+" overflow "+document.documentElement.scrollWidth)};
    for(const [s,item] of Object.entries(data)){
      $("jump").value=s;$("jump").dispatchEvent(new Event("change"));
      check($("title").textContent===item.meta.title,s);
      check($("text").textContent===item.source,"source "+s);
      count++;refs+=item.refs.length;cards+=item.cards.length;probes+=$("answers").children.length;
      overflow(s);
      for(const el of document.querySelectorAll("details"))el.open=true;
      check($("contexts").querySelectorAll(".context").length===item.meta.context.length,"context "+s);
      for(const b of $("views").children){b.click(); JSON.parse($("raw").textContent);overflow(s)}
      for(const b of $("choices").children){
        b.click();actions++;
        check(b.getAttribute("aria-pressed")==="true","choice "+s);
        check($("choices").querySelectorAll("[aria-pressed=true]").length===1,"unique "+s);
        if($("outcome").firstChild.textContent==="完整匹配")hits++;
        const selected=$("text").querySelector("mark");
        check(selected&&b.textContent.includes(selected.textContent),"marker "+s);
        overflow(s);
        for(const k of document.querySelectorAll(".ev")){
          let [a,c,z]=JSON.parse(k.dataset.span);
          check([...item.source].slice(a,c).join("")===z,"span "+s);marks++;
          if(expand){k.click();check($("text").querySelector("mark").textContent===z,"click "+s)}
        }
      }
    }
    return {count,refs,cards,actions,hits,probes,measurements,marks};
   },width===1360);
   assert.deepEqual([r.count,r.refs,r.cards,r.actions,r.hits,r.probes],[30,137,114,174,24,60]);
   console.log(width,scheme,link.split("#").at(-1),JSON.stringify(r));
   await p.close();
  }
  assert.deepEqual(errors,[]);
  assert.deepEqual(remote,[]);
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});

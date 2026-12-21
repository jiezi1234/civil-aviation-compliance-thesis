/* Verify the standalone local evidence reader and render editable research figures.
 * Run from the project root with playwright and Google Chrome installed. */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {pathToFileURL} = require("node:url");
const {chromium} = require("playwright");

const dir = path.resolve("docs/思路总结/知识图谱");
const flags = new Set(process.argv.slice(2));
const url = (...args) => pathToFileURL(path.join(dir,...args)).href;

async function inspectReader(browser) {
    const page = await browser.newPage({viewport:{width:1320,height:960},offline:true});
    const errors = [];
    page.on("pageerror",e=>errors.push(String(e)));
    page.on("request",r=>{if(/^https?:/.test(r.url()))errors.push(r.url())});
    page.on("console",c=>{if(c.type()==="error")errors.push(c.text())});
    await page.goto(url("附件","45-逐片与动作双向核验.html"));
    assert.deepEqual(errors,[]);
    assert.match(await page.title(), /^G05/);
    for(const [selector,hash] of [
        ["button[data-group=H]","#H10-2"],
        ["button[data-run=dev]","#H10-2-dev"],
        ["button[data-dir='-1']","#H09-1-dev"],
        ["button[data-dir='-1']","#H08-1-dev"],
        [".navsteps button:last-child","#H08-2-dev"],
        ["button[data-run=first]","#H08-2"],
    ]) {
        await page.locator(selector).click({timeout:3500});
        await page.waitForFunction(h=>location.hash===h &&
            document.querySelector("#announce").textContent.startsWith(h.slice(1,4)+" 第 "+h.split("-")[1]+" 片") &&
            document.querySelector("[data-run][aria-pressed=true]").dataset.run===(h.includes("-dev")?"dev":"first"),hash,{timeout:2500});
    }
    await page.selectOption("#choose","H03");
    await page.waitForFunction(()=>sid==="H03"&&part===1);
    await page.click("button[data-group=G]");
    await page.waitForFunction(()=>sid==="G05"&&part===11);
    await page.click("#actionList .chip:nth-of-type(3)");
    await page.waitForFunction(()=>chosen===3);
    assert.equal(await page.locator(".focus mark").textContent(),"更换");
    await page.goBack();
    await page.waitForFunction(()=>chosen===2);

    const totals=await page.evaluate(()=>{
        function check(ok,msg){if(!ok) throw Error(sid+" "+part+" "+version+" "+msg)}
        function go(h){history.replaceState(null,"",h);load()}
        const find=s=>document.querySelector(s);
        const query=s=>[...document.querySelectorAll(s)];
        const counters=[];
        for(const rev of ["","-dev"]){
            let samples=0,pieces=0,actions=0,decisions=0;
            for(const code of all){
                go("#"+code+"-1"+rev);
                check(sid===code && version===(rev?"dev":"first"),"hash");
                const {tp,fp,fn}=rows.scores.action;
                check(query("#actionList .hit").length===tp&&query("#actionList .miss").length===fp&&
                    query("#missingList .chip").length===fn,"action counts");
                const printed=query(".fragment").map(x=>x.textContent.slice(x.querySelector("small").textContent.length)).join("");
                check(printed===rows.text,"lossless rendering");
                check(rows.actions.filter(x=>rows.reference.some(y=>same(x,y)&&roleKey(x)===roleKey(y))).length===rows.scores.complete.tp,"complete counts");
                const refs=new Set();
                for (const piece of rows.pieces) {
                    go("#"+code+"-"+piece.i+rev);
                    check(find(".fragment[aria-pressed=true]").dataset.piece===String(piece.i),"fragment selection");
                    check(find(".focus").textContent===piece.span[2],"verbatim quotation");
                    check(query("div.action").length===piece.actions.length,"reverse mapping");
                    const alerts=(rows.probes||[]).filter(r=>r.i===piece.i);
                    check(!!find("#checks")===!!alerts.length&&alerts.every(q=>find("#checks").textContent.includes(q.evidence[2])),"review prompts");
                    check(!/undefined|\[object Object\]|NaN|片段null/.test(by("detail").textContent),"field rendering");
                    for(const el of query("[data-ref]"))refs.add(el.dataset.ref);
                    for(const el of query("button[data-piece]:enabled")){
                        const link=rows.pieces[Number(el.dataset.piece)-1];
                        check(link && (!Number(el.dataset.act)||link.actions.includes(Number(el.dataset.act))),"unbound link");
                    }
                    pieces++;
                }
                check(rows.decisions.every(d=>refs.has(d.ref))&&refs.size===rows.decisions.length,"decision inventory");
                decisions+=refs.size;
                for (const a of rows.actions) {
                    go("#"+code+"-"+a.i+rev+"-a"+a.id);
                    check(chosen===a.id&&find(".focus mark")?.textContent===a.h[2],"exact core");
                    check(find("#actionList .chip[aria-pressed=true]")?.dataset.act===String(a.id),"selected action");
                    check(find("div.action")?.id==="A"+a.id,"active action first");
                    actions++;
                }
                samples++;
            }
            counters.push({samples,pieces,actions,decisions});
        }
        return counters;
    });
    console.log("reader, frozen then replay",totals);
    assert.deepEqual(totals[0],{samples:42,pieces:384,actions:177,decisions:584});
    assert.deepEqual(totals[1],{samples:42,pieces:384,actions:177,decisions:584});
    for (const [width,theme] of [[320,"dark"],[390,"light"],[820,"dark"],[1360,"light"]]) {
        await page.setViewportSize({width,height:940});
        await page.emulateMedia({colorScheme:theme});
        const bad = await page.evaluate(async()=>{
            await document.fonts.ready;
            const bad=[];
            for(const k of all) {
                history.replaceState(null,"","#"+k+"-1-dev");load();
                for(const box of document.querySelectorAll("details"))box.open=true;
                const x=document.documentElement.scrollWidth;
                if(x>innerWidth+1)bad.push([k,x,innerWidth]);
            }
            return bad;
        });
        assert.deepEqual(bad,[]);
        if(flags.has("--preview")) {
            await page.evaluate(w=>{history.replaceState(null,"",w===1360?"#H08-6-dev":w<380?"#H10-2":"#G05-11");load();window.scrollTo(0,0)},width);
            await page.screenshot({path:"tmp/reader45-"+width+".png"});
        }
    }
    assert.deepEqual(errors,[]);
    await page.close();
}


async function figures(browser) {
    const page = await browser.newPage({viewport:{width:1150,height:694},deviceScaleFactor:1.5,offline:true});
    const files = fs.readdirSync(path.join(dir,"图源")).filter(x=>/^4[567]-01-.+\.svg$/.test(x)).sort();
    assert.deepEqual(files.map(x=>x.slice(0,2)),["45","46","47"]);
    for (const file of files) {
        await page.goto(url("图源",file));
        const bad = await page.evaluate(async()=>{
            await document.fonts.ready;
            const boxes = [...document.querySelectorAll("text")].map(x=>{
                const r=x.getBBox();
                return {x:r.x,y:r.y,w:r.width,h:r.height,text:x.textContent};
            });
            if(!boxes.length)return ["Empty SVG"];
            return boxes.filter((p,i)=>p.x<0||p.y<0||p.x+p.w>1150||p.y+p.h>694||
                boxes.slice(0,i).some(q=>q.x+q.w>p.x&&q.x<p.x+p.w&&q.y+q.h>p.y+2&&q.y<p.y+p.h-2));
        });
        console.log(file,bad);
        assert.deepEqual(bad,[]);
        const dest=path.join(dir,"图片",file.slice(0,-3)+"png");
        const png=await page.screenshot();
        if(flags.has("--write"))fs.writeFileSync(dest,png);
        else assert.ok(fs.readFileSync(dest).equals(png),"Different rendering "+dest);
        if(flags.has("--preview"))await page.screenshot({path:"tmp/fig"+file.slice(0,2)+".png",scale:"css"});
    }
    await page.close();
}

(async()=>{
    const browser = await chromium.launch({channel:"chrome",headless:true});
    try {
        if(!flags.has("--figures-only"))await inspectReader(browser);
        if(!flags.has("--reader-only"))await figures(browser);
    } finally {
        await browser.close();
    }
})().catch(e=>{console.error(e);process.exitCode=1});

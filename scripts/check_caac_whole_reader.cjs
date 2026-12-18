/* Browser end-to-end checks for a local, self-contained read-only report. No public requests. */
const {chromium}=require('playwright')
const {pathToFileURL}=require('node:url')
const path=require('node:path')
const assert=require('node:assert/strict')

const url=pathToFileURL(path.resolve(__dirname,'../docs/思路总结/知识图谱/附件/40-业务规则逐项核验.html')).href
async function run(){
 const browser=await chromium.launch({headless:true,channel:process.env.CAAC_BROWSER||'chrome'})
 try {
  const errors=[],out=[]
  const page=await browser.newPage({viewport:{width:1340,height:960},colorScheme:'light'})
  page.on('pageerror',e=>errors.push(String(e)))
  page.on('console',e=>{if(e.type()==='error')errors.push(e.text())})
  page.on('request',r=>{if(!r.url().startsWith('file:'))out.push(r.url().split(':')[0])})
  await page.route(/^https?:/,route=>route.abort())
  await page.goto(url)
  await page.evaluate(()=>document.fonts.ready)
  const read=sel=>page.locator(sel).textContent()
  assert.equal(await read('#action'),'告知 · 52')
  assert.match(await read('#limits'),/体检合格证持有人.*所在单位/s)
  assert.match(await read('#why'),/分项提出异议/)
  await page.locator('#limits .qu').first().click()
  assert.equal(await read('mark'),'已经死亡的')
  await page.locator('#reset').click()
  assert.equal(await read('mark'),'告知')
  await page.locator('#choices button').first().click()
  await page.waitForFunction(()=>document.getElementById('action').textContent==='收回 · 31')
  await page.locator('#prev').click()
  await page.waitForURL(/#Q10$/)
  await page.locator('#next').click()
  await page.waitForURL(/#Q11$/)
  await page.locator('#case').selectOption('Q09')
  await page.waitForURL(/#Q09$/)
  await page.locator('#context .qu[data-ref="X1"]').first().click()
  assert.equal(await page.locator('#loc').getAttribute('data-ref'),'X1')
  assert.match(await read('#source'),/第二十二条/)
  await page.locator('#reset').click()
  assert.equal(await read('mark'),'责令')
  await page.goto(url+'#invalid')
  assert.match(await read('#hint'),/未找到/)
  const state=await page.evaluate(()=>JSON.parse(document.getElementById('cases').textContent))
  assert.deepEqual([Object.keys(state.cases).length,state.issued,state.read_only],[44,0,true])
  for(const [width,scheme] of [[1340,'light'],[736,'dark'],[320,'light']]){
   await page.setViewportSize({width,height:880})
   await page.emulateMedia({colorScheme:scheme})
   const results=await page.evaluate(async()=>{
    const errors=[],count={actions:0,quotes:0,contexts:0,controls:0,layers:0,clauses:0,mode:0}
    const cases=JSON.parse(document.querySelector('#cases').textContent).cases
    const check=(ok,msg)=>{if(!ok&&errors.length<12)errors.push(location.hash+' '+msg)}
    for(const [sid,c] of Object.entries(cases)){
     count.clauses++
     count.controls+=c.controls.length
     for(const x of c.items){
      const focus=x.event.focus
      const pos=sid+'-'+focus[0]
      await new Promise(done=>{
       if(location.hash==='#'+pos){done();return}
       window.addEventListener('hashchange',done,{once:true});location.hash=pos
      })
      count.actions++
      const q=s=>document.querySelector(s)
      const text=s=>q(s)?.textContent
      check(q('#case').value===sid,'case')
      check(text('#action')===focus[2]+' · '+focus[0],'wrong action')
      check(text('#why')?.length>0,'route')
      check(text('#source')===c.source.span[2],'source')
      check(text('mark')===focus[2],'highlight')
      check(text('#hint')==='','hash')
      check(document.querySelectorAll('.choose[aria-pressed=true]').length===1,'selection')
      check(document.querySelectorAll('.choose').length===c.items.length,'choices')
      check(document.querySelectorAll('#controls .box,#controls .attention').length===c.controls.length,'controls')
      check(text('#opinions').includes('分项'),'missing review info')
      check(text('#origin').includes('严格对照'),'missing strict comparison')
      if(c.comparison[x.id].modal_disagreement){check(text('#limits').includes('情态分歧'),'mode conflict');count.mode++}
      if(c.additional_scope[x.id]){check(text('#layers').includes('未改写'),'layer');count.layers++}
      for(const b of document.querySelectorAll('button.qu')){
       const {ref,pos,end}=b.dataset
       const z=ref==='T'?c.source:c.context[ref]
       const value=Array.from(z.span[2]).slice(+pos,+end).join('')
       check(value===b.textContent&&value.length>0,'span '+ref+' '+pos)
       if(ref!=='T')count.contexts++
       count.quotes++
      }
      for(const a of document.querySelectorAll('a[href^="#"]')){
       const [key,start]=a.hash.slice(1).split('-')
       check(cases[key]?.items.some(i=>i.event.focus[0]===+start),'invalid parent link')
      }
      for(const d of document.querySelectorAll('details'))d.open=true
      check(!/undefined|\[object Object\]|\bNaN\b/.test(document.querySelector('main').innerText),'unrendered value')
      check(document.documentElement.scrollWidth<=innerWidth+1,'overflow '+document.documentElement.scrollWidth)
      for(const e of document.querySelectorAll('button,dd,details,summary,.pane,section,mark,code')){
       const b=e.getBoundingClientRect()
       check(b.left>=-1&&b.right<=innerWidth+1,'clipped '+e.localName+' '+e.textContent.slice(0,12))
      }
     }
    }
    return {count,errors}
   })
   console.log(width,scheme,results)
   assert.deepEqual(errors,[])
   assert.deepEqual(results.errors,[])
   assert.equal(results.count.actions,151)
   assert.equal(results.count.layers,9)
   assert.equal(results.count.mode,3)
   assert.equal(results.count.controls,160)
   assert(results.count.quotes>1500&&results.count.contexts>0)
  }
  assert.deepEqual(out,[])
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})

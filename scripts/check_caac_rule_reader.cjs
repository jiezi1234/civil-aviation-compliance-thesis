// Standalone functional check. Requires Playwright and local Chrome, never uses a signed-in profile.
const {chromium}=require('playwright')
const {strict:assert}=require('node:assert')
const {pathToFileURL}=require('node:url')
const path=require('node:path')
const {readFileSync}=require('node:fs')
const dir=path.resolve(__dirname,'../docs/思路总结/知识图谱/附件')
const file=pathToFileURL(path.join(dir,'37-规则证据与边界核验.html')).href
const sheet=readFileSync(path.join(dir,'37-逐条语义核验记录.md'),'utf8')
const links=Array.from(sheet.matchAll(/\.\/37-规则证据与边界核验\.html#([a-z0-9_-]+)/ig),m=>m[1])

async function run(){
 const browser=await chromium.launch({channel:'chrome',headless:true})
 try{
  const page=await browser.newPage({viewport:{width:1060,height:840}})
  const errors=[]
  page.on('pageerror',e=>errors.push(String(e)))
  page.on('request',r=>{if(!r.url().startsWith('file:'))errors.push('Unexpected remote content')})
  await page.goto(file)
  const scenarios=await page.locator('#pick option').evaluateAll(opts=>opts.map(x=>x.value))
  assert.equal(scenarios.length,28)
  assert.deepEqual([...new Set(links)].sort(),scenarios.slice().sort())
  for(const key of scenarios){
   await page.locator('#pick').selectOption(key)
   await page.waitForFunction(k=>location.hash==='#'+k&&document.querySelector('#title').textContent===
     JSON.parse(document.querySelector('#raw').textContent).cases.find(c=>c.name===k).case,key,{timeout:3500})
   assert.ok(await page.locator('#body mark').count())
   assert.equal((await page.locator('#ref').getAttribute('href')).split('#').at(-1),key.split('-').slice(0,2).join('-'))
  }
  await page.locator('#next').click()
  await page.waitForFunction(()=>document.querySelector('#pick').selectedIndex===0)
  await page.locator('#back').click()
  await page.waitForFunction(()=>document.querySelector('#pick').selectedIndex===27)
  const counts=await page.evaluate(()=>{
   const payload=JSON.parse(document.getElementById('raw').textContent)
   const n={logic:0,local:0,boundary:0,unknown:0,wrongUnit:0,wrongWindow:0}
   function check(actual,expected){
    if(actual!==expected)throw Error('Mismatch '+actual+' vs '+expected)
   }
   function states(){
    return Array.from(document.querySelectorAll('#answer .outcome'),el=>['y','n','u'].indexOf(el.classList[1]))
   }
   payload.cases.forEach((x,i)=>{
    render(i)
    const groups=Array.from(document.querySelectorAll('.choices'),row=>Array.from(row.children))
    check(document.getElementById('body').textContent,payload.sources[x.sid].text)
    if(x.kind==='numeric'){
     if(!x.trials.length){check(states()[0],2);n.unknown++;return}
     x.trials.forEach((t,j)=>{
      groups[0][j].click()
      check(states()[0],t.met?0:1);n.boundary++
     })
     groups[0].at(-1).click();check(states()[0],2);n.unknown++
     groups[0][1].click()
     if(x.alternate){
      groups[1][1].click();check(states()[0],2);n.wrongUnit++
      groups[1][0].click()
     }
     if(x.period||x.anchor){groups.at(-1)[1].click();check(states()[0],2);n.wrongWindow++}
     return
    }
    for(let j=0;j<3**x.options.length;j++){
     let code=j
     for(let a=groups.length-1;a>=0;a--){
      let el=groups[a][code%3]
      if(el.getAttribute('aria-pressed')!=='true')el.click()
      code=Math.floor(code/3)
     }
     if(x.kind==='logic'){check(states()[0],Number(x.out[j]));n.logic++}
     else{check(states().join(','),x.out[j].join(','));n.local++}
    }
   })
   return n
  })
  assert.equal(counts.logic,3429)
  assert.equal(counts.local,9)
  assert.equal(counts.boundary,48)
  let layouts=0
  for(const width of [320,390,736,1060]){
   await page.setViewportSize({width,height:850})
   await page.emulateMedia({colorScheme:width===390?'dark':'light'})
   const bad=await page.evaluate(()=>{
    const errors=[]
    for(let i=0;i<document.querySelector('#pick').length;i++){
     render(i)
     if(document.documentElement.scrollWidth>innerWidth+1)errors.push([i,innerWidth])
     const btns=[...document.querySelectorAll('button')].map(e=>e.getBoundingClientRect())
     if(btns.some(r=>r.x<0||r.right>innerWidth+1||r.width<30))errors.push([i,'button'])
     if(!document.querySelector('#answer').textContent.trim())errors.push([i,'output'])
    }
    return errors
   })
   assert.deepEqual(bad,[])
   layouts+=scenarios.length
  }
  assert.deepEqual(errors,[])
  console.log(JSON.stringify({scenarios:scenarios.length,links:links.length,layouts,...counts}))
 }finally{await browser.close()}
}
run().catch(err=>{console.error(err);process.exitCode=1})

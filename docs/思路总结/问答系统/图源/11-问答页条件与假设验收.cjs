// Default mode renders a captured public case without a server. --live opens one new
// disposable session via the existing local tunnel and consumes model quota.
const path=require('node:path');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const root=path.resolve(__dirname,'../../../..');
const puppeteer=require(require.resolve('puppeteer-core',{paths:[__dirname,path.join(root,'.dev/notes-build')]}));
const live=process.argv.includes('--live');
const origin='http://127.0.0.1:18781';
const input=path.resolve(__dirname,'../附件/11-上下文承接');
const archive=name=>fs.readFileSync(path.join(input,name),'utf8');
const spec=JSON.parse(archive('transfer.json')).find(t=>t.key==='T15');
const log=archive('v5-transfer.jsonl').trim().split('\n').map(s=>JSON.parse(s));
const sample=log.find(t=>t.key===spec.key);
const web=path.join(root,'scripts','qa_dev','web');
const state={context:{},revision:0,history:[]};
function emulate(request,route){
 const json=(value,status=200)=>request.respond({status,contentType:'application/json',body:JSON.stringify(value)});
 if (route==='/health')return json(log[0].health);
 if (route==='/chat/examples')return json([]);
 if (route==='/sessions')return json({token:'offline-fixture',session:state},201);
 if (route==='/sessions/current')return json(state);
 if (route==='/sessions/turns'){
   const i=state.revision;
   const data=JSON.parse(request.postData());
   if(data.revision!==i || data.message!==spec.messages[i])return json({detail:'unexpected input'},409);
   const turn=sample.turns[i];
   state.revision++;
   const mapping={revision:state.revision,message:data.message};
   if(turn.runtime.tools)mapping.agent={...turn.runtime,release_id:log[0].health.release_id,elapsed_ms:turn.ms};
   if(spec.expected[i].comparison)mapping.comparison={};
   state.history.push({...turn,...mapping});
   state.context={topic:'query',root:turn.root,clarification:turn.clarification,refinements:turn.refinements,
                  facts:turn.facts,pending:[],refs:[]};
   return json({session:state,reply:turn});
 }
 const entry={'/chat':['index.html','text/html'],'/chat/main.js':['main.js','text/javascript'],
             '/chat/style.css':['style.css','text/css']}[route];
 if(entry)return request.respond({status:200,contentType:entry[1]+'; charset=utf-8',body:fs.readFileSync(path.join(web,entry[0]))});
 return request.respond({status:404,body:''});
}
async function run(){
 const browser=await puppeteer.launch({headless:true,executablePath:process.env.CHROME_PATH||
   'C:/Program Files/Google/Chrome/Application/chrome.exe',args:['--disable-background-networking','--disable-component-update']});
 const page=await browser.newPage();
 const issues=[];
 let testToken;
 try {
   page.on('pageerror',e=>issues.push(e.message));
   await page.setRequestInterception(true);
   page.on('request',req=>{
     const u=new URL(req.url());
     if(u.origin!==origin){issues.push('external request');return req.abort()}
     return live?req.continue():emulate(req,u.pathname);
   });
   await page.setViewport({width:1360,height:935});
   const start=page.waitForResponse(r=>r.url()===origin+'/sessions' && r.request().method()==='POST');
   await page.goto(origin+'/chat');
   const created=await start;
   assert.equal(created.status(),201);
   testToken=(await created.json()).token;
   assert.ok(testToken);
   const ready=()=>page.waitForSelector('#question:not(:disabled)',{timeout:30000});
   await ready();
   const text=selector=>page.$eval(selector,e=>e.innerText);
   assert.match(await text('#mode'),/DeepSeek/);
   for(const [i,message] of spec.messages.entries()){
     const posted=page.waitForResponse(r=>r.url()===origin+'/sessions/turns',{timeout:120000});
     if(i===1){
       const button=await page.evaluateHandle(label=>[...document.querySelectorAll('#quick button')].find(b=>b.textContent===label),message);
       assert.ok(button.asElement());await button.asElement().click();
     }else{
       await page.focus('#question');
       await page.keyboard.sendCharacter(message);
       await page.click('#send');
     }
     const res=await posted;
     assert.equal(res.status(),200);
     const {session,reply}=await res.json();
     assert.equal(session.revision,i+1);
     await page.waitForSelector('.turn:nth-child('+(i+1)+')',{timeout:7000});
     await ready();
     const step=spec.expected[i];
     if(i===0){
       assert.equal(reply.decision.reason,'missing_scope');
       assert.deepEqual([...reply.clarification.options].sort(),[...step.options].sort());
       assert.ok(!session.context.facts.domestic);
     }else{
       assert.equal(reply.action,step.route);
       assert.equal(session.context.root,spec.messages[0]);
       assert.deepEqual(session.context.refinements.map(t=>t.value),[step.value]);
       assert.equal(reply.citations[0].unit_id,step.source.unit_id);
       if(i===1)assert.match(await text('.turn:last-child .answer'),/本轮核对范围为“技能考核合格证”/);
       if(i===2){
         assert.match(await text('.turn:last-child .answer'),/假设比较/);
         await page.reload();await ready();
         assert.match(await text('.turn:last-child .answer'),/假设比较/);
         assert.match(await text('#scope'),/技能考核合格证/);
       }
     }
     for(const width of [1360,390]){
       await page.setViewport({width,height:890});
       assert.equal(await page.evaluate(()=>[document.documentElement,document.querySelector('#thread')]
         .some(e=>e.scrollWidth>e.clientWidth+1)),false);
     }
     await page.setViewport({width:1360,height:935});
   }
   assert.deepEqual(issues,[]);
   console.log(live?'Live isolated session verified':'Offline UI rendering verified','4 turns, choice, comparison, reload, source, both widths');
 }finally{
   try {
     if(live&&testToken){
       const res=await fetch(origin+'/sessions/current',{method:'DELETE',headers:{Authorization:'Bearer '+testToken}});
       assert.equal(res.status,204);
       console.log('Test session removed');
     }
   }finally{await browser.close()}
 }
}
run().catch(err=>{console.error(err);process.exitCode=1});

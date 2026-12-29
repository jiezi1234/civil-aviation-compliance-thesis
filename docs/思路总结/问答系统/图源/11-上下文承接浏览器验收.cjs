// Open the immutable export directly. Do not contact the Agent, external links or model APIs.
const path=require('node:path');
const assert=require('node:assert/strict');
const {pathToFileURL}=require('node:url');
const fs=require('node:fs');
const base=path.resolve(__dirname,'..');
const puppeteer=require(require.resolve('puppeteer-core',{paths:[__dirname,path.resolve(base,'../../../.dev/notes-build')]}));
const dir=path.join(base,'附件','11-上下文承接');
const file=pathToFileURL(path.join(dir,'逐题核对.html')).href;
const stats=JSON.parse(fs.readFileSync(path.join(dir,'metrics.json'),'utf8'));
const figures=process.argv.includes('--figures');
const shot=async (page,name)=>{
  if (figures) await page.screenshot({path:path.join(base,'图片',name+'.png')});
};
async function run(){
 const browser=await puppeteer.launch({headless:true,
   executablePath:process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
   args:['--disable-background-networking','--disable-component-update']});
 try {
   const page=await browser.newPage();
   const errors=[];
   page.on('pageerror',e=>errors.push(e.message));
   page.on('request',req=>{if (!req.url().startsWith('file:')&&!req.url().startsWith('data:')) errors.push('external request')});
   await page.setOfflineMode(true);
   const diagram='11-02-假设比较与状态保留';
   await page.setViewport({width:1260,height:650,deviceScaleFactor:1.5});
   await page.goto(pathToFileURL(path.join(__dirname,diagram+'.svg')).href);
   await page.evaluate(()=>document.fonts.ready);
   assert.equal(await page.$$eval('.state',ns=>ns.filter(n=>n.textContent==='技能考核合格证').length),3);
   await shot(page,diagram);
   await page.setViewport({width:1440,height:942});
   await page.goto(file);
   await page.evaluate(()=>document.fonts.ready);
   const count=()=>page.$$eval('#choices button',els=>els.length);
   const current=()=>page.$eval('[aria-current=true]',b=>b.dataset.id);
   const text=selector=>page.$eval(selector,b=>b.innerText);
   assert.equal(await count(),23);
   assert.equal(await current(),'C01');
   assert.ok(await page.evaluate(()=>parseFloat(getComputedStyle(document.querySelector('h1')).fontSize)>=
     1.25*parseFloat(getComputedStyle(document.querySelector('#detail h2')).fontSize)));
   assert.match(await text('#summaryline'),/99 轮/);
   await page.click('#next');assert.equal(await current(),'C02');
   await page.click('#prev');assert.equal(await current(),'C01');
   await page.click('#statsbtn');
   assert.match(await text('#overview'),/16 \/ 20/);
   await page.click('#statsbtn');
   await page.click('[data-id=C04]');
   assert.match(await text('#detail'),/执行工作任务/);
   assert.ok(await page.$('mark'));
   await shot(page,'11-01-两轮通行证问题核对');
   await page.click('#initial');
   assert.match(await text('.pane .badge'),/未通过/);
   await page.click('#latest');
   await page.select('#group','补充验证');assert.equal(await count(),4);
   await page.select('#reason','步骤混淆');assert.equal(await count(),2);
   await page.click('#reset');assert.equal(await count(),stats.total.sessions);
   await page.type('#search','T15');assert.equal(await count(),1);
   assert.equal(await current(),'T15');
   assert.match(await text('.pane'),/假设/);
   assert.equal(await page.$$eval('.turn',nodes=>nodes.length),4);
   await page.type('#search','xyz');assert.equal(await count(),0);
   await page.click('#all');assert.equal(await count(),56);
   await page.select('#set','passed');assert.equal(await count(),33);
   await page.select('#set','all');
   for(const [width,height] of [[1440,942],[1110,760],[1011,735],[901,740],[785,770],[390,844],[320,675]]){
    await page.setViewport({width,height});
    const broken=await page.evaluate(()=>{
      const issues=[];
      for(const b of document.querySelectorAll('#choices button')){
        b.click();
        for(const phase of ['initial','latest']){
          document.getElementById(phase).click();
          const detail=document.getElementById('detail');
          if(document.documentElement.scrollWidth>innerWidth || !detail.innerText.includes(b.dataset.id)
             || detail.querySelectorAll('.pane').length!==3 || !detail.querySelector('.source')
             || !detail.querySelector('#'+phase+'[aria-pressed=true]')) issues.push(b.dataset.id+' '+phase);
        }
      }
      return issues;
    });
    if(broken.length)errors.push([width,broken]);
   }
   await page.setViewport({width:390,height:844,isMobile:true,hasTouch:true});
   await page.reload();
   await page.click('#reopen');
   await page.click('[data-id=C05]');
   assert.equal(await current(),'C05');
   await page.setViewport({width:1400,height:920});
   await page.emulateMediaFeatures([{name:'prefers-color-scheme',value:'dark'}]);
   await page.goto(file+'#T15');await page.reload();
   assert.equal(await current(),'T15');
   assert.match(await text('#detail'),/技能考核合格证/);
   assert.deepEqual(errors,[]);
   console.log('56 sessions x 2 records x 7 widths, filters, source highlighting, dark mode, offline OK');
 } finally {await browser.close()}
}
run().catch(err=>{console.error(err);process.exitCode=1});

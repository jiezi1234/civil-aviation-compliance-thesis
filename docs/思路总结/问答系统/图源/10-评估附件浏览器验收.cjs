// Generate the two figures from the frozen local artifact. No server, model or network access.
const path = require('node:path');
const assert = require('node:assert/strict');
const url = require('node:url');
const fs = require('node:fs');
const base = path.resolve(__dirname, '..');
const puppeteer = require(require.resolve('puppeteer-core', {
  paths: [__dirname, path.resolve(base, '../../../.dev/notes-build')]
}));
const toURL = file => url.pathToFileURL(file).href;
const output = name => path.join(base, '图片', name+'.png');
const archive = path.join(base, '附件', '10-独立评估');
const source = path.join(archive, '逐题核对.html');
const figures = process.argv.includes('--figures');
const shot = async (page, name) => {
  if (figures) await page.screenshot({path:output(name)});
};

async function verify() {
  const browser = await puppeteer.launch({
    headless:true,
    executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    args:['--disable-background-networking','--disable-component-update']
  });
  try {
    const page = await browser.newPage();
    const issues = [];
    page.on('pageerror', e => issues.push(e.message));
    page.on('request', r => {
      if (!r.url().startsWith('file:') && !r.url().startsWith('data:')) issues.push('external request');
    });
    await page.setOfflineMode(true);
    const figure = '10-01-业务条件两种问法对照';
    await page.setViewport({width:1260, height:734, deviceScaleFactor:1.5});
    await page.goto(toURL(path.join(__dirname, figure+'.svg')));
    const metrics = JSON.parse(fs.readFileSync(path.join(archive,'metrics.json'),'utf8'));
    const numbers = await page.$$eval('.num', els => els.map(e=>e.textContent));
    assert.deepEqual(numbers, ['hits','read','correct'].flatMap(name =>
      ['followup_retrieval','controls_retrieval'].map(group=>{
        const x = metrics[group][name];
        const m = name==='hits' ? x.full5 : x;
        return m.n+' / '+m.total;
      })));
    await page.evaluate(()=>document.fonts.ready);
    await shot(page,figure);
    await page.setViewport({width:1440,height:965,deviceScaleFactor:1});
    await page.goto(toURL(source));
    await page.evaluate(()=>document.fonts.ready);
    const count = async () => page.$$eval('#choices button', a => a.length);
    const select = async (name,value) => page.select('#'+name,value);
    const chosen = async () => page.$eval('#choices button[aria-current]',b=>b.dataset.id);
    assert.equal(await count(),30);
    assert.equal(await chosen(),'C01');
    await page.click('button[data-step="1"]');
    assert.equal(await chosen(),'C02');
    await page.click('button[data-step="-1"]');
    await page.click('button[data-target="S01"]');
    assert.equal(await chosen(),'S01');
    await page.click('button[data-target="C01"]');
    assert.equal(await chosen(),'C01');
    await page.click('#statsbtn');
    assert.equal(await page.$eval('#overview',s=>s.hidden),false);
    await page.click('#reset');
    assert.equal(await count(),120);
    await select('group','G');
    assert.equal(await count(),8);
    await select('reason','跨条追溯');
    assert.equal(await count(),4);
    await page.type('#search','zzz');
    assert.equal(await count(),0);
    await page.click('[data-clear]');
    assert.equal(await count(),120);
    await select('set','failed');
    await select('reason','引文不支持所问');
    assert.equal(await count(),2);
    await page.click('#statsbtn');
    await page.click('[data-id=C14]');
    assert.equal(await chosen(),'C14');
    assert.equal(await page.$$eval('#detail .reason',a=>a.length),2);
    await page.evaluate(()=>scrollTo(0,0));
    await shot(page,'10-02-听证期限逐题核对');
    await page.click('button[data-target="S14"]');
    assert.equal(await chosen(),'S14');
    await page.click('#reset');
    await page.type('#search','C14');
    assert.equal(await count(),1);
    await page.click('#reset');
    for (const [v,n] of [['passed',90],['controls',14],['repeats',16],['all',150]]) {
      await select('set',v);
      assert.equal(await count(),n);
    }
    for (const [width,height] of [[1440,920],[1100,790],[1012,700],[900,700],[390,844],[320,680]]) {
      await page.setViewport({width,height});
      const broken = await page.evaluate(() => {
        const errors = [];
        for (const b of document.querySelectorAll('#choices button')) {
          b.click();
          const d = document.querySelector('#detail');
          if (document.documentElement.scrollWidth > innerWidth || !d.innerText.includes(b.dataset.id)
              || !d.querySelector('h2') || d.querySelectorAll('.pane').length!==3) errors.push(b.dataset.id);
        }
        return errors;
      });
      if (broken.length) issues.push([width,broken]);
    }
    await page.setViewport({width:390,height:844,isMobile:true,hasTouch:true});
    await page.reload();
    await page.click('#reopen');
    await page.click('[data-id=C03]');
    assert.equal(await chosen(),'C03');
    await page.setViewport({width:1360,height:850});
    await page.emulateMediaFeatures([{name:'prefers-color-scheme',value:'dark'}]);
    await page.goto(toURL(source)+'#N43');
    await page.reload();
    assert.equal(await chosen(),'N43');
    assert.deepEqual(issues,[]);
    console.log('150 records x 6 widths, filters, links, chart, local-only mode OK');
  } finally {
    await browser.close();
  }
}

verify().catch(e=>{console.error(e);process.exitCode=1;});

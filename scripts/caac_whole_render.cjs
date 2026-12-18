/* Render SVG at 1.5× with local Chrome. Verify text overlap and containment before replacing PNGs. */
const {chromium}=require('playwright')
const fs=require('node:fs')
const path=require('node:path')
const {pathToFileURL}=require('node:url')
const assert=require('node:assert/strict')

async function run(){
 const root=path.resolve(__dirname,'../docs/思路总结/知识图谱')
 const src=path.join(root,'图源'),dst=path.join(root,'图片')
 const files=fs.readdirSync(src).filter(s=>/^(?:38|39|40)-01-.*\.svg$/.test(s)).sort()
 assert.equal(files.length,3)
 const browser=await chromium.launch({headless:true,channel:process.env.CAAC_BROWSER||'chrome'})
 const compiled=[]
 try{
  const page=await browser.newPage({viewport:{width:1150,height:694},deviceScaleFactor:1.5})
  await page.route(/^https?:/,r=>r.abort())
  for(const file of files){
   await page.goto(pathToFileURL(path.join(src,file)).href)
   const check=await page.evaluate(async()=>{
    await document.fonts.ready
    const boxes=Array.from(document.querySelectorAll('text'),e=>{
     const b=e.getBBox()
     return {x:b.x,y:b.y,w:b.width,h:b.height,t:e.textContent}
    })
    const problems=boxes.filter((u,i)=>!u.w||!u.h||u.x<0||u.x+u.w>1150||u.y<0||u.y+u.h>694||
      boxes.slice(0,i).some(v=>v.x+v.w>u.x&&v.x<u.x+u.w&&v.y+v.h>u.y+2&&v.y<u.y+u.h-2))
    return {count:boxes.length,problems}
   })
   assert(check.count>10)
   assert.deepEqual(check.problems,[])
   const raster=await page.screenshot({type:'png'})
   assert.equal(raster.readUInt32BE(16),1725)
   assert.equal(raster.readUInt32BE(20),1041)
   compiled.push([path.join(dst,file.slice(0,-3)+'png'),raster])
   console.log(file,check.count,'labels')
  }
 }finally{await browser.close()}
 for(const [p,raster] of compiled){
  if(process.argv.includes('--check'))assert(raster.equals(fs.readFileSync(p)),path.basename(p))
  else fs.writeFileSync(p,raster)
 }
}
run().catch(e=>{console.error(e);process.exitCode=1})

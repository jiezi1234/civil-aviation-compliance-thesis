const {chromium}=require('playwright'), fs=require('fs'), path=require('path'),{pathToFileURL}=require('url')
;(async()=>{
const b=await chromium.launch({channel:'chrome',headless:true})
try{
const write=process.argv.includes('--write')
const d=path.resolve('docs/思路总结/知识图谱')
let a=await b.newPage({viewport:{width:1150,height:694},deviceScaleFactor:1.5})
let files=fs.readdirSync(path.join(d,'图源')).filter(x=>/^4[123]-01.*\.svg$/.test(x))
if(files.length!==3)throw Error("Expected three figures")
for(let f of files){
await a.goto(pathToFileURL(path.join(d,'图源',f)).href)
let issues=await a.evaluate(async()=>{
 await document.fonts.ready
 let boxes=[...document.querySelectorAll('text')].map(x=>{let b=x.getBBox();return {x:b.x,y:b.y,w:b.width,h:b.height,t:x.textContent}})
 return boxes.filter((u,i)=>u.x<0||u.x+u.w>1150||u.y<0||u.y+u.h>694||boxes.slice(0,i).some(v=>v.x+v.w>u.x&&v.x<u.x+u.w&&v.y+v.h>u.y+2&&v.y<u.y+u.h-2))
})
console.log(f,issues)
if(issues.length)throw Error("overlapping text")
const file=path.join(d,'图片',f.slice(0,-3)+'png')
const png=await a.screenshot()
if (write)fs.writeFileSync(file,png)
else if(!fs.readFileSync(file).equals(png))throw Error("Rendered figure differs from saved PNG: "+file)
}
}finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})

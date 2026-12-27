const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
const src=fs.readFileSync('community-portal/forms.js','utf8')
const dom={},ctx={URL,data:require('../community-portal/data.json'),$:key=>dom[key]??={replaceChildren(){},append(){}},document:{createElement:()=>({setAttribute(){}})},types:['bug','pkg','code','hw'],preview:(text,n,html)=>ctx.result={text,html},esc:s=>s.replaceAll('<','&lt;')}
vm.runInNewContext(src+'\nthis.defs=forms',ctx)
const url=ctx.urlOK
assert(url('https://github.com/ProjectKIKI/KIKI-OS/pull/12','pull'))
assert(url('https://github.com/a/b/issues/1#x','issues'))
for(const s of ['https:///example.org','https://user@example.org','https://@example.org','bad'])assert(!url(s))
assert(!url('https://github.com:9000/x/y/pull/1','pull'))
function setup(n){
 const form={dataset:{type:n}},els=ctx.defs[n].flatMap(a=>a.slice(1)).map((f,i)=>dom['#f'+i]={type:({check:'checkbox',file:'file'})[f.kind]||'text',files:[],value:'',required:f.required,dataset:{},setAttribute(){},focus(){}})
 ctx.initForm(form)
 function submit(ok){
  ctx.result=null
  form.onsubmit({preventDefault(){}})
  assert.equal(!!ctx.result,ok,'type '+n+' '+dom['#errors'].textContent)
 }
 return {els,form,submit}
}
for(let n=0;n<4;n++){
 let {els,submit,form}=setup(n)
 submit(false)
 els.forEach(e=>{if(e.required)e.value='test'})
 if(n===0){
  els[8].value='1.\n2.';submit(false)
  els[8].value='1. start\n2. end'
  els[11].files=[{name:'bad.exe',size:12}];submit(false)
  els[11].files=[{name:'test.log',size:10485761}];submit(false)
  els[11].files=[{name:'test.log',size:1024}]
  els[0].value='<sample>'
 }
 if(n===1){
  els[4].value='https://example.org'
  els[1].value='NetworkManager';els[8].value='networkmanager';submit(false)
  els[8].value='dbus';dom['.add'].onclick();els[8].value='DBUS';submit(false)
  els[8].value='';els[1].value='Dbus';submit(false);els[1].value='NetworkManager'
 }
 if(n===2){
  els[9].value='있음';submit(false);els[10].value='impact'
  els[5].value='https://github.com/x/y/issues/1';submit(false);els[5].value='https://github.com/x/y/pull/1'
 }
 if(n===3){els[7].value='-1';submit(false);els[7].value='16'}
 submit(true)
 if(n===0){assert(ctx.result.html.includes('&lt;sample>'));assert(ctx.result.text.includes('1. start\n2. end'))}
 setup(n).submit(true)
 console.log(ctx.types[n],'OK')
}

async function exportTest(){
 const app=fs.readFileSync('community-portal/app.js','utf8')
 let saved,downloaded,selected=false
 const box={pop(){},types:ctx.types,$:ctx.$,navigator:{},Blob,URL:{createObjectURL(b){saved=b;return 'blob:test'},revokeObjectURL(){}},setTimeout:f=>f(),document:{createElement:()=>({setAttribute(){},focus(){},select(){selected=true},click(){downloaded=this.download}})}}
 dom['article .review']={replaceChildren(el){this.raw=el}}
 vm.runInNewContext(app.slice(app.indexOf('function preview('),app.indexOf('function render(')),box)
 const expected='# 로컬 초안\n\n한글 & <test>'
 box.preview(expected,1,'')
 await dom['#copy'].onclick()
 assert(selected);assert.equal(dom['article .review'].raw.value,expected)
 dom['#save'].onclick()
 assert.equal(downloaded,'kiki-package.md')
 assert.equal(await saved.text(),expected)
 console.log('clipboard fallback and export OK')
}
exportTest().catch(e=>{console.error(e);process.exitCode=1})

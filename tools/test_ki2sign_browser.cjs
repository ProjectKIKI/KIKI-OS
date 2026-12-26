const fs=require('node:fs');
const {spawn}=require('node:child_process');
const {setTimeout:sleep}=require('node:timers/promises');
const assert=require('node:assert/strict');
const data=JSON.parse(fs.readFileSync(0,'utf8'));
const profile=data.root+'/browser-profile';
const edge=spawn(data.edge,['--headless=new','--disable-gpu','--no-first-run','--no-default-browser-check',
  '--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],{stdio:'ignore',windowsHide:true});
(async()=>{
 try{
  for(let i=0;i<100&&!fs.existsSync(profile+'/DevToolsActivePort');i++)await sleep(100);
  const port=fs.readFileSync(profile+'/DevToolsActivePort','utf8').split(/\s+/)[0];
  const tabs=await fetch('http://127.0.0.1:'+port+'/json/list').then(r=>r.json());
  const tab=tabs.find(x=>x.type==='page' && x.url==='about:blank');
  const ws=new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject});
  let id=0;
  const pending=new Map();
  ws.onmessage=event=>{const msg=JSON.parse(event.data);if(pending.has(msg.id)){const [ok,fail]=pending.get(msg.id);pending.delete(msg.id);msg.error?fail(msg.error):ok(msg.result)}};
  function cdp(method,params={}){return new Promise((ok,fail)=>{pending.set(++id,[ok,fail]);ws.send(JSON.stringify({id,method,params}))})}
  async function evaluate(expression){const x=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(x.exceptionDetails)throw Error(x.exceptionDetails.text);return x.result.value}
  async function until(expression){for(let i=0;i<100;i++){if(await evaluate(expression))return;await sleep(45)}throw Error('Timed out: '+expression+' | '+await evaluate('location.href+String.fromCharCode(32)+document.body.innerText.slice(0,500)'))}
  await cdp('Network.enable');
  await cdp('Network.setCookie',{url:data.url,name:data.cookie,value:data.token,httpOnly:true});
  await cdp('Page.navigate',{url:data.url+'/release-signing'});
  const section='document.getElementById('+JSON.stringify('artifact-'+data.rid)+')';
  await until(section+'?.innerText.includes("서명 대기")');
  const bundle=await evaluate('fetch('+section+'.querySelector("a").href).then(r=>r.ok&&r.json()).then(x=>x.schema)');
  assert.equal(bundle,'kiki-artifact-signing-bundle-v1');
  for(const width of [1280,390]){
   await cdp('Emulation.setDeviceMetricsOverride',{width,height:850,deviceScaleFactor:1,mobile:false});
   assert(await evaluate(section+'.querySelector("textarea").getBoundingClientRect().width > 0'));
  }
  await evaluate(section+'.querySelector("textarea").value='+JSON.stringify(data.result));
  await evaluate(section+'.querySelector("button").click()');
  await until(section+'?.innerText.includes("검증 완료")');
  await evaluate(section+'.querySelector("[name=confirm]").click()');
  await evaluate(section+'.querySelector("button").click()');
  await until(section+'?.innerText.includes("승인 완료")');
  const screenshot=await cdp('Page.captureScreenshot',{format:'png'});
  fs.writeFileSync(data.evidence,Buffer.from(screenshot.data,'base64'));
  console.log('PASS Edge: bundle, form submission, signature verification and approval at desktop/mobile widths');
  ws.close();
 }finally{
  edge.kill();
 }
})().catch(e=>{console.error(e);process.exitCode=1});
setTimeout(()=>{edge.kill();process.exit(2)},35000).unref();


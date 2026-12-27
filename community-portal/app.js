const $=s=>document.querySelector(s),main=$('main'),dialog=$('dialog'),repo='https://github.com/ProjectKIKI/KIKI-OS'
const icons={arrow:'M9 5l7 7-7 7',down:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',box:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10M7 5l9 5',pc:'M2 4h20v13H2zM12 17v4m-5 0h10',term:'M2 4h20v16H2zM6 9l3 3-3 3m6 0h5',check:'M5 12l5 5L20 6',shield:'M12 2l9 4v6q-1 6-9 10-8-4-9-10V6zM8 12l3 3 5-6',bug:'M7 10h10v6a5 5 0 01-10 0ZM9 10V7a3 3 0 016 0v3M3 7l4 5m10 0 4-5M3 15h4m10 0h4M4 21l4-3m8 0 4 3M9 5 7 2m8 3 2-3',code:'M7 6l-6 6 6 6m10-12 6 6-6 6M14 3l-4 18',disc:'M22 12a10 10 0 11-20 0 10 10 0 1120 0M15 12a3 3 0 11-6 0 3 3 0 116 0M6 11q1-4 5-5m7 7q-1 4-5 5',plus:'M12 5v14M5 12h14'}
const icon=k=>'<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[k]+'"/></svg>',tile=(k,c='')=>'<span class="tile '+c+'">'+icon(k)+'</span>',esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
function art(){
let out='<div class="art" aria-hidden="true"><svg viewBox="0 0 690 300" preserveAspectRatio="xMidYMax slice"><defs><g id="cloud" fill="white"><path d="M0 40h11V29h15V15h15V5h34v10h13v14h22v11h12v9H0z"/><path fill="#d8eaff" d="M10 49h102v6H10z"/></g><g id="tree"><path d="M-4 0v-20h8V0" fill="#253e85"/><path d="M-20-12v-10h6v-12h5v-12h6v-13h6v13h6v12h5v12h6v10z" fill="currentColor"/></g></defs>'
for(let [x,y,k] of [[78,62,.7],[230,16,.48],[570,34,1.25],[484,92,.45],[204,120,.94]])out+='<use href="#cloud" transform="translate('+x+' '+y+') scale('+k+')"/>'
for(let [y,c,phase] of [[177,'#91baff',2],[211,'#6295ef',4],[247,'#436fd6',1],[296,'#2549a6',3]]){
 for(let x=0;x<690;x+=9){
 let h=9*Math.round((y+25*Math.sin(x/58+phase)+14*Math.cos(x/26+phase)+5*Math.sin(x/7)-Math.max(0,x-500)*.3)/9)
 out+='<path fill="'+c+'" d="M'+x+' '+h+'h10v210H'+x+'z"/>'
 if(x%36===0&&y>200)out+='<use href="#tree" color="'+c+'" transform="translate('+x+' '+(h+8)+') scale('+(y===296?1.3:.65)+')"/>'
 }}
out+='<g transform="translate(389 215)"><path d="M-134 0v27L0 78l134-51V0" fill="#172e79"/><path d="M0 78V27l134-27v27" fill="#3151cd"/><path d="M-134 0L0-48 134 0 0 51Z" fill="#e5f3ff" stroke="#fff" stroke-width="5"/><path d="M-133 13L0 64l133-51" fill="none" stroke="#55caff" stroke-width="4"/><ellipse rx="80" ry="20" fill="#b2caf8"/><image href="kiki.svg" x="-80" y="-158" width="155" height="165" transform="rotate(-7)"/></g>'
for(let [x,y,k] of [[268,92,1.4],[526,143,1.2],[485,44,.8],[213,193,.65],[573,100,.6]])out+='<path transform="translate('+x+' '+y+') scale('+k+')" d="M-3-13h6v9h8v7H3v10h-6V3h-8v-7h8Z" fill="#ffcf39" stroke="#fff" stroke-width="2"/>'
return out+'</svg></div>'}
let data,page,offset=0
const menus={home:'개요',builds:'빌드 현황',packages:'패키지',release:'릴리즈',community:'커뮤니티',contribute:'기여하기'},types=['오류 신고','패키지 요청','코드 및 문서 기여','하드웨어 호환성 제보']
function pop(title,html){$('article').innerHTML='<h2>'+title+'</h2>'+html;dialog.showModal()}
const ext=(name,url)=>'<a class="btn primary" target="_blank" rel="noopener noreferrer" href="'+url+'">'+name+' ↗</a>'
const title=(t,d)=>'<h1>'+t+'</h1><p class="subtitle">'+d+'</p>'
function download(){pop('공식 ISO 다운로드','<p>GitHub Releases에서 공개된 매체와 체크섬을 확인하세요. 아래 두 릴리즈의 배포 범위가 다릅니다.</p><div class="buttons">'+ext('OS 기본 매체 v1.3.0',repo+'/releases/tag/v1.3.0')+ext('인스톨러 v1.3.1',repo+'/releases/tag/v1.3.1-installer-416e632')+'</div><p class="muted">평가용 ISO는 다운로드 대상에서 제외했습니다.</p>')}
function builds(){return '<section class="panel"><div class="head"><h2>최근 빌드</h2>'+(page==='home'?'<a class="link" href="#builds">전체 보기 '+icon('arrow')+'</a>':'<small>2026.12.21</small>')+'</div>'+data.builds.map((b,i)=>'<button class="row" onclick="report('+i+')">'+tile(i?'pc':'term',i?'purple':'')+'<span class="grow"><b>KIKI OS '+b.name+'<span class="badge">ISO</span></b><small>1.3-eval32 · x86_64 · '+b.count+'개 패키지</small></span><span class="pill">'+icon('check')+' 검증 통과</span>'+icon('arrow')+'</button>').join('')+'<p class="subtle">평가용 빌드 · 설치 및 업데이트 검증 결과입니다.</p></section>'}
function report(i){let b=data.builds[i];pop(b.name+' · 검증 보고서','<p>2026.12.21 · OpenStack · UEFI · x86_64</p><p>자동 설치 및 SSH 접속 통과<br>firewalld 12 → 13 업데이트 적용 확인</p><h3>OpenSCAP</h3>'+b.scans.map((n,j)=>'<div class="row">'+['첫 부팅','재부팅','업데이트 적용 후'][j]+'<b class="tail">'+n+'/9 통과</b></div>').join('')+'<p>ISO SHA-256</p><code>'+b.sha+'</code><p class="muted">전체 OS 버전 전환과 사용자 로그인은 시험 범위에서 제외했습니다.</p>')}
function home(){return '<section class="hero">'+art()+'<span class="tag"><i class="dot"></i> 최신 안정 버전</span><h1>KIKI OS 1.3 LTS</h1><p>빌드부터 검증까지, KIKI OS의 개발 과정을 확인하세요.</p><div class="buttons"><button class="btn primary" onclick="download()">'+icon('down')+' ISO 다운로드</button><a class="btn" href="#release">릴리즈 노트 '+icon('arrow')+'</a></div></section><section class="panel stats">'+[['packages','box','','안정 패키지',data.packages.length],['builds','disc','purple','검증한 ISO','2종'],['builds','shield','green','OpenSCAP 통과','54 / 54']].map(([p,k,c,t,v])=>'<a href="#'+p+'">'+tile(k,c)+'<div><small>'+t+'</small><strong>'+v+'</strong></div>'+icon('arrow')+'</a>').join('')+'</section><div class="grid">'+builds()+'<section class="panel"><div class="head"><h2>커뮤니티 기여</h2><a class="link" href="#contribute">안내 '+icon('arrow')+'</a></div>'+types.map((t,i)=>'<a class="row" href="#contribute/'+i+'">'+tile(['bug','plus','code','pc'][i],['orange','green','purple',''][i])+'<b class="grow">'+t+'</b>'+icon('arrow')+'</a>').join('')+'</section></div>'}

function list(reset=true){
 if(reset)offset=0
 let q=$('#q').value.toLowerCase().trim(),arr=data.packages.map((p,i)=>({...p,i})).filter(p=>[p.name,p.summary,p.license,p.version].join(' ').toLowerCase().includes(q))
 $('.list').innerHTML='<small>'+arr.length+'개 검색 결과</small>'+arr.slice(offset,offset+15).map(p=>'<button class="row" onclick="pkg('+p.i+')">'+tile('box')+'<span class="grow"><b>'+esc(p.name)+'</b><small>'+esc(p.summary)+'</small></span><span>'+esc(p.version)+'-'+esc(p.release)+'</span>'+icon('arrow')+'</button>').join('')+'<div class="buttons">'+(offset?'<button class="btn" onclick="move(-15)">이전</button>':'')+(offset+15<arr.length?'<button class="btn" onclick="move(15)">다음 15개</button>':'')+(arr.length?'':'검색어를 바꿔 보세요.')+'</div>'
}
function move(n){offset+=n;list(false);scrollTo(0,0)}
function pkg(i){let p=data.packages[i];pop(esc(p.name),'<p>'+esc(p.summary)+'</p><p>버전 '+esc(p.version)+'-'+esc(p.release)+' · '+(p.size/1048576).toFixed(2)+' MiB</p><p>라이선스 '+esc(p.license)+'</p>SHA-256<code>'+esc(p.sha256)+'</code><div class="buttons"><a class="btn" href="#contribute/0">오류 신고</a></div>')}
function preview(text,n,html){
 pop(types[n]+' 초안','<div class="review">'+html+'</div><div class="buttons"><button class="btn primary" id="copy">복사</button><button class="btn" id="save">.md 저장</button><button class="btn" onclick="dialog.close()">수정</button></div>')

 if(typeof community!=='undefined')community.attach(n)
 const copy=$('#copy'),review=$('article .review')
 copy.onclick=async()=>{
  try{
   await navigator.clipboard.writeText(text)
   copy.textContent='복사 완료'
  }catch{
   const raw=document.createElement('textarea')
   raw.readOnly=true
   raw.value=text
   raw.setAttribute('aria-label','복사용 Markdown 원문')
   review.replaceChildren(raw)
   raw.focus()
   raw.select()
   copy.textContent='선택한 원문을 직접 복사하세요'
  }
 }
 $('#save').onclick=()=>{let a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type:'text/markdown'}));a.download='kiki-'+['bug','package','contribution','hardware'][n]+'.md';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}
}
function render(){
 dialog.close()
 let [key,id]=location.hash.slice(1).split('/')
 page=['board','requests'].includes(key)?'community':Object.hasOwn(menus,key)?key:'home'
 $('nav').innerHTML=Object.entries(menus).map(([k,v])=>'<a href="#'+k+'" '+(page===k?'class="on" aria-current="page"':'')+'>'+v+'</a>').join('')
 if(page==='community'){try{community.mount(key,id)}catch(e){console.error(e);main.innerHTML='<p>커뮤니티 기록을 읽지 못했습니다. 브라우저 저장소를 확인하세요.</p>'}scrollTo(0,0);return}
 main.innerHTML=page==='home'?home():page==='builds'?title('빌드 현황','두 평가용 ISO의 실제 설치와 부팅 단계별 검증 기록입니다.')+builds():page==='packages'?title('패키지 탐색기','v1.3 안정 저장소 · 2026.12.21에 확인한 인덱스')+'<section class="panel"><input type="search" id="q" aria-label="패키지 검색" placeholder="이름, 버전, 설명 또는 라이선스 검색"><div class="list"></div></section>':page==='release'?title('릴리즈 노트','KIKI OS 1.3 LTS · 2026.11.25부터 2028.11.25까지 지원')+'<section class="panel"><h2>공식 배포 매체</h2><div class="row">'+tile('disc')+'<div class="grow"><b>v1.3.0 · OS 기본 매체</b>기본 운영체제 설치용 이미지</div>'+ext('GitHub',repo+'/releases/tag/v1.3.0')+'</div><div class="row">'+tile('pc','purple')+'<div class="grow"><b>v1.3.1 · 인스톨러</b>설치 프로그램 릴리즈</div>'+ext('GitHub',repo+'/releases/tag/v1.3.1-installer-416e632')+'</div></section><section class="panel section"><h2>안정 저장소의 주요 패키지</h2>'+data.packages.filter(p=>['ki2ctl','base-files','firewalld','kiki-minimal-security'].includes(p.name)).map(p=>'<button class="row" onclick="pkg('+data.packages.indexOf(p)+')">'+esc(p.name)+'<b class="tail">'+esc(p.version)+'-'+esc(p.release)+'</b>'+icon('arrow')+'</button>').join('')+'</section>':contribute(/^[0-3]$/.test(id)?Number(id):0)
 if(page==='packages'){$('#q').oninput=()=>list();list()}
 if($('form'))initForm($('form'))
 scrollTo(0,0)
}
fetch('data.json').then(r=>r.json()).then(async x=>{data=x;await community.sync();render();window.onhashchange=async()=>{try{await community.sync();render()}catch{main.textContent='서버에 연결할 수 없습니다.'}}}).catch(()=>main.textContent='자료를 불러올 수 없습니다. 로컬 서버를 확인하세요.')

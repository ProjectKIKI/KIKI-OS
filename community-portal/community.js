// Browser-local community preview. No network writes.
const community = (() => {
 const key='kiki.community.v2'
 const groups=['공지사항','자유게시판','질문과 답변','사용 팁','기능 제안']
 const codes=['BUG','PKG','CON','HCL']
 const flow={
  '접수':['검토 중','중복 요청'], '검토 중':['추가 정보 요청','채택','반려','중복 요청'],
  '추가 정보 요청':['검토 중'], '채택':['개발 진행','시험 빌드','해결 완료'],
  '개발 진행':['시험 빌드','해결 완료'], '시험 빌드':['자동 검증','개발 진행'],
  '자동 검증':['릴리즈 반영','개발 진행'], '릴리즈 반영':['해결 완료'],
  '반려':[], '중복 요청':[], '해결 완료':[]
 }
 const samples=[
  [0,'커뮤니티 이용 안내','설치 질문은 질문과 답변에, 재현 가능한 오류는 기여하기에 남겨 주세요. 개인정보와 인증 정보는 삭제해 주세요.'],
  [2,'Minimal 설치 후 네트워크는 어떻게 확인하나요?','가상 머신에서 유선 연결 상태를 확인하고 싶습니다.'],
  [3,'ISO를 설치하기 전에 SHA-256 확인하기','다운로드한 파일의 SHA-256을 계산하고 공식 릴리즈에 게시된 값과 비교하세요.'],
  [1,'KIKI OS를 어떤 환경에서 사용하시나요?','데스크톱과 홈 서버에서 사용한 경험을 나눠 주세요.'],
  [4,'패키지 탐색기에 즐겨찾기 추가','자주 찾는 패키지를 모아 볼 수 있으면 좋겠습니다.']
 ].map(([group,title,body],i)=>({id:'POST-00000'+(i+1),group,title,body,sample:true,comments:[],date:'2026-12-21T09:00:00+09:00'}))
 const examples=['설치 화면 배율 설정이 유지되지 않아요','패키지 요청 · ripgrep','설치 가이드에 UEFI 설정 예시 추가','가상 머신 · virtio 장치 확인'].map((title,i)=>({
  id:codes[i]+'-000001',type:i,title,sample:true,comments:[],date:samples[0].date,
  rows:[['예시 내용',['재부팅 후 화면 배율이 초기화됩니다.','소스 코드 검색을 위해 요청합니다.','펌웨어 설정 화면을 설명하는 문서 기여입니다.','저장장치와 네트워크가 정상 동작합니다.'][i]]],
  history:['접수','검토 중','채택','해결 완료'].slice(0,[2,1,3,4][i]).map((status,j)=>({status,note:['요청 등록','내용 확인 중','제안 채택','검토 완료'][j],date:'2026-12-21T'+(10+j)+':00:00+09:00'}))
 }))
 const attr=value=>esc(value).replaceAll('"','&quot;')
 const online=document.documentElement.hasAttribute('data-community')
 let session={items:[],users:[],jobs:[],notifications:[],audit:[]}
 const admin=()=>session.role==='admin'
 const canWrite=()=>!online||['admin','operator'].includes(session.role)
 const roles={admin:'관리자',operator:'기여자',viewer:'조회자'}
 const owner=r=>r.sample?' · 예시':!online||r.owner===session.name?' · 내 글':' · '+esc(r.owner)
 async function api(path,data){
  const res=await fetch('/api/'+path,data?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':session.csrf||''},body:JSON.stringify(data)}:{cache:'no-store'})
  const value=await res.json()
  if(!res.ok)throw Error(value.error||'처리할 수 없습니다.')
  return value
 }
 async function sync(){if(online)session=await api('community')}
 function accountBar(){
  if(!online)return notice
  return '<div class="identity"><small>'+(session.demo.length?'로컬 데모':'로컬 서버')+' · '+(session.name?esc(session.name)+' / '+(session.mfa_required?'관리자 OTP 등록 필요':roles[session.role]):'방문자')+'</small>'+
   (admin()?'<a class="link" href="#requests">요청 관리</a><button class="btn" id="accounts">권한 관리</button>':'')+
   (session.name?'<button class="btn" id="notifications">알림 '+session.notifications.filter(n=>!n[2]).length+'</button><button class="btn" id="security">계정 보안</button>':'')+'<button class="btn" id="auth">'+(session.name?'로그아웃':'로그인')+'</button><small role="alert"></small></div>'
 }
 async function send(button,path,data,done){
  if(button.disabled)return
  button.disabled=true
  try{
   const result=await api(path,data)
   if(['login','setup','logout','demo','change-password'].includes(path))drafts.clear()
   if(path==='logout'&&result.end_session){location.assign(result.end_session);return true}
   dialog.close()
   main.innerHTML='<p>불러오는 중…</p>'
   await sync()
   if(done)done(result)
   else {render();if(session.mfa_required)security()}
   return true
  }catch(error){
   button.disabled=false
   const alert=button.parentElement.querySelector('[role=alert]')
   if(button.isConnected&&alert)alert.textContent=error.message
   else main.textContent='처리 결과를 확인하려면 새로고침하세요.'
  }
 }
 function login(message=''){
  const demo=session.demo.length
  pop(session.setup?'관리자 초기 설정':'커뮤니티 로그인',demo?
   '<p>임시 데이터로 권한별 기능을 확인하세요. 실제 빌드 계정과 연결되지 않습니다.</p><div class="buttons">'+session.demo.map((name,i)=>'<button class="btn" data-demo="'+esc(name)+'">'+['관리자 체험','기여자 체험','조회자 체험'][i]+'</button>').join('')+'<small role="alert"></small></div>':
   '<div class="credentials">'+(session.setup?'<label>초기 설정 코드<input id="setupCode" type="password"></label>':'')+'<label>계정<input id="username" autocomplete="username"></label><label>비밀번호<input type="password" id="password"></label><label>OTP<input id="otp" inputmode="numeric"></label>'+action(session.setup?'관리자 등록':'로그인','signIn')+'</div>')
  $('article').insertAdjacentHTML('beforeend','<div class="buttons"><button class="btn" id="signup">회원가입</button><button class="btn" id="recover">계정 복구</button></div>')
  if(document.documentElement.hasAttribute('data-oidc')&&!session.setup)$('article').insertAdjacentHTML('beforeend','<a class="btn" href="/sso/login">SSO 로그인</a>')
  if(message){const notice=document.createElement('p');notice.setAttribute('role','status');notice.textContent=message;$('article h2').after(notice)}
  $('#signup').onclick=()=>identity('signup');$('#recover').onclick=()=>identity('recovery')
  for(const b of document.querySelectorAll('[data-demo]'))b.onclick=()=>send(b,'demo',{name:b.dataset.demo})
  if($('#signIn'))$('#signIn').onclick=e=>send(e.currentTarget,session.setup?'setup':'login',{name:$('#username').value,password:$('#password').value,code:$('#setupCode')?.value,otp:$('#otp')?.value})
 }
 function identity(kind){
  const signup=kind==='signup', verify=kind==='verify', reset=kind==='reset'
  pop({signup:'회원가입',verify:'이메일 확인',recovery:'복구 코드 요청',reset:'비밀번호 재설정'}[kind],
   '<p>시험용 메일 수신함 또는 비공개 mail-outbox에서 인증 코드를 확인하세요.</p><label>계정<input id="idName"></label>'+
   (signup?'<label>이메일<input id="idEmail" type="email"></label>':'')+
   (signup||reset?'<label>비밀번호<input id="idPass" type="password"></label>':'')+
   (verify||reset?'<label>인증 코드<input id="idCode"></label>':'')+action('확인','idSubmit'))
  $('#idSubmit').onclick=e=>send(e.currentTarget,kind,{name:$('#idName').value,email:$('#idEmail')?.value,password:$('#idPass')?.value,code:$('#idCode')?.value},()=>{render();if(signup||kind==='recovery')identity(signup?'verify':'reset');else login()})
 }
 function security(){
  const alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ234567',bytes=crypto.getRandomValues(new Uint8Array(32))
  const secret=Array.from(bytes,b=>alphabet[b&31]).join('')
  pop('계정 보안',(session.mfa_required?'':'<div class="buttons"><button class="btn" id="changePassword">비밀번호 변경</button></div>')+
   '<p>인증 앱에서 QR 코드를 스캔하고 앱에 표시되는 6자리 코드를 입력하세요.</p>'+
   '<canvas id="otpQr" class="otp-qr" role="img" aria-label="OTP 등록용 QR 코드" hidden></canvas>'+
   '<details id="otpManual"><summary>설정 키 직접 입력</summary><p>계정 이름 '+esc(session.name)+' · 시간 기반(TOTP)</p><code>'+secret+'</code></details>'+
   '<label>현재 비밀번호<input type="password" id="secPass"></label><label>새 OTP<input id="secOtp" inputmode="numeric" autocomplete="one-time-code"></label><label>기존 OTP (등록되어 있는 경우)<input id="oldOtp" inputmode="numeric"></label>'+action('OTP 활성화','secSave'))
  try {
   const issuer='KIKI Community'
   const label=encodeURIComponent(issuer)+':'+encodeURIComponent(session.name)
   const query=new URLSearchParams({secret,issuer,algorithm:'SHA1',digits:'6',period:'30'})
   const qr=qrcode(0,'M')
   qr.addData('otpauth://totp/'+label+'?'+query.toString().replace(/\+/g,'%20'))
   qr.make()
   const canvas=$('#otpQr'), scale=5, margin=4, count=qr.getModuleCount()
   canvas.width=canvas.height=(count+2*margin)*scale
   const ctx=canvas.getContext('2d')
   ctx.fillStyle='#fff'
   ctx.fillRect(0,0,canvas.width,canvas.height)
   ctx.fillStyle='#000'
   for(let row=0;row<count;row++){
    for(let col=0;col<count;col++){
     if(qr.isDark(row,col))ctx.fillRect((col+margin)*scale,(row+margin)*scale,scale,scale)
    }
   }
   canvas.hidden=false
  } catch {
   $('#otpManual').open=true
   $('#otpQr').previousElementSibling.textContent='인증 앱에 설정 키를 직접 입력하고 6자리 코드를 입력하세요.'
  }
  if($('#changePassword'))$('#changePassword').onclick=changePassword
  $('#secSave').onclick=e=>send(e.currentTarget,'mfa',{secret,password:$('#secPass').value,otp:$('#secOtp').value,old_otp:$('#oldOtp').value},()=>{render();login()})
 }
 function changePassword(){
  pop('비밀번호 변경','<p>변경하면 다른 기기에서도 로그아웃됩니다. 인증 앱에서 아직 사용하지 않은 OTP를 입력하세요.</p>'+
   '<label>현재 비밀번호<input id="currentPassword" type="password" autocomplete="current-password"></label>'+
   '<label>새 비밀번호 (15자 이상)<input id="newPassword" type="password" autocomplete="new-password"></label>'+
   '<label>새 비밀번호 확인<input id="confirmPassword" type="password" autocomplete="new-password"></label>'+
   '<label>OTP<input id="passwordOtp" inputmode="numeric" autocomplete="one-time-code" maxlength="6"></label>'+
   action('비밀번호 변경','savePassword'))
  $('#savePassword').onclick=e=>send(e.currentTarget,'change-password',{
   current_password:$('#currentPassword').value,new_password:$('#newPassword').value,
   confirm_password:$('#confirmPassword').value,otp:$('#passwordOtp').value
  },()=>{render();login('비밀번호를 변경했습니다. 새 비밀번호와 인증 앱의 다음 코드로 로그인하세요.')})
 }
 function notifications(){
  pop('내 알림',session.notifications.map(n=>'<p>'+esc(n[1])+(n[2]?' · 읽음':' · 새 알림')+'</p>').join('')+action('모두 읽음','markRead'))
  $('#markRead').onclick=e=>send(e.currentTarget,'notification',{})
 }
 function accounts(){
  const select=role=>'<select aria-label="역할">'+Object.entries(roles).map(([k,v])=>'<option value="'+k+'" '+(role===k?'selected':'')+'>'+v+'</option>').join('')+'</select>'
  pop('커뮤니티 권한 관리','<p>기여자는 글과 요청을 등록할 수 있습니다. 관리자는 모든 요청과 계정을 관리합니다. 빌드 서버 권한은 변경되지 않습니다.</p>'+
   session.users.map((u,i)=>'<div class="accountRow"><b>'+esc(u.name)+'</b>'+(u.name===session.name?'관리자 · 본인':select(u.role)+'<label><input type="checkbox" '+(u.enabled?'checked':'')+'> 활성</label><button class="btn" data-user="'+i+'">적용</button><small role="alert"></small>')+'</div>').join('')+
   (session.demo.length?'':'<div class="credentials"><h3>계정 추가</h3><label>계정<input id="newUser"></label><label>비밀번호 (15자 이상)<input type="password" id="newPass"></label>'+select('viewer')+action('추가','invite')+'</div>'))
  $('article').insertAdjacentHTML('beforeend','<h3>커뮤니티 담당 역할</h3><label>계정<select id="capName">'+opts(session.users.map(u=>u.name))+'</select></label><label>담당 역할<select id="capRole"><option value="">기본</option><option value="moderator">게시판 운영자</option><option value="developer">개발 담당</option><option value="build-reviewer">빌드 검토 담당</option></select></label>'+action('담당 역할 적용','capSave')+'<h3>감사 기록</h3>'+session.audit.map(a=>'<p>'+esc(a[0])+' · '+esc(a[1])+' · '+esc(a[2])+'</p>').join(''))
  $('#capSave').onclick=e=>send(e.currentTarget,'capability',{name:$('#capName').value,capability:$('#capRole').value},()=>{render();accounts()})
  for(const b of document.querySelectorAll('[data-user]'))b.onclick=()=>{
   const u=session.users[b.dataset.user],row=b.parentElement
   send(b,'account',{name:u.name,revision:u.revision,role:row.querySelector('select').value,enabled:row.querySelector('input').checked},()=>{render();accounts()})
  }
  if($('#invite'))$('#invite').onclick=e=>send(e.currentTarget,'invite',{name:$('#newUser').value,password:$('#newPass').value,role:$('.credentials select').value},()=>{render();accounts()})
 }
 function record(button,path,data){
  return send(button,path,data,({id})=>{
   const target='#'+(id.startsWith('POST-')?'board':'requests')+'/'+id
   if(location.hash===target)render()
   else location.hash=target
  })
 }
 function jobPicker(r){
  return '<label for="job">빌드 작업 연결</label><select id="job"><option value="">'+(r.job?'현재 연결 유지':'연결 안 함')+'</option>'+session.jobs.map(j=>'<option value="'+attr(j.id)+'">'+esc(j.id)+' · '+esc(j.status)+'</option>').join('')+'</select><label for="validationPick">기존 검증 기록</label><select id="validationPick"><option value="">연결 유지</option>'+(session.validation_choices||[]).map(v=>'<option value="'+attr(v.id)+'">'+esc(v.id)+' · '+esc(v.kind)+'</option>').join('')+'</select>'
 }
 const load=()=>{
  if(online)return session.items
  const list=JSON.parse(localStorage.getItem(key)??'[]')
  if(!Array.isArray(list))throw Error()
  return list
 }
 const all=()=>[...load(),...samples,...examples]
 const now=()=>new Date().toISOString()
 const date=d=>new Date(d).toLocaleString('ko-KR',{timeZone:'Asia/Seoul',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
 const status=r=>r.history?.at(-1).status
 const isPost=r=>r.group!==undefined
 const label=r=>isPost(r)?groups[r.group]:types[r.type]
 const state=s=>'<span class="state '+(s==='해결 완료'?'done':s==='접수'?'new':'')+'">'+esc(s)+'</span>'
 const opts=arr=>arr.map(s=>'<option>'+esc(s)+'</option>').join('')
 const notice='<small class="local">로컬 미리보기 · 이 브라우저에만 저장</small>'
 const tabs=page=>'<div class="subnav">'+['community','board','requests'].map((k,i)=>'<a class="'+(page===k?'active':'')+'" href="#'+k+'">'+['커뮤니티 홈','게시판','요청 목록'][i]+'</a>').join('')+'</div>'
 const href=r=>'#'+(isPost(r)?'board':'requests')+'/'+r.id
 function row(r){
  return '<a class="entry" href="'+attr(href(r))+'"><span class="entryText"><small>'+esc(label(r))+' · '+esc(r.id)+owner(r)+'</small><b>'+esc(r.title)+'</b></span>'+(isPost(r)?'<small>댓글 '+r.comments.length+'</small>':state(status(r)))+icon('arrow')+'</a>'
 }
 async function write(button,action){
  if(button.disabled)return
  button.disabled=true
  try{
   const change=()=>{
    const list=load(),target=action(list)
    localStorage.setItem(key,JSON.stringify(list))
    return target
   }
   const target=navigator.locks?await navigator.locks.request(key,change):change()
   dialog.close()
   if(location.hash===target)render()
   else location.hash=target
   return true
  }catch(e){
   button.disabled=false
   button.parentElement.querySelector('[role=alert]').textContent='저장하지 못했습니다. 새로고침 후 상태와 브라우저 저장 공간을 확인하세요.'
  }
 }
 function insert(list,r){
  const prefix=(isPost(r)?'POST':codes[r.type])+'-'
  let num=isPost(r)?5:1
  for(const item of list)if(item.id.startsWith(prefix))num=Math.max(num,Number(item.id.slice(prefix.length)))
  r.id=prefix+String(num+1).padStart(6,'0')
  r.date=now();r.comments=[]
  list.unshift(r)
  return href(r)
 }
 const action=(name,id)=>'<div class="buttons"><button class="btn primary" id="'+id+'">'+name+'</button><small role="alert"></small></div>'
 function attach(n){
  const rows=Array.from(document.querySelectorAll('dialog .review-row'),el=>[el.querySelector('b').textContent,el.querySelector('span').textContent])
  const val=k=>rows.find(([l])=>l===k)?.[1]||''
  const title=[val('오류 제목'),val('패키지 이름')+' · '+val('요청 유형')+' '+val('요청 버전'),val('변경 목적'),val('제조사')+' '+val('모델명')+' · '+val('설치 결과')][n]
  $('article').insertAdjacentHTML('beforeend',online?(canWrite()?action('요청 등록','register')+'<small>작성자와 관리자만 열람할 수 있습니다.</small>':'<a class="btn" href="#community" onclick="this.closest(\'dialog\').close()">커뮤니티에서 기여자 로그인</a>'):action('로컬 요청 등록','register')+notice)
  if(!$('#register'))return
  $('#register').onclick=async e=>{
   if(online){
    if(await record(e.currentTarget,'request',{type:n,title:title.slice(0,120),rows}))drafts.delete(n)
    return
   }
   if(await write(e.currentTarget,list=>insert(list,{type:n,title:title.slice(0,120),rows,history:[{date:now(),status:'접수',note:'기여 양식에서 등록'}]})))drafts.delete(n)
  }
 }
 function home(items){
  const recent=(posts,heading,url)=>'<section class="panel"><div class="head"><h2>'+heading+'</h2><a class="link" href="#'+url+'">전체 보기 '+icon('arrow')+'</a></div>'+items.filter(r=>isPost(r)===posts).slice(0,4).map(row).join('')+'</section>'
  return '<section class="hero commhero">'+art()+'<span class="tag">KIKI Community</span><h1>커뮤니티</h1><p>설치 경험을 나누고, 요청이 어떻게 처리되는지 확인하세요.</p><div class="buttons"><a class="btn primary" href="#board/new">'+icon('plus')+'글쓰기</a><a class="btn" href="#contribute/0">기여하기 '+icon('arrow')+'</a></div></section>'+
   '<div class="choices section">'+types.map((t,i)=>'<a href="#contribute/'+i+'">'+icon(kinds[i])+t+'</a>').join('')+'</div><div class="communityGrid">'+recent(true,'최근 게시글','board')+recent(false,'최근 요청','requests')+'</div>'
 }
 function listing(posts){
  const add=posts?'board/new':'contribute/0'
  return '<section class="panel"><div class="head"><h2>'+(posts?'게시판':'요청 목록')+'</h2><a class="btn primary" href="#'+add+'">'+(posts?'글쓰기':'새 요청')+'</a></div><div class="filters"><input type="search" aria-label="검색" placeholder="번호 또는 제목 검색"><select aria-label="분류"><option value="">전체 분류</option>'+opts(posts?groups:types)+'</select>'+(posts?'':'<select aria-label="상태"><option value="">전체 상태</option>'+opts(Object.keys(flow))+'</select>')+'<label><input type="checkbox"> 내 글만</label></div><div id="entries" aria-live="polite"></div></section>'
 }
 function detail(r){
  const post=isPost(r)
  const release=r.release?'<section class="panel section"><h3>릴리즈 공개 기록</h3><p>'+esc(r.release.id)+' · '+esc(r.release.state)+'</p><small>'+esc(r.release.index_sha256)+'</small></section>':''
  const evidence=r.validation?'<section class="panel section"><h3>빌드 시스템 검증 기록</h3><p>'+esc(r.validation.id)+'</p>'+(r.validation.error?'<p role="alert">'+esc(r.validation.error)+'</p>':'')+(r.validation.candidate_index_sha256?'<p>후보 인덱스 · '+esc(r.validation.candidate_index_sha256)+'</p><p>대조 인덱스 · '+esc(r.validation.observed_index_sha256)+'</p>'+(r.validation.candidate_index_sha256!==r.validation.observed_index_sha256?'<p class="state new">공개 기준 불일치 · 연동 차단</p>':''):'')+(r.validation.observed_publication?'<p class="state done">보존 안정 인덱스 공식 서명 검증 · '+esc(r.validation.observed_publication.count)+'개</p>':'')+(r.validation.observed_signing?'<p>운영 서명 DB 기록 · '+esc(r.validation.observed_signing.state==='legacy_approved'?'기존 승인 완료 · 공개 상태 미기록':r.validation.observed_signing.state)+'</p><small>'+esc(r.validation.observed_signing.id)+'</small>':'')+Object.entries({...r.validation.gates,...r.validation.routes}).map(([k,v])=>'<p>'+esc(k)+' · '+esc(v)+'</p>').join('')+'</section>':''
  const edit=(!online||admin())&&!r.sample&&!post&&flow[status(r)].length
  return '<a class="link back" href="#'+(post?'board':'requests')+'">← 목록으로</a><div class="detailGrid"><div><section class="panel"><small>'+esc(label(r))+' · '+esc(r.id)+' · '+date(r.date)+owner(r)+'</small><h2>'+esc(r.title)+'</h2>'+
   (post?'<p class="prose">'+esc(r.body)+'</p>':r.rows.map(([k,v])=>'<div class="review-row"><b>'+esc(k)+'</b><span>'+esc(v)+'</span></div>').join(''))+'</section>'+
   '<section class="panel section"><h3>댓글 '+r.comments.length+'</h3>'+r.comments.map(c=>'<p class="prose"><small>'+esc(c.actor||'나')+' · '+date(c.date)+'</small><br>'+esc(c.body)+'</p>').join('')+
   (r.sample?'<p class="subtle">예시 자료는 읽기 전용입니다.</p>':!canWrite()?'<p>댓글 작성은 기여자 로그인이 필요합니다.</p>':'<label for="comment">댓글 내용</label><textarea id="comment" maxlength="2000"></textarea>'+action('댓글 등록','reply'))+'</section></div>'+
   (post?'':'<aside class="panel"><div class="head"><h3>처리 이력</h3>'+state(status(r))+'</div>'+(r.job?'<p>연결된 빌드 · '+esc(r.job)+' · '+esc(r.build?.status||'조회 불가')+' · '+esc(r.build?.pipeline||'')+'</p>':'')+'<ol class="timeline">'+r.history.map(h=>'<li><b>'+esc(h.status)+'</b><small>'+date(h.date)+(h.actor?' · '+esc(h.actor):'')+(h.job?' · '+esc(h.job):'')+'</small><p>'+esc(h.note)+'</p></li>').join('')+'</ol>'+
   (edit?'<h3>'+(online?'관리자 요청 처리':'로컬 처리 시뮬레이션')+'</h3><small>빌드 실행이나 공개에는 영향을 주지 않습니다.</small>'+(online?jobPicker(r):'')+'<label for="stage">다음 상태</label><select id="stage">'+opts(flow[status(r)])+'</select><label for="note">처리 사유</label><textarea id="note" maxlength="500"></textarea>'+(online?'<label>중복 요청 번호 (해당 시)<input id="duplicate"></label><label>기존 서명 요청 ID<input id="releaseRequest"></label>':'')+''+action('상태 변경','advance'):'')+'</aside>')+'</div>'+evidence+release
 }
 const required=el=>{el.setCustomValidity(el.value.trim()?'':'내용을 입력하세요.');return el.reportValidity()}
 function mount(page,id){
  const posts=page==='board'
  const items=all(),r=items.find(x=>x.id===id&&isPost(x)===posts)
  let body
  if(page==='community')body=home(items)
  else if(posts&&id==='new')body='<section class="panel wide"><h2>새 게시글</h2><label for="group">게시판 선택</label><select id="group">'+opts(admin()?groups:groups.slice(1))+'</select><label for="subject">제목</label><input id="subject" maxlength="120"><label for="message">본문</label><textarea id="message" maxlength="6000"></textarea><small>개인정보와 인증 정보는 입력하지 마세요.</small>'+action('게시글 등록','create')+'<a class="link back" href="#board">취소</a></section>'
  else if(id)body=r?detail(r):'<p>해당 기록을 찾을 수 없습니다.</p>'
  else body=listing(posts)
  main.innerHTML='<div class="community"><div class="head">'+tabs(page)+accountBar()+'</div>'+body+'</div>'
  if(online){
   $('#auth').onclick=e=>session.name?send(e.currentTarget,'logout',{}):login()
   if($('#accounts'))$('#accounts').onclick=accounts
   if($('#notifications'))$('#notifications').onclick=notifications
   if($('#security'))$('#security').onclick=security
   if(!canWrite()){
    for(const a of main.querySelectorAll('a[href="#board/new"]'))a.remove()
    if($('#create'))$('.wide').textContent='글을 작성하려면 기여자 계정으로 로그인하세요.'
   }
   if(page==='requests'&&!id)$('#entries').insertAdjacentHTML('beforebegin','<p class="local">'+(admin()?'전체 요청 · 상세 화면에서 처리 상태와 빌드 작업을 관리하세요.':'본인이 등록한 요청과 공개 예시만 표시됩니다.')+'</p>')
  }
  if(online&&r&&!r.sample){
   const panel=main.querySelector('.detailGrid .panel')
   const controls='<section class="panel section"><h3>커뮤니티 관리</h3>'+
    (r.assignee?'<p>담당자 '+esc(r.assignee)+'</p>':'')+(r.duplicate?'<p>중복 요청 '+esc(r.duplicate)+'</p>':'')+
    (admin()&&!posts?'<label>담당자<select id="assignee">'+opts(session.users.filter(u=>u.enabled).map(u=>u.name))+'</select></label>'+action('담당자 지정','assign'):'')+
    (posts&&canWrite()?action('신고','report'):'')+
    (posts&&(admin()||session.capability==='moderator')?'<label>처리 사유<input id="modNote"></label>'+action(r.hidden?'게시글 복원':'게시글 숨김','moderate'):'')+
    (admin()&&!posts&&!flow[status(r)].length?'<label>재검토 사유<input id="reopenNote"></label>'+action('재검토','reopen'):'')+
    (canWrite()&&(admin()||r.owner===session.name)&&!posts?'<label>첨부파일 (80KB 이하)<input id="attachment" type="file" accept=".txt,.log,.json,.png,.jpg,.jpeg"></label>'+action('첨부 등록','upload'):'')+
    (r.attachments||[]).map((a,i)=>'<p>'+esc(a.name)+' · '+a.size+' B · '+esc(a.scan||'검사 이전 파일')+' <button class="btn" data-download="'+i+'">저장</button></p>').join('')+'</section>'
   panel.insertAdjacentHTML('afterend',controls)
   for(const [id,op,data] of [['assign','assign',()=>({assignee:$('#assignee').value})],['report','report',()=>({})],['moderate','moderate',()=>({hidden:!r.hidden,note:$('#modNote').value})],['reopen','reopen',()=>({note:$('#reopenNote').value})]]){
    if($('#'+id))$('#'+id).onclick=e=>record(e.currentTarget,op,{id:r.id,revision:r.history?.length,...data()})
   }
   if($('#upload'))$('#upload').onclick=async e=>{
    const f=$('#attachment').files[0],button=e.currentTarget
    if(!f||f.size>80000){button.parentElement.querySelector('[role=alert]').textContent='80KB 이하 파일을 선택하세요.';return}
    const bytes=new Uint8Array(await f.arrayBuffer())
    record(button,'attachment',{id:r.id,filename:f.name,payload:btoa(Array.from(bytes,b=>String.fromCharCode(b)).join(''))})
   }
   for(const btn of document.querySelectorAll('[data-download]'))btn.onclick=async()=>{
    const a=r.attachments[btn.dataset.download]
    const result=await api('attachment/'+a.id)
    const url=URL.createObjectURL(new Blob([Uint8Array.from(atob(result.payload),c=>c.charCodeAt(0))],{type:'application/octet-stream'}))
    const link=document.createElement('a');link.href=url;link.download=a.name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
   }
  }
  if($('#entries')){
   const [q,group,stage]=document.querySelectorAll('.filters input[type=search],.filters select')
   let pageIndex=0
   $('.filters').oninput=()=>{pageIndex=0;refresh()}
   function refresh(){
    const rows=items.filter(x=>isPost(x)===posts&&(!group.value||label(x)===group.value)&&(!stage?.value||status(x)===stage.value)&&(!$('.filters input[type=checkbox]').checked||(!x.sample&&(!online||x.owner===session.name)))&&(x.id+' '+x.title).toLowerCase().includes(q.value.trim().toLowerCase()))
    $('#entries').innerHTML='<small>'+rows.length+'건</small>'+(rows.slice(pageIndex*20,pageIndex*20+20).map(row).join('')||'<p class="subtle">일치하는 글이 없습니다.</p>')
    if(rows.length>20){$('#entries').insertAdjacentHTML('beforeend','<div class="buttons"><button class="btn" id="prevPage">이전</button><small>'+(pageIndex+1)+' / '+Math.ceil(rows.length/20)+'</small><button class="btn" id="nextPage">다음</button></div>');$('#prevPage').disabled=pageIndex===0;$('#nextPage').disabled=(pageIndex+1)*20>=rows.length;$('#prevPage').onclick=()=>{pageIndex--;refresh()};$('#nextPage').onclick=()=>{pageIndex++;refresh()}}
   }
   $('.filters').oninput()
  }
  if($('#create'))$('#create').onclick=e=>{
   if(online){
    if(required($('#subject'))&&required($('#message')))record(e.currentTarget,'post',{group:groups.indexOf($('#group').value),title:$('#subject').value,body:$('#message').value})
    return
   }
   if(required($('#subject'))&&required($('#message')))write(e.currentTarget,list=>insert(list,{group:groups.indexOf($('#group').value),title:$('#subject').value.trim(),body:$('#message').value.trim()}))
  }
  function update(button,field,advance){
   if(!required(field))return
   const text=field.value.trim(),next=$('#stage')?.value
   if(online)return record(button,advance?'advance':'comment',advance?{id:r.id,revision:r.history.length,note:text,status:next,job:$('#job').value,duplicate:$('#duplicate')?.value,validation_id:$('#validationPick')?.value,release_request:$('#releaseRequest')?.value}:{id:r.id,body:text})
   write(button,list=>{
    const item=list.find(x=>x.id===r.id)
    if(advance){
     if(item.history.length!==r.history.length||!flow[status(item)].includes(next))throw Error()
     item.history.push({status:next,date:now(),note:text})
    }else item.comments.push({date:now(),body:text})
    return href(item)
   })
  }
  if($('#reply'))$('#reply').onclick=e=>update(e.currentTarget,$('#comment'),false)
  if($('#advance'))$('#advance').onclick=e=>update(e.currentTarget,$('#note'),true)
 }
 return {mount,attach,sync,online}
})()

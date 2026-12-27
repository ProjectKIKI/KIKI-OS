// Form drafts live in memory only. Never put report content in a URL.
const drafts = new Map()
const select = (label, options, required=true) => ({label, options:options.split('|'), required})
const field = (label, hint='', kind='text', required=true) => ({label,hint,kind,required})
const optional = (label,hint='',kind='text') => field(label,hint,kind,false)
const area = (label,hint) => field(label,hint,'area')
const file = (label,accept) => ({label,kind:'file',accept})
const os = field('KIKI OS 버전','예: 1.3 LTS','os')
const machine = select('사용 환경','데스크톱|노트북|물리 서버|가상 머신|클라우드|기타')
const packageField = optional('관련 패키지','이름으로 검색','packages')
const forms = [
 [
  ['오류 정보',field('오류 제목','어떤 동작에서 문제가 발생했나요?','wide'),
   select('오류 분류','설치|부팅|커널|패키지|업데이트|그래픽·GUI|네트워크|기타'),
   select('발생 빈도','항상|간헐적|한 번만 발생'),os,select('설치 종류','Minimal|GNOME|기타'),machine,packageField],
  ['재현 방법',area('오류 증상','화면에 표시된 메시지나 현상을 적어 주세요.'),
   area('재현 절차','한 줄에 한 단계씩 입력하세요.'),area('기대 결과','정상 동작을 설명해 주세요.'),area('실제 결과','실제로 어떤 일이 일어났나요?'),
   file('로그 및 스크린샷','.txt,.log,.png,.jpg,.jpeg,.webp')]
 ],
 [
  ['요청 정보',select('요청 유형','신규|업데이트|재빌드|삭제 검토'),field('패키지 이름','예: firewalld','packages'),
   field('요청 버전','예: 2.5.1'),select('대상 아키텍처','x86_64|aarch64|noarch|기타')],
  ['소스와 용도',field('소스 저장소','https://…','url'),optional('공식 홈페이지','https://…','url'),
   field('라이선스','SPDX 식별자 또는 표현식','licenses'),optional('희망 패키지 그룹','그룹 선택 또는 직접 입력','groups'),
   optional('의존 패키지','이름 입력 후 추가','deps'),area('사용 목적','필요한 기능과 사용 환경을 알려 주세요.'),
   file('KI2 레시피','.json,.yaml,.yml,.toml,.txt,.sh,.ki2recipe')]
 ],
 [
  ['기여 대상',select('기여 유형','코드|문서|번역|레시피|디자인|테스트'),select('대상 프로젝트','KIKI OS|KI2|Installer|KIKI DE|빌드 포털|기타'),
   field('대상 버전','예: 1.3 LTS','os'),field('대상 브랜치','예: v1.x','branches'),
   optional('관련 이슈','#123 또는 GitHub 이슈 주소','issue'),optional('GitHub PR','https://github.com/…/pull/123','pr')],
  ['변경과 검증',area('변경 목적','해결하고 싶은 문제를 알려 주세요.'),area('변경 사항','수정한 파일과 핵심 변경점을 적어 주세요.'),
   area('테스트 방법 및 결과','실행한 검사와 결과 또는 미시험 사유를 적어 주세요.'),
   select('호환성 영향','없음|있음|확인 필요'),optional('영향 설명','영향이 있다면 대상과 대응 방법을 입력하세요.'),
   optional('프로젝트의 라이선스 조건을 확인하고 해당 조건으로 기여하는 데 동의합니다.','','check')]
 ],
 [
  ['기기 정보',field('제조사','예: Lenovo'),field('모델명','일련번호는 제외하세요.'),machine,os,field('커널 버전','예: 6.12.118'),
   field('CPU','모델명'),field('GPU','모델명 또는 없음'),field('메모리 (GiB)','예: 16','ram'),
   select('펌웨어','UEFI|BIOS|모름'),select('Secure Boot','활성|비활성|미지원|모름')],
  ['설치와 장치별 결과',select('설치 결과','성공|부분 성공|실패'),select('설치 종류','Minimal|GNOME|기타'),
   ...['저장장치','유선 네트워크','무선 네트워크','그래픽','오디오','블루투스','USB','절전','재부팅'].map(label=>({...select(label,'정상|부분 동작|미지원|미시험|장치 없음'),initial:'미시험'})),
   optional('해결 방법 및 참고 사항','추가 드라이버 또는 설정 변경 사항','area'),file('진단 보고서','.json,.txt,.log')]
 ]
]
const hints=['발생 환경과 재현 절차를 기록해 주세요.','안정 저장소에 등록된 패키지와 비교해 보세요.','수정 범위와 검증 결과를 함께 공유해 주세요.','설치 환경과 장치별 동작을 기록해 주세요.']
const kinds=['bug','box','code','pc']
function contribute(n){
 const fields=forms[n].flatMap(s=>s.slice(1))
 let index=0
 function control(f){
  const id='f'+index++, wide=['area','wide','file','check','deps'].includes(f.kind)
  const attributes='id="'+id+'" aria-describedby="'+id+'-error" '+(f.required?'required':'')
  const star=f.label==='영향 설명'?'<span class="req" id="impact" hidden> *</span>':f.required?'<span class="req" aria-hidden="true"> *</span>':''
  const input=f.options?'<select '+attributes+'><option value="">선택하세요</option>'+f.options.map(x=>'<option>'+x+'</option>').join('')+'</select>':
   f.kind==='area'?'<textarea '+attributes+' maxlength="6000" placeholder="'+f.hint+'"></textarea>':
   f.kind==='check'?'<input type="checkbox" '+attributes+'>':
   f.kind==='file'?'<input type="file" multiple accept="'+f.accept+'" '+attributes+'><small>최대 5개 · 각 10 MiB 이하 · 초안에 파일명만 포함됩니다.</small>':
   '<input '+attributes+' maxlength="350" placeholder="'+f.hint+'" list="'+(f.kind==='deps'?'packages':f.kind)+'" '+(f.kind==='ram'?'inputmode="decimal"':'')+'>'
  const label='<label for="'+id+'">'+f.label+star+'</label>'
  return '<div class="field '+(wide?'full':'')+'">'+(f.kind==='check'?'<div class="consent">'+input+label+'</div>':label+input)+
   (f.kind==='packages'?'<small id="match" role="status"></small>':'')+
   (f.kind==='deps'?'<button class="btn add" type="button">추가</button><div id="chips"></div>':'')+
   '<small class="problem" id="'+id+'-error"></small></div>'
 }
 const lists={packages:data.packages.map(p=>p.name),licenses:[...new Set(['MIT','Apache-2.0','BSD-3-Clause',...data.packages.map(p=>p.license)])],os:['1.3 LTS','1.3.0','1.3.1','1.3-eval32'],groups:['server','desktop-gnome','development','vm-common','vm-kvm','security-audit'],branches:['v1.x']}
 return '<div class="participate">'+title('커뮤니티 기여','오류를 알리거나 새로운 패키지와 개선 사항을 제안해 주세요.')+
 '<div class="choices">'+types.map((t,i)=>'<a href="#contribute/'+i+'" '+(i===n?'aria-current="page"':'')+'>'+icon(kinds[i])+t+'</a>').join('')+'</div>'+
 '<form novalidate autocomplete="off" class="grid" data-type="'+n+'"><div>'+forms[n].map(([heading,...items],i)=>
 '<section class="panel form-section"><h2><span>0'+(i+1)+'</span>'+heading+'</h2><div class="fields">'+items.map(control).join('')+'</div></section>').join('')+
 '<div class="buttons"><button class="btn primary">초안 미리보기 '+icon('arrow')+'</button></div></div>'+
 '<aside><section class="panel"><div class="head"><h3>필수 항목</h3><b class="blue" id="counter"></b></div><progress aria-label="필수 항목 작성률" max="'+fields.length+'"></progress><p>'+hints[n]+'</p><div id="errors" role="alert"></div><button class="btn primary">초안 미리보기 '+icon('arrow')+'</button><small>탭을 바꿔도 입력이 유지됩니다. 새로고침하면 삭제됩니다.</small></section>'+
 '<section class="panel"><h3>공유하기 전에</h3><p>개인정보, 내부 주소, 키와 토큰은 제거하세요. 보안 취약점은 공개 이슈에 올리지 마세요.</p><p>미리보기에서 저장 범위를 확인한 뒤 요청을 등록하세요. GitHub로 자동 전송되지 않습니다.</p>'+ext(n===2?'GitHub Pull Requests':'GitHub Issues',repo+(n===2?'/pulls':'/issues'))+'</section></aside></form>'+
 Object.entries(lists).map(([key,arr])=>'<datalist id="'+key+'">'+arr.map(x=>'<option>'+esc(x)+'</option>').join('')+'</datalist>').join('')+'</div>'
}
function urlOK(value,section){
 try{
  const u=new URL(value)
  if(!/^https?:\/\/[^/?#]/i.test(value)||/[\s\\]/.test(value)||u.username||u.password||value.split('/')[2].includes('@'))return false
  if(!section)return true
  const match=u.pathname.match(/^\/[a-z0-9-]+\/[a-z0-9_.-]+\/(issues|pull)\/[1-9]\d*\/?$/i)
  return u.origin==='https://github.com' && match?.[1]===section
 }catch{return false}
}
function initForm(form){
 const n=Number(form.dataset.type),fields=forms[n].flatMap(s=>s.slice(1))
 const controls=fields.map((f,i)=>$('#f'+i))
 const lookup=label=>controls[fields.findIndex(f=>f.label===label)]
 const cache=drafts.get(n)||{values:[],deps:[]}
 drafts.set(n,cache)
 let attempted=false
 const pkgOK=v=>/^[a-zA-Z0-9][a-zA-Z0-9+._-]*$/.test(v)
 const samePackage=(a,b)=>a.toLowerCase()===b.toLowerCase()
 const inDeps=v=>cache.deps.some(name=>samePackage(name,v))
 function problem(f,v,el){
  if(f.label==='재현 절차'&&v&&!v.split('\n').some(line=>line.replace(/^\s*\d+[.)]\s*/,'').trim()))return '번호 뒤에 재현 방법을 입력하세요.'
  if(!v)return el.required?'필수 항목입니다.':''
  switch(f.kind){
   case 'url':if(!urlOK(v))return '사용자 정보가 없는 HTTP 또는 HTTPS 주소를 입력하세요.';break
   case 'pr':if(!urlOK(v,'pull'))return 'GitHub PR 주소를 확인하세요.';break
   case 'issue':if(!/^#?[1-9]\d*$/.test(v)&&!urlOK(v,'issues'))return '이슈 번호 또는 GitHub 이슈 주소를 입력하세요.';break
   case 'ram':if(!/^\d+(\.\d+)?$/.test(v)||!Number.isFinite(+v)||+v<=0)return '0보다 큰 숫자를 입력하세요.';break
   case 'packages':if(!pkgOK(v))return '영문, 숫자, +, -, _, . 만 사용할 수 있습니다.';break
   case 'deps':if(!pkgOK(v)||samePackage(v,lookup('패키지 이름').value.trim())||inDeps(v))return '중복 또는 자기 자신을 제외한 패키지 이름을 입력하세요.';break
   case 'file':if(el.files.length>5||Array.from(el.files).some(x=>x.size>10485760||!f.accept.split(',').some(ext=>x.name.toLowerCase().endsWith(ext))))return '허용 형식과 파일 수, 크기를 확인하세요. '+f.accept;break
  }
  if(n===1&&f.kind==='packages'&&inDeps(v))return '의존 목록에 자기 자신을 포함할 수 없습니다.'
  return ''
 }
 const value=el=>el.type==='checkbox'?(el.checked?'동의':''):el.type==='file'?Array.from(el.files,x=>x.name).join(', '):el.value.trim()
 function update(){
  if(n===2)$('#impact').hidden=!(lookup('영향 설명').required=lookup('호환성 영향').value==='있음')
  let errors=[],total=0,valid=0
  fields.forEach((f,i)=>{
   const el=controls[i],v=value(el),err=problem(f,v,el)
   cache.values[i]=el.type==='file'?el.files:el.type==='checkbox'?el.checked:el.value
   if(el.required){total++;if(!err)valid++}
   if(err)errors.push(el)
   const show=err&&(attempted||el.dataset.touched)
   $('#f'+i+'-error').textContent=show?err:''
   el.setAttribute('aria-invalid',show?'true':'false')
   if(f.kind==='packages'){
    const p=data.packages.find(x=>x.name.toLowerCase()===v.toLowerCase())
    $('#match').textContent=p?'안정 저장소에 등록됨 · '+p.version+'-'+p.release+(n===1&&lookup('요청 유형').value==='신규'?' · 업데이트 요청을 검토하세요.':''):''
   }
  })
  $('#counter').textContent=valid+' / '+total
  $('progress').max=total;$('progress').value=valid
  $('#errors').textContent=attempted&&errors.length?errors.length+'개 항목을 확인해 주세요.':''
  return errors
 }
 controls.forEach((el,i)=>{
  const v=cache.values[i]??fields[i].initial
  if(v!==undefined){if(el.type==='checkbox')el.checked=v;else if(el.type==='file')el.files=v;else el.value=v}
  el.onblur=()=>{el.dataset.touched='yes';update()}
 })
 form.oninput=form.onchange=update
 if(n===1){
  const dep=lookup('의존 패키지')
  function chips(){
   $('#chips').replaceChildren()
   cache.deps.forEach((name,i)=>{
    const b=document.createElement('button');b.type='button';b.textContent=name+' ×';b.setAttribute('aria-label',name+' 삭제')
    b.onclick=()=>{cache.deps.splice(i,1);chips();update()};$('#chips').append(b)
   })
  }
  $('.add').onclick=()=>{
   dep.dataset.touched='yes'
   if(dep.value.trim()&&!update().includes(dep)){cache.deps.push(dep.value.trim());dep.value='';chips()}
   update();dep.focus()
  }
  dep.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('.add').click()}}
  chips()
 }
 update()
 form.onsubmit=e=>{
  e.preventDefault();attempted=true
  const errors=update()
  if(errors.length){errors[0].focus();return}
  let text='# '+types[n]+'\n',i=0,html=''
  for(const [heading,...fields] of forms[n]){
   html+='<h3>'+heading+'</h3>'
   text+='\n## '+heading+'\n'
   for(const f of fields){
    let v=value(controls[i++])
    if(f.kind==='deps')v=[...cache.deps,v].filter(Boolean).join(', ')
    if(f.label==='재현 절차')v=v.split('\n').map(s=>s.replace(/^\s*\d+[.)]\s*/,'').trim()).filter(Boolean).map((s,j)=>(j+1)+'. '+s).join('\n')
    if(f.kind==='check'&&!v)html+='<p class="subtle">라이선스 동의 전입니다. 실제 기여 시 프로젝트의 조건을 확인하세요.</p>'
    if(v)html+='<div class="review-row"><b>'+esc(f.label)+'</b><span>'+esc(v)+'</span></div>'
    if(v)text+='\n**'+f.label+'**\n\n'+v+'\n'
   }
  }
  preview(text,n,html)
 }
}

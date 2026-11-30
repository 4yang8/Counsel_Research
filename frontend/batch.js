'use strict';
window.serverRows=function(root,changed){
  let local='http://127.0.0.1:18001/v1',disabled=false;
  const element=(tag,text)=>Object.assign(document.createElement(tag),{textContent:text});
  const fields=document.createElement('fieldset'),list=document.createElement('div'),add=element('button','+ 서버 추가');
  fields.className='server-editor';fields.append(element('legend','모델 서버'),list,add);root.replaceChildren(fields);
  add.type='button';add.className='server-add';
  function rows(){return [...list.children].map(row=>({kind:row.querySelector('select').value,n:row.querySelector('.server-n').value,
    limit:row.querySelector('.server-limit').value,url:row.dataset.url||''}));}
  function notify(){add.disabled=disabled||list.children.length>=32;changed();}
  function append(data={kind:'lan',n:'',limit:'100'}){
    const row=element('div','');row.className='server-row';row.dataset.url=data.url||'';
    const type=document.createElement('select');type.className='server-kind';type.setAttribute('aria-label','서버 종류');
    type.append(new Option('로컬','local'),new Option('192.168.0.n','lan'));
    if(data.kind==='saved')type.append(new Option('기존 주소','saved'));
    type.value=data.kind;
    const address=element('div','');address.className='server-address';
    const prefix=element('span','http://192.168.0.'),n=document.createElement('input'),suffix=element('span',':8002/v1'),fixed=element('span','');
    n.className='server-n';n.type='number';n.min='0';n.max='255';n.step='1';n.placeholder='n';n.value=data.n??'';n.setAttribute('aria-label','서버 주소 n');
    address.append(prefix,n,suffix,fixed);
    const label=element('label','동시 처리 수'),limit=document.createElement('input');limit.className='server-limit';limit.type='number';limit.min='1';limit.max='10000';limit.step='1';limit.value=data.limit??100;limit.setAttribute('aria-label','서버 동시 처리 수');label.append(limit);
    const remove=element('button','−');remove.type='button';remove.className='server-remove';remove.setAttribute('aria-label','서버 삭제');
    const draw=()=>{const lan=type.value==='lan';prefix.hidden=n.hidden=suffix.hidden=!lan;fixed.hidden=lan;fixed.textContent=type.value==='local'?local:row.dataset.url;};
    type.onchange=()=>{draw();notify();};n.oninput=limit.oninput=notify;
    remove.onclick=()=>{row.remove();notify();};row.append(type,address,label,remove);list.append(row);draw();
  }
  add.onclick=()=>{append();notify();list.lastElementChild.querySelector('.server-n').focus();};
  function decode(item){
    const url=String(item.url||'').replace(/\/$/,'');
    const match=url.match(/^http:\/\/192\.168\.0\.(\d{1,3}):8002(?:\/v1)?$/);
    if(match)return {kind:'lan',n:match[1],limit:String(item.limit??100)};
    if(url===local||url===local.replace(/\/v1$/,''))return {kind:'local',limit:String(item.limit??100)};
    return {kind:'saved',url,limit:String(item.limit??100)};
  }
  return {
    setLocal(url){try{const u=new URL(url);if(['localhost','127.0.0.1','[::1]'].includes(u.hostname))local=url.replace(/\/$/,'');}catch(_){}},
    set(items){list.replaceChildren();for(const item of items)append(item.kind?item:decode(item));add.disabled=disabled||list.children.length>=32;},
    draft:rows,
    disable(value){disabled=value;fields.disabled=value;add.disabled=value||list.children.length>=32;},
    value(){
      const values=rows();if(!values.length)throw Error('모델 서버를 하나 이상 추가하세요.');
      const seen=new Set();return values.map(row=>{
        let url=row.kind==='local'?local:row.url;
        if(row.kind==='lan'){
          const n=Number(row.n);if(!row.n.trim()||!Number.isInteger(n)||n<0||n>255)throw Error('서버 주소 n은 0~255 정수로 입력하세요.');
          url=`http://192.168.0.${n}:8002/v1`;
        }
        const limit=Number(row.limit);if(!Number.isInteger(limit)||limit<1||limit>10000)throw Error('서버 동시 처리 수는 1~10000 정수로 입력하세요.');
        if(seen.has(url))throw Error('같은 모델 서버 주소가 중복되었습니다.');seen.add(url);return {url,limit};
      });
    }
  };
};

(() => {
  const $=id=>document.getElementById(id), node=(tag,text)=>Object.assign(document.createElement(tag),{textContent:text});
  const matrix=document.body.dataset.matrix==='true',apiRoot=matrix?'/api/batch_matrix':'/api/profile_batch',storageKey=matrix?'profile-matrix-id':'profile-batch-id';
  const embedded=new URLSearchParams(location.search).has('embedded');
  const draft=formSettings(matrix?'production-settings-v1':'batch-settings-v1',$('settings'),{enabled:!embedded});
  let ready=false;
  const currentClient=v=>/^cm(?:_|$)/.test(v)?'Q3'+v:v;
  function saveSettings(){if(!ready)return;
    draft.save({serverRows:newServers.draft(),profileSelection:scanned?{directory:scanned,files:chosen()}:draft.data.profileSelection,
      ...(matrix?{clients:checked('matrix-clients'),counselors:checked('matrix-counselors'),conditions:Object.fromEntries([...$('matrix-counselors').querySelectorAll('select')].map(e=>[e.dataset.version,e.value]))}:{})});
  }
  const checked=id=>[...$(id).querySelectorAll('input:checked')].map(x=>x.value);
  const labels={ready:'준비',queued:'대기',running:'진행 중',stopping:'중단 요청됨',completed:'완료',failed:'오류',cancelled:'중단',interrupted:'서버 중단'};
  let options,profiles=[],scanned='',busy=false,stoppingAll=false;
  const monitors=new Map(),watchKey=storageKey+'-watchlist';
  const newServers=serverRows($('model-server-list'),saveSettings);
  function restoredServers(){
    if(Array.isArray(draft.data.serverRows))return draft.data.serverRows;
    const old=draft.data.fields||{},text=old['model-server-list'];
    if(text?.trim())return text.split('\n').filter(s=>s.trim()).map(s=>{const [url,limit]=s.split('|');return {url:url.trim(),limit:limit?.trim()||100};});
    if(old['endpoint-mode']==='lan')return [{kind:'lan',n:old['endpoint-octet']||'',limit:'100'}];
    return [{url:old.endpoint||options.vllm_url,limit:100}];
  }
  async function api(path,body){
    const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Gemma-Request':'1'},body:JSON.stringify(body)});
    const data=await response.json();if(!response.ok)throw Error(data.error||response.statusText);return data;
  }
  function error(e){$('error').hidden=!e;$('error').textContent=e?.message||'';}
  const chosen=()=>[...$('profiles').querySelectorAll('input:checked')].map(e=>e.value);
  const versions=()=>[$('memory').checked?'Q3inner_memory':null,$('no-memory').checked?'inner_memory_no':null].filter(Boolean);
  const compare=()=>matrix||$('mode').value.startsWith('compare:');
  const independent=()=>$('compare-design').value==='independent';
  function drawDesign(){
    $('design-setting').hidden=!compare();
    $('fork-setting').hidden=!compare()||independent();
    $('version-setting').hidden=compare();
  }
  const branchLabel=r=>r.branch?' · '+(options?.compare?.branches?.[r.branch]||r.branch):'';
  function estimate(){
    if(compare()&&independent()){
      const combinations=matrix?checked('matrix-clients').length*checked('matrix-counselors').length:1;
      const sessions=combinations*chosen().length*2;
      $('estimate').textContent=`${combinations}개 배치 · 프로필당 독립 대화 2개(제공·미제공) · 총 ${sessions}개 세션 / ${sessions*Number($('turns').value)}개 내담자 턴`;return;
    }
    if(matrix){const p=chosen().length,c=checked('matrix-clients').length,s=checked('matrix-counselors').length,t=Number($('turns').value),n=Number($('fork-turn').value);
      $('estimate').textContent=`내담자 ${c}종 × 상담사 ${s}종 = ${c*s}개 배치 · 프로필 ${p}개 · 총 ${c*s*p*3}개 세션 / ${c*s*p*((n-1)+2*(t-n+1))}개 내담자 턴. 전체 조합에서 최대 ${$('concurrency').value}개 프로필 흐름을 동시에 실행합니다.`;return;}
    if(compare()){const p=chosen().length,t=Number($('turns').value),n=Number($('fork-turn').value);
      $('estimate').textContent=`${p}개 프로필 × (공통 구간 1 + 갈래 2) = ${p*3}개 세션 / 프로필당 공통 ${n-1}턴 + 갈래마다 ${t-n+1}턴 / 총 ${p*((n-1)+2*(t-n+1))}개 내담자 턴`;return;}
    const count=chosen().length*versions().length;$('estimate').textContent=`${chosen().length}개 프로필 × ${versions().length}개 조건 = ${count}개 대화 / 총 ${count*Number($('turns').value)}개 내담자 턴`;}
  function drawProfiles(){
    $('profiles').replaceChildren();
    for(const p of profiles){const l=node('label','');l.className='check';const c=document.createElement('input');c.type='checkbox';c.value=p.filename;c.disabled=!!p.error;c.checked=!p.error;
      l.append(c,node('span',p.error?`${p.filename} · ${p.error}`:`${p.profile_id} · ${p.belief}`));if(p.error)l.classList.add('bad');$('profiles').append(l);}
    $('profile-summary').textContent=`${profiles.length}개 파일 · 사용 가능 ${profiles.filter(p=>!p.error).length}개`;estimate();
  }
  async function scan(){const d=await api('/api/profile_batch/profiles?directory='+encodeURIComponent($('directory').value));profiles=d.profiles;scanned=d.directory;$('directory').value=scanned;drawProfiles();const previous=draft.data.profileSelection;if(previous?.directory===scanned)draft.checks('profiles',previous.files);estimate();saveSettings();}
  function picker(){
    for(const option of $('jobs').options)option.disabled=!!option.value&&monitors.has(option.value);
    $('add-job').disabled=!$('jobs').value||monitors.has($('jobs').value);
    $('empty-jobs').hidden=!!monitors.size;
  }
  async function list(){
    const data=await api(apiRoot+'/list'),selected=$('jobs').value;
    $('jobs').replaceChildren(new Option('작업 선택',''),...data.jobs.map(j=>new Option(
      `${j.id} · ${labels[j.status]||j.status} · ${new Date(j.created_at).toLocaleString('ko-KR')}`,j.id)));
    $('jobs').value=selected;picker();
  }
  function saveWatchlist(){if(!embedded)localStorage.setItem(watchKey,JSON.stringify([...monitors.keys()]));}
  function mount(id){
    if(monitors.has(id))return monitors.get(id);
    const card=$('monitor-template').content.firstElementChild.cloneNode(true);
    const field=name=>card.querySelector('[data-field="'+name+'"]');
    card.dataset.job=id;
    field('job-title').textContent=id;
    field('remove').hidden=embedded;
    field('remove').onclick=()=>{monitors.delete(id);card.remove();saveWatchlist();picker();};
    $('monitors').prepend(card);
    const monitor=jobControls(id,card,field);
    monitors.set(id,monitor);saveWatchlist();picker();return monitor;
  }
  function jobControls(id,card,field){
    let job=null,busy=false,request=0,routingDirty=false,routingRevision=null;
    const currentServers=serverRows(field('pool-editor'),()=>{routingDirty=true;drawRouting();});
    currentServers.setLocal(options.vllm_url);
    let executionDirty=false;
    function drawExecution(){
      const e=job?.execution;field('execution-panel').hidden=!e;if(!e)return;
      if(!executionDirty){field('execution-limit').value=e.limit;}
      const child=!matrix&&!!job.group_id;
      field('execution-limit').disabled=child||busy;field('apply-concurrency').disabled=child||busy;
      field('execution-status').textContent=`적용 한도 ${e.limit} · 발화 진행 중 ${e.active} · 한도 대기 ${e.waiting} · 시작 대기 세션 ${e.queued}${e.draining?' · 기존 발화 저장 후 축소 중':''}${executionDirty?' · 편집 중: 적용 또는 재개를 누르세요.':''}${child?' · 변경은 조합 작업 묶음에서 하세요.':''}`;
    }
    function executionLimit(){const text=field('execution-limit').value.trim(),value=Number(text);if(!text||!Number.isInteger(value)||value<1)throw Error('최대 동시생성 수는 1 이상의 정수입니다.');return value;}
    function drawRouting(){
      const r=job?.routing;field('routing-panel').hidden=!r;if(!r)return;
      const child=!matrix&&!!job.group_id;currentServers.disable(child||busy);field('apply-servers').disabled=child;field('reset-servers').disabled=child;
      if(!routingDirty&&routingRevision!==r.revision){currentServers.set(r.servers);routingRevision=r.revision;routingDirty=false;}
      field('routing-status').textContent=`적용 목록 v${r.revision} · 서버 ${r.servers.length}개 · 호출 대기 ${r.waiting}개${r.all_unavailable?' · 전체 서버 장애: 자동 복구 대기 중':''}${routingDirty?' · 편집 중: 적용 버튼을 누르세요.':''}${child?' · 서버 변경은 조합 작업 묶음에서 하세요.':''}`;
      const table=document.createElement('table'),head=document.createElement('tr');for(const title of ['주소','처리 중 / 한도','상태','성공 / 장애'])head.append(node('th',title));table.append(head);
      for(const s of r.servers){const tr=document.createElement('tr');const status=s.status==='cooldown'?`장애 · ${s.retry_in}초 후 재시도`:s.status==='busy'?'한도 도달':s.successes?'호출 가능':'호출 대기';
        for(const text of [s.url,`${s.active} / ${s.limit}`,status,`${s.successes} / ${s.failures}`])tr.append(node('td',text));tr.title=s.last_error;table.append(tr);}field('routing-rows').replaceChildren(table);
    }
    function drawMatrix(){
      const running=['running','stopping'].includes(job.status);
      const settings=job.children[0]?.options;
      const design=settings?(settings.compare_design==='independent'?'1턴부터 독립 생성':settings.fork_turn+'턴부터 분기'):'';
      field('status').textContent=`${labels[job.status]||job.status} · ${job.children.length}개 조합 · ${design} · 전체 동시생성 ${job.concurrency} · 성공 세션 ${job.succeeded}/${job.total} · 오류 ${job.failed}${job.error?' · '+job.error:''}`;
      for(const [prefix,done,total,percent] of [['turn',job.completed_turns,job.total_turns,job.turn_percent],['job',job.finished,job.total,job.finished_percent]]){
        field(prefix+'-progress').value=percent;field(prefix+'-progress-text').textContent=`${done} / ${total} (${percent}%)`;}
      field('stop').disabled=!running||job.status==='stopping';field('resume').disabled=running||job.succeeded===job.total||job.can_resume===false;
      field('output').textContent='작업 묶음: '+job.output_path;
      const focused=document.activeElement?.dataset?.batch;field('rows').replaceChildren();
      for(const child of job.children){const tr=document.createElement('tr');
        for(const text of [child.id,`${child.client} × ${child.counselor}`,`${child.completed_turns}/${child.total_turns}`,labels[child.status]||child.status,`성공 ${child.succeeded}/${child.total} · 오류 ${child.failed}`])tr.append(node('td',text));
        const td=document.createElement('td'),button=node('button','배치 상세');button.dataset.batch=child.id;button.onclick=()=>{
          $('detail-title').textContent=child.id+' · '+child.client+' × '+child.counselor;
          const frame=document.createElement('iframe');frame.title='배치 상세';frame.src='/batch?embedded=1&job='+encodeURIComponent(child.id);frame.className='batch-detail-frame';
          $('detail-body').replaceChildren(frame);$('detail').showModal();};td.append(button);tr.append(td);field('rows').append(tr);if(focused===child.id)button.focus({preventScroll:true});}
    }
    function draw(){
      if(!job)return;drawExecution();drawRouting();
      const versions=matrix&&job.children.length===1?[job.children[0].client,job.children[0].counselor]:[];
      field('job-title').textContent=versions.length?id+' · '+versions.join(' × '):id;
      const option=[...$('jobs').options].find(o=>o.value===id);
      if(option)option.textContent=`${id} · ${labels[job.status]||job.status} · ${new Date(job.created_at).toLocaleString('ko-KR')}`;
      if(matrix){drawMatrix();return;}const running=['running','stopping'].includes(job.status);
      field('status').textContent=`${labels[job.status]||job.status} · 대화당 ${job.options.turns}턴${job.mode==='compare'?(job.options.compare_design==='independent'?' · 1턴부터 독립 생성':` · ${job.options.fork_turn}턴부터 분기`):''} / 병렬 ${job.options.concurrency}개 · 성공 ${job.succeeded}/${job.total}개 · 오류 ${job.failed}개${job.error?' · '+job.error:''}`;
      field('turn-progress').value=job.turn_percent;field('turn-progress-text').textContent=`${job.completed_turns} / ${job.total_turns} (${job.turn_percent}%)`;
      field('job-progress').value=job.finished_percent;field('job-progress-text').textContent=`${job.finished} / ${job.total} (${job.finished_percent}%)`;
      field('stop').disabled=!running||job.status==='stopping';field('resume').disabled=running||job.succeeded===job.total||!!job.group_id;
      field('output').textContent='작업 저장 위치: '+job.output_path;
      const focused=document.activeElement?.dataset?.session;
      field('rows').replaceChildren();
      for(const r of job.rows){const tr=document.createElement('tr');
        for(const text of [r.profile_id,r.version+branchLabel(r),`${r.completed_turns}/${r.target_turns??job.options.turns}`,labels[r.status]||r.status,r.phase+(r.retry_count?` · 재시도 ${r.retry_count}회`:'')+(r.error?' · '+r.error:'')])tr.append(node('td',text));
        if(r.status==='failed')tr.classList.add('bad');const td=document.createElement('td'),button=node('button','대화·내면');button.disabled=!r.session_id;button.dataset.session=r.session_id||'';button.onclick=()=>detail(r).catch(error);td.append(button);tr.append(td);field('rows').append(tr);
        if(focused&&focused===r.session_id)button.focus({preventScroll:true});}
    }
    async function detail(row){
      const data=await api(`/api/profile_batch/detail?id=${job.id}&session_id=${encodeURIComponent(row.session_id)}`);
      $('detail-title').textContent=`${row.profile_id} · ${row.version}${branchLabel(row)} · ${row.session_id}`;$('detail-body').replaceChildren();
      const session=data.session,first=session.initial_public_count??1,fork=session.compare?.parent_session?first+session.compare.common_steps:-1;
      session.public_dialogue.forEach((m,i)=>{
        if(i===fork){const d=node('p',`여기부터 분기 · ${options?.compare?.branches?.[session.compare.branch]||session.compare.branch} (공통 세션 ${session.compare.parent_session})`);d.className='divider';$('detail-body').append(d);}
        const p=node('p',(m.role==='client'?'내담자: ':'상담사: ')+m.content);p.className='speech';$('detail-body').append(p);
        const mark=session.steps[i-first]?.revisit;
        if(mark?.is_revisit){const q=node('p',mark.valid?`되짚기 표시 · 내담자 ${mark.client_turn}턴 · "${mark.quote}"${mark.quote_found?'':' · 인용이 원문과 다름'}`:'되짚기 표시 · 가리킨 턴이 올바르지 않음');q.className='mark';$('detail-body').append(q);}
        const note=session.steps[i-first]?.rupture;
        if(note){const parts=[];
          if(note.explore.is_explore)parts.push(note.explore.valid?`균열 탐색 · 내담자 ${note.explore.client_turn}턴 (간격 ${note.explore.gap}${note.explore.noted?'':' · 메모에 없던 턴'})`:'균열 탐색 · 가리킨 턴이 올바르지 않음');
          if(note.check?.is_check)parts.push(note.check.valid?`개입 확인 · 상담사 ${note.check.counselor_turn}턴 발화 (간격 ${note.check.gap})`:'개입 확인 · 가리킨 턴이 올바르지 않음');
          if(note.marker.found)parts.push(note.marker.valid?`물러남 표지 메모 · 내담자 ${note.marker.client_turn}턴 · ${note.marker.kind} · "${note.marker.quote}"${note.marker.quote_found?'':' · 인용이 원문과 다름'}`:'물러남 표지 메모 · 기록이 올바르지 않음');
          if(note.observer)parts.push(`관찰 담당 권고 · ${note.observer.recommend}${note.observer.target_turn?' '+note.observer.target_turn+'턴':''}${note.observer.followed?'':' · 따르지 않음'}`);
          const q=node('p',[`상담사 기록 · ${note.move}`,...parts].join(' / '));q.className='mark';$('detail-body').append(q);}
      });
      for(const r of data.records){const d=document.createElement('details');d.append(node('summary',`${r.turn}턴 · 내면·선택 특성·실제 주입 기록`),node('pre',JSON.stringify(r,null,2)));$('detail-body').append(d);}
      $('detail').showModal();
    }
    function feedback(message){
      field('card-error').hidden=!message;field('card-error').textContent=message;
    }
    async function refresh(){
      if(busy)return;
      const serial=++request;
      try{
        const result=await api(apiRoot+'/job?id='+encodeURIComponent(id));
        if(serial===request&&card.isConnected){job=result;draw();if(readFailed)feedback('');readFailed=false;}
      }catch(e){if(serial===request){readFailed=true;feedback(e.message);}}
    }
    let readFailed=false;
    async function change(path,values){
      if(busy)return;
      busy=true;request++;readFailed=false;feedback('');
      card.inert=true;
      try{
        job=await api(apiRoot+'/'+path,{id,...values()});
        if(path==='start'&&legacyServer&&lastStopTime)await activity(true);
        if(path==='servers'||path==='start'){routingDirty=false;routingRevision=null;}
        if(path==='concurrency'||path==='start')executionDirty=false;
      }catch(e){feedback(e.message);}
      finally{busy=false;card.inert=false;draw();}
    }
    field('resume').onclick=()=>change('start',()=>({model_servers:currentServers.value(),concurrency:executionLimit()}));
    field('execution-limit').oninput=()=>{executionDirty=true;drawExecution();};
    field('apply-concurrency').onclick=()=>change('concurrency',()=>({concurrency:executionLimit()}));
    field('apply-servers').onclick=()=>change('servers',()=>({model_servers:currentServers.value()}));
    field('reset-servers').onclick=()=>{routingDirty=false;routingRevision=null;drawRouting();};
    field('stop').onclick=()=>change('stop',()=>({}));
    return {refresh,start:()=>change('start',()=>({})),show(result){job=result;draw();}};
  }

  async function action(fn){
    if(busy)return;busy=true;error(null);$('settings').disabled=true;
    try{await fn();}catch(e){error(e);}finally{busy=false;$('settings').disabled=false;}
  }
  $('scan').onclick=()=>action(scan);
  for(const [id,n] of [['select-all',Infinity],['select-20',20],['select-none',0]])$(id).onclick=()=>{let count=0;for(const c of $('profiles').querySelectorAll('input'))c.checked=!c.disabled&&count++<n;estimate();saveSettings();};
  $('settings').addEventListener('input',()=>{estimate();saveSettings();});
  $('settings').addEventListener('change',saveSettings);
  $('compare-design').onchange=()=>{drawDesign();estimate();};
  $('mode').onchange=()=>{drawDesign();
    if(compare()){$('counselor').value=options.compare.counselor;$('counselor').onchange();}estimate();};
  $('counselor').onchange=()=>{const c=options.counselors.find(c=>c.id===$('counselor').value);$('counselor-prompt').value=c.system_prompt;const conditions=c.intervention_conditions||[];$('intervention-setting').hidden=!conditions.length;$('intervention').replaceChildren(...conditions.map(x=>new Option(x.label,x.id)));if(conditions.length)$('intervention').value=c.default_intervention_condition;};
  $('create').onclick=()=>action(async()=>{
    saveSettings();
    if($('directory').value!==scanned)throw Error('변경한 프로필 폴더를 먼저 확인하세요.');
    const seed=$('seed').value.trim();
    const servers=newServers.value();
    if(seed&&(!Number.isInteger(Number(seed))||Number(seed)<0))throw Error('Seed는 0 이상의 정수입니다.');
    const body={profile_directory:scanned,filenames:chosen(),mode:compare()?'compare':'versions',...(compare()?{compare_design:$('compare-design').value,...(independent()?{}:{fork_turn:Number($('fork-turn').value)}),compare_version:$('mode').value.slice(8)}:{versions:versions()}),turns:Number($('turns').value),
      concurrency:Number($('concurrency').value),retries:Number($('retries').value),opening:$('opening').value,
      counselor_version:$('counselor').value,counselor_system_prompt:$('counselor-prompt').value,
      model:$('model').value,vllm_url:servers[0].url,model_servers:servers,thinking_mode:$('thinking').value,
      input_char_limit:Number($('input-limit').value),...(!$('intervention-setting').hidden?{counselor_intervention_condition:$('intervention').value}:{}),
      generation:{...options.generation,temperature:Number($('temperature').value),max_tokens:Number($('max-tokens').value),seed:seed?Number(seed):null}};
    if(matrix){body.clients=checked('matrix-clients');body.counselors=checked('matrix-counselors');body.counselor_conditions=Object.fromEntries([...$('matrix-counselors').querySelectorAll('select')].map(e=>[e.dataset.version,e.value]));delete body.counselor_system_prompt;}
    const created=await api(apiRoot+'/create',body),monitor=mount(created.id);
    monitor.show(created);await monitor.start();await list();
  });
  $('jobs').onchange=picker;
  $('add-job').onclick=()=>mount($('jobs').value).refresh();
  $('reload').onclick=()=>action(list);
  $('close-detail').onclick=()=>$('detail').close();
  $('detail').onclose=()=>$('detail-body').replaceChildren();

  const stopKey='generation-stop-status';
  const savedStop=sessionStorage.getItem(stopKey)||'';
  let draining=savedStop==='stopping',lastStopTime=draining?'':savedStop;
  let activityRequest=0,legacyServer=false;
  function stopStatus(state,message){
    $('all-status').dataset.state=state;
    if($('all-status').textContent!==message)$('all-status').textContent=message;
  }
  // A running process serves new static files before it can load new Python routes.
  async function legacyActivity(){
    const [matrixList,batchList]=await Promise.all([api('/api/batch_matrix/list'),api('/api/profile_batch/list')]);
    const children=new Set(matrixList.jobs.flatMap(group=>group.batches));
    const active=job=>['running','stopping'].includes(job.status);
    return {groups:matrixList.jobs.filter(active).map(j=>j.id),
      standalone:batchList.jobs.filter(j=>active(j)&&!children.has(j.id)).map(j=>j.id)};
  }
  function showActivity(result){
    const count=result.groups.length+result.standalone.length;
    if(count&&lastStopTime){lastStopTime='';sessionStorage.removeItem(stopKey);}
    if(draining&&!count){
      draining=false;
      lastStopTime=new Date().toLocaleTimeString('ko-KR',{timeZone:'Asia/Seoul'});
      sessionStorage.setItem(stopKey,lastStopTime);
    }
    $('stop-all').disabled=stoppingAll||(!legacyServer&&!count);
    if(draining)stopStatus('stopping',`전체 배치 중단 중 · 남은 작업 ${count}개`);
    else if(lastStopTime)stopStatus('complete',`전체 배치 중단 완료 · ${lastStopTime} 확인 · 실행 중인 작업 0개`);
    else stopStatus('idle',`서버에서 실행 중인 생성 작업 ${count}개`);
  }
  async function activity(checkSaved=false){
    if(embedded||stoppingAll||(legacyServer&&!draining&&!checkSaved))return;
    const serial=++activityRequest;
    try{
      const result=legacyServer?await legacyActivity():await api('/api/batch_matrix/activity');
      if(serial===activityRequest)showActivity(result);
    }catch(e){
      if(serial!==activityRequest)return;
      if(!legacyServer&&e.message==='지원하지 않는 조합 작업 경로입니다.'){
        legacyServer=true;$('stop-all').disabled=false;
        if(draining||lastStopTime)await activity(true);
        else stopStatus('idle','전체 중단 시 실행 중인 작업을 조회합니다.');
      }else stopStatus('unknown','실행 상태 확인 중 · 서버 응답을 다시 기다립니다.');
    }
  }
  $('stop-all').onclick=async()=>{
    if(stoppingAll||!confirm('이 서버에서 실행 중인 모든 대량생성 작업을 중단할까요? 화면에 추가하지 않은 작업도 포함됩니다.'))return;
    stoppingAll=true;activityRequest++;$('stop-all').disabled=true;
    stopStatus('stopping','전체 배치 중단 중 · 서버에 중단을 요청하고 있습니다.');
    try{
      let result;
      if(legacyServer){
        result=await legacyActivity();
        const requests=[...result.groups.map(id=>api('/api/batch_matrix/stop',{id})),
          ...result.standalone.map(id=>api('/api/profile_batch/stop',{id}))];
        const outcomes=await Promise.allSettled(requests);
        const failed=outcomes.find(outcome=>outcome.status==='rejected');
        if(failed)throw failed.reason;
      }else result=await api('/api/batch_matrix/stop_all',{});
      lastStopTime='';draining=true;sessionStorage.setItem(stopKey,'stopping');
      const count=result.groups.length+result.standalone.length;
      stopStatus('stopping',count?`전체 배치 중단 중 · 남은 작업 ${count}개`:'전체 배치 중단 중 · 종료 상태 확인 중');
    }catch(e){stopStatus('unknown','전체 중단 요청 확인 실패 · 실행 상태를 확인하세요.');error(e);}
    finally{stoppingAll=false;if(legacyServer)$('stop-all').disabled=false;await activity();}
  };
  async function poll(){
    try{await Promise.all([activity(),...[...monitors.values()].map(m=>m.refresh())]);}
    finally{setTimeout(poll,1500);}
  }
  action(async()=>{
    options=await api('/api/profile_batch/options');$('directory').value=options.profile_directory;$('opening').value=options.opening;
    if(matrix){for(const [id,items] of [['matrix-clients',options.compare.versions],['matrix-counselors',options.counselors]]){
      for(const spec of items){const label=node('label','');label.className='check';const box=document.createElement('input');box.type='checkbox';box.value=spec.id;
        box.checked=id==='matrix-clients'?spec.id==='Q3cm':spec.id===options.compare.counselor;label.append(box,node('span',spec.label));$(id).append(label);
        if(spec.intervention_conditions){const select=document.createElement('select');select.dataset.version=spec.id;select.setAttribute('aria-label',spec.id+' 개입 조건');select.replaceChildren(...spec.intervention_conditions.map(x=>new Option(x.label,x.id)));select.value=spec.default_intervention_condition;$(id).append(select);}}
      for(const all of [true,false]){$(id+(all?'-all':'-none')).onclick=()=>{$(id).querySelectorAll('input').forEach(c=>c.checked=all);estimate();saveSettings();};}}
    }
    const previousMode=$('mode').value;
    $('mode').replaceChildren(new Option('독립 대화 · 내면 제공/미제공','versions'),
      ...(options.compare.versions||[options.compare.version]).map(v=>new Option('제공·미제공 비교 · '+v.label,'compare:'+v.id)));
    if([...$('mode').options].some(o=>o.value===previousMode))$('mode').value=previousMode;
    newServers.setLocal(options.vllm_url);newServers.set(restoredServers());
    modelPicker($('model')).presets(options.models, draft.data.fields?.model ?? options.model);
    $('temperature').value=options.generation.temperature;$('max-tokens').value=options.generation.max_tokens;
    $('counselor').replaceChildren(...options.counselors.map(c=>new Option(c.label,c.id)));$('counselor').value=options.compare.counselor;$('counselor').onchange();
    $('fork-turn').value=options.compare.fork_turn;
    if(draft.data.fields?.mode?.startsWith('compare:cm'))draft.data.fields.mode='compare:'+currentClient(draft.data.fields.mode.slice(8));
    draft.restore(['mode','counselor']);$('counselor').onchange();draft.restore();
    drawDesign();
    if(matrix){draft.checks('matrix-clients',Array.isArray(draft.data.clients)?draft.data.clients.map(currentClient):undefined);draft.checks('matrix-counselors',draft.data.counselors);
      for(const e of $('matrix-counselors').querySelectorAll('select')){const value=draft.data.conditions?.[e.dataset.version];if([...e.options].some(o=>o.value===value))e.value=value;}}
    try{await scan();}catch(e){error(e);}ready=true;estimate();
    await list();
    const requested=new URLSearchParams(location.search).get('job');
    let saved=[];
    if(!embedded){
      try{saved=JSON.parse(localStorage.getItem(watchKey))??[localStorage.getItem(storageKey)];}catch(_){}
    }
    const ids=new Set([...(Array.isArray(saved)?saved:[]),requested]);
    const available=new Set([...$('jobs').options].map(o=>o.value));
    for(const id of ids)if(id&&available.has(id))mount(id);
    await Promise.all([...monitors.values()].map(m=>m.refresh()));
    if(embedded){
      document.querySelector('body>header').hidden=true;document.querySelector('main>section').hidden=true;
      $('monitor-toolbar').hidden=$('all-status').hidden=true;
    }
  }).then(poll);
})();

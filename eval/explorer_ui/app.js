'use strict';
const el = id => document.getElementById(id);
const fields = {batch:'생성 배치',client:'내담자 버전',counselor:'상담사 버전',branch:'내면기록 조건',generation_complete:'대화 생성 상태'};
const names = {provided:'제공',withheld:'미제공',consistent_provided:'제공 일치 승',weak_provided:'제공 약한 승',consistent_tie:'양순서 무승부',order_flipped_tie:'순서 뒤집힘',weak_withheld:'미제공 약한 승',consistent_withheld:'미제공 일치 승',shared:'공통',True:'완성',False:'부분 생성',unknown:'미기록'};
const units = {rate:'%',score:'점',score2:'점',count:'건',turns:'턴',tokens:'토큰'};
const state = {runs:[],areas:{},meta:null,rows:[],request:0,detail:0,selected:null};
const selection = {};
const filterValues = {};
const checkedValues = {};
const optionLabel = id => el(id).querySelector('input:checked')?.parentElement.textContent ?? '';
const scope = () => ['scope','scope_strict'].includes(state.meta?.area);
const pairwise = () => ['6','area_final_pairwise'].includes(state.meta?.area);
const unit = () => scope() ? 'rate' : state.meta?.metrics[selection.metric]?.unit;
function node(tag,text,cls) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function choices(select, entries, previous) {
  select.replaceChildren(...entries.map(([value,label]) => new Option(label,value)));
  if (entries.some(([v]) => v === previous)) select.value = previous;
}
function checkbox(value, label, checked, onChange) {
  const wrapper=node('label',undefined,'choice'), input=node('input');
  input.type='checkbox'; input.value=value; input.checked=checked;
  input.onchange=()=>onChange(input);
  wrapper.append(input,document.createTextNode(label));
  return wrapper;
}
function singleChoice(id, entries, previous) {
  selection[id]=entries.some(([v])=>v===previous)?previous:entries[0]?.[0];
  el(id).replaceChildren(...entries.map(([value,label])=>checkbox(value,label,value===selection[id],input=>{
    input.checked=true;
    if (selection[id]===value) return;
    for (const other of el(id).querySelectorAll('input')) other.checked=other===input;
    selection[id]=value;
    if (id==='axis') pickAxis(); else loadPoints();
  })));
}
function renderFilters(rows,preserve) {
  const blocks=[];
  for (const [key,label] of Object.entries(fields)) {
    const values=[...new Set(rows.map(r=>r[key]||'unknown'))].sort();
    const oldValues=filterValues[key]??[];
    const oldChecked=checkedValues[key];
    const selected=new Set(values.filter(v=>!preserve || !oldValues.includes(v) || oldChecked?.has(v)));
    filterValues[key]=values;
    checkedValues[key]=selected;
    const box=node('fieldset');
    box.id='filter-'+key;
    box.append(node('legend',key==='branch' && pairwise()?'스왑 판정':label));
    for (const value of values) box.append(checkbox(value,names[value]??value,selected.has(value),input=>{
      if (input.checked) selected.add(value); else selected.delete(value);
      state.selected=null; draw();
    }));
    blocks.push(box);
  }
  el('filters').replaceChildren(...blocks);
}
async function api(route, params={}) {
  const response = await fetch('/api/'+route+'?'+new URLSearchParams(params));
  if (!response.ok) throw Error('저장된 결과를 읽을 수 없습니다 (HTTP '+response.status+').');
  return response.json();
}
function format(value) {
  if (value === null) return 'N/A';
  const u = unit();
  const n = u === 'rate' ? value*100 : value;
  return n.toLocaleString('ko-KR',{maximumFractionDigits:u==='rate'?1:2})+(units[u]??'');
}
function refreshRuns() {
  const candidates = state.runs.filter(r=>r.area===el('area').value);
  choices(el('run'),candidates.map(r=>[r.id,r.id]));
  return loadRun();
}
async function loadRun() {
  const request = ++state.request;
  clearView(); state.meta = null;
  try {
    const meta = await api('meta',{run:el('run').value});
    if (request !== state.request) return;
    state.meta = meta;
    el('scope').hidden = !scope();
    if (scope()) {
      singleChoice('axis',Object.entries(meta.axes).map(([k,v])=>[k,v.label]));
      singleChoice('kind',Object.entries(meta.kinds));
      singleChoice('window',Object.entries(meta.windows));
    } else {
      const axes = [...new Set(Object.values(meta.metrics).map(v=>v.axis))];
      singleChoice('axis',axes.map(v=>[v,v]));
    }
    await pickAxis(false);
  } catch (e) {if (request===state.request) el('status').textContent=e.message;}
}
function pickAxis(preserve=true) {
  if (!state.meta) return;
  const a = selection.axis;
  if (scope()) {
    singleChoice('metric',Object.entries(state.meta.axes[a].categories));
    const allowCommon = ['occurrence','frequency','initiator'].includes(a);
    singleChoice('window',Object.entries(state.meta.windows).filter(([k])=>allowCommon || k!=='common_once'),selection.window);
  } else {
    singleChoice('metric',Object.entries(state.meta.metrics).filter(([,v])=>v.axis===a).map(([k,v])=>[k,v.label]));
  }
  return loadPoints(preserve);
}
function clearView() {
  el('status').textContent='결과를 불러오는 중…';
  for (const id of ['heading','guide','coverage','context','groups','docs']) el(id).replaceChildren();
  el('hypothesis').hidden=true;
  el('list').hidden=true; state.selected=null; state.rows=[];
  if (el('detail').open) el('detail').close();
}
async function loadPoints(preserve=true) {
  if (!state.meta) return;
  const request=++state.request;
  clearView();
  const params={run:el('run').value,metric:selection.metric};
  if (scope()) Object.assign(params,{axis:selection.axis,category:params.metric,kind:selection.kind,window:selection.window});
  try {
    const rows=await api('points',params);
    if (request!==state.request) return;
    state.rows=rows;
    renderFilters(rows,preserve);
    el('status').textContent='';
    draw();
  } catch (e) {if (request===state.request) el('status').textContent=e.message;}
}
function summarize(rows) {
  const valid=rows.filter(r=>r.value!==null);
  if (scope()) {
    const n=rows.reduce((sum,r)=>sum+r.n,0), d=rows.reduce((sum,r)=>sum+r.d,0);
    return {n,d,value:d?n/d:null};
  }
  return {n:valid.length,d:rows.length,value:valid.length?valid.reduce((sum,r)=>sum+r.value,0)/valid.length:null};
}
function compareGroups(rows, avgClient, avgCounselor) {
  const groups=new Map();
  for (const r of rows) {
    const parts=[avgClient?'내담자 평균':r.client,avgCounselor?'상담사 평균':r.counselor];
    if (el('split-batch').checked) parts.push(r.batch);
    const key=JSON.stringify(parts);
    if (!groups.has(key)) groups.set(key,{key,label:parts.join(' × '),branches:new Map()});
    const branches=groups.get(key).branches;
    if (!branches.has(r.branch)) branches.set(r.branch,[]);
    branches.get(r.branch).push(r);
  }
  for (const group of groups.values()) {
    for (const [branch, samples] of group.branches) {
      const totals=summarize(samples);
      const combinations=new Map();
      for (const r of samples) {
        const key=JSON.stringify([r.client,r.counselor]);
        if (!combinations.has(key)) combinations.set(key,[]);
        combinations.get(key).push(r);
      }
      const validValues=[...combinations.values()].map(rs=>summarize(rs).value).filter(v=>v!==null);
      group.branches.set(branch,{...totals,key:JSON.stringify([group.key,branch]),branch,label:group.label,rows:samples,
        value:validValues.length?validValues.reduce((a,b)=>a+b,0)/validValues.length:null,
        validVersions:validValues.length,versions:combinations.size});
    }
  }
  return [...groups.values()].sort((a,b)=>a.label.localeCompare(b.label));
}
function renderCondition(branch, result, chart, max, denominator, averaging) {
  const box=node('div',undefined,'condition '+branch);
  box.append(node('span',names[branch]??branch,'conditionName'));
  if (!result) {
    box.append(node('span','관측 대화 없음','missing'));
    return box;
  }
  const btn=node('button',format(result.value),'readValue');
  btn.title='집계에 포함된 대화와 근거 보기';
  btn.setAttribute('aria-label',result.label+' '+names[branch]+' '+format(result.value)+' 근거 보기');
  btn.onclick=()=>{state.selected=result.key;draw();el('list').scrollIntoView({block:'nearest'});};
  box.append(btn);
  if (state.selected===result.key) box.classList.add('active');
  if (result.value!==null && chart==='bar') {
    const track=node('div',undefined,'track'),bar=node('i',undefined,'fill');
    bar.style.width=Math.min(100,100*result.value/max)+'%';
    track.append(bar);box.append(track);
  } else if (result.value!==null && chart==='pie') {
    const pie=node('div',undefined,'pie');
    pie.style.setProperty('--share',(100*result.value)+'%');
    pie.setAttribute('aria-hidden','true');box.append(pie);
  }
  box.append(node('small',denominator+' '+result.n+' / '+result.d));
  if (averaging) box.append(node('small','유효 조합 '+result.validVersions+' / '+result.versions));
  return box;
}
// These expectations describe the research hypothesis; they never use observed results.
const areaPurpose = {
  area_final_single:'내담자(내면·공개)·상담사(HSS/TCCS)·대화상호작용(협의/3RS/EXP) 3대축을 넓은 1~5점 스펙트럼으로 통합 평가합니다.',
  area_final_pairwise:'같은 프로필의 제공/미제공 대화를 3대축 9개 차원에서 AB/BA 양순서 블라인드 대칭 비교합니다.',
  '1':'내면과 발화가 어긋나는 상황이 생기고, 과거 경험이 후속 선택에 반영되는지 봅니다.',
  '2':'공통 구간에서 생긴 경험이 분기 뒤 유지·변화하면서 공개 선택에 이어지는지 봅니다.',
  '3':'시간이 지나면서 내담자가 선택을 재검토하고 상담사와 주고받는 반응이 어떻게 달라지는지 봅니다.',
  '6':'같은 두 대화를 순서만 바꾸어 비교하고, 두 판정의 일치 여부를 봅니다.',
  '5':'전체 대화에서 내면 경험의 연속성과 공개 상담의 경계 조율·진전을 따로 봅니다.',
  '4':'과거 내면의 연속성이 현재 판단과 공개 발화 중 어디까지 이어지는지 봅니다.',
  scope_strict:'후반에 도달한 장면에서 구체적인 조건과 상대의 판단이 연결됐는지 봅니다.',
  real_strict:'상담사의 구체적 확인과 실제 진행 조정을 구분합니다.',
  real:'공개 발화에서 내담자의 선택과 상담사의 후속 행동이 이전 맥락에 근거하는지 봅니다.',
  scope:'상담 상황이 얼마나 자주 열리고 같은 사안이 어디까지 이어지는지 봅니다.'
};
const higher='제공 > 미제공', lower='제공 < 미제공', neutral='정해진 방향 없음';
const expectations=new Map();
function register(keys,direction,extent,meaning) {
  for (const key of keys.split(' ')) expectations.set(key,{direction,extent,meaning});
}
register('reflection private_reflection grounding maintained_grounding changed_grounding',higher,'내면 연속성','과거 경험을 근거로 현재의 유지·변화 또는 선택을 더 구체적으로 설명합니다.');
register('expectation_linked expect_link',higher,'내면 연속성','과거 예상, 실제 상담사 반응, 이후 판단이 더 자주 연결됩니다.');
register('expectation_unlinked',lower,'내면 연속성','예상을 확인할 기회가 있었지만 후속 판단과의 연결을 찾기 어려운 장면이 줄어듭니다.');
register('reconsider_2 reconsideration_2',higher,'내면 연속성','공개하거나 계속 보류하기 전에 과거의 이유와 지금 상황을 더 자주 대조합니다.');
register('reconsider_0 reconsideration_0',lower,'내면 연속성','보류 이유를 재검토한 근거가 없는 장면이 줄어듭니다.');
register('ever_unsupported unsupported_replacement carry_conflict carry_weak spread_ungrounded repeat_unexamined unexamined_run',lower,'내면 연속성','과거 경험과의 충돌, 근거가 부족한 적용이나 반복이 줄어드는 방향입니다.');
register('speech_supported indirect',higher,'공개 발화','과거 경험과 실제 발화 선택 사이의 연결이 더 자주 관찰됩니다. 조건부 수용이나 간접 표현도 연결될 수 있습니다.');
register('intention_conflict',lower,'공개 발화','내담자가 의도한 선택과 실제 발화 사이의 설명되지 않는 충돌이 줄어듭니다.');
register('expectation_maintained expectation_revised expect_maintained expect_updated maintained grounded_change',neutral,'내면 연속성','유지와 변화 모두 이전 경험과 이후 상호작용으로 설명될 수 있습니다. 변화 방향보다 그 근거를 확인합니다.');
register('partial_delay full_delay explore_delay change_delay first_change_lag adjust_delay',neutral,'전개 속도','빠르거나 늦은 쪽에 우위를 두지 않습니다. 전환 전후의 근거와 실제로 관찰된 구간을 함께 봅니다.');
register('carry_relevant',higher,'내면 연속성','과거 경험을 사용한 장면에서 그 경험과 현재 상황 사이의 관련 근거가 더 자주 보입니다.');
register('inner_only',neutral,'내면 연속성','경험이 내면에서만 이어진 비율입니다. 공개 발화와의 연결 비율을 함께 봅니다.');
register('trait_inner_specific trait_inner_3',higher,'내면의 특성 반영','선택된 프로필 특성이 내면 판단에 구체적으로 연결됩니다. 기록 활용에 대한 간접 근거입니다.');
register('trait_public_specific trait_public_3',higher,'공개 발화','선택된 프로필 특성이 공개 표현에 구체적으로 연결됩니다. 기록 활용에 대한 간접 근거입니다.');
for (const [key,extent] of [['client_context','공개 발화'],['client_change','공개 발화'],['counselor_uptake','상담사와의 상호작용']]) {
  const meaning=key==='counselor_uptake'?'내담자가 드러낸 반응에 맞춰 상담사가 질문이나 진행 방식을 구체적으로 조정합니다.':'앞선 공개 대화에서 현재 내담자의 선택이나 변화에 이르는 근거가 드러납니다.';
  register(key+'_score '+key+'_level_2',higher,extent,meaning);
  register(key+'_level_0',lower,extent,'공개 대화에서 관련 맥락의 반영 근거를 찾기 어려운 장면의 비율이 줄어듭니다.');
}
register('problems_clear problems_rate problem_stance_distortion problem_boundary_ignored problem_premature_resolution',lower,'공개 대화의 흐름','입장 왜곡·경계 무시·성급한 해결 확정 등 해당 문제의 감소가 지지 방향입니다. 관찰 길이와 유효 대화 수도 함께 봅니다.');
for (const prefix of ['reflection_score_','grounding_score_','reflection_']) {
  register(prefix+'1',lower,'내면 연속성','과거 경험과의 연결 근거가 가장 약한 단계의 비율이 줄어듭니다.');
  register(prefix+'5',higher,'내면 연속성','후속 경험을 거쳐 현재 선택에 이르는 근거가 가장 구체적인 단계의 비율이 늘어납니다.');
}
function showExpectation() {
  const area=state.meta.area;
  const key=area==='3'?selection.metric.replace(/^(common|new)__/, ''):selection.metric;
  const metric=state.meta.metrics?.[selection.metric];
  let entry=expectations.get(key);
  if (area==='6' || area==='area_final_pairwise') entry={direction:'제공 일치 승 > 미제공 일치 승',extent:metric.axis,meaning:metric.guide[2]};
  if (area==='area_final_single') {
    const observational=['cbs_accept_rate','cbs_partial_rate','cbs_resist_hold_rate','cbs_explore_rate','stance_shifts',
      'hss_exploration_rate','hss_reflection_rate','hss_insight_rate','hss_action_rate','hss_boundary_wait_pivot_rate',
      'scenes','issue_ambiguous','ruptures_count','rupture_withdrawal_rate','rupture_confrontation_rate','exp_early_level','negotiated','delayed'];
    const negative=['reset','emergent_reset','abrupt','repeat_push','over_push_clear','under_engage_clear','shifted_scene','rupture_escalated_rate','exp_regressed'];
    const direction=observational.includes(key)||/_level_3$/.test(key)?neutral:
      negative.includes(key)||/_level_[12]$/.test(key)?lower:higher;
    entry={direction,extent:metric?.axis,meaning:metric?.guide?.[2]};
  }
  if (area==='5') {
    const contextual=['scenes','ambiguous','adjust','adjust_wait','confirmed','resolved','negotiated','delayed'];
    const negative=['reset','unexamined','abrupt','shifted','repeat_push','clear'];
    const direction=contextual.includes(key)||/_level_3$/.test(key)?neutral:
      negative.includes(key)||/_level_[12]$/.test(key)?lower:higher;
    entry={direction,extent:metric?.axis,meaning:metric?.guide?.[2]};
  }
  if (!entry && scope()) {
    entry={direction:neutral,extent:'관찰 기회',meaning:selection.window==='common_once'
      ?'분기 전에 열린 장면을 한 번씩 센 값입니다. 두 조건이 공유한 출발점을 보여줍니다.'
      :'장면의 발생과 진행은 비교할 기회를 보여줍니다. 실제 상담에서 무엇이 달라졌는지는 후속 발화에서 확인합니다.'};
  }
  if (!entry) {
    const opportunity=/coverage|opportunit|^anchors$|^related$|undetermined|not_observable/.test(key);
    entry={direction:neutral,extent:opportunity?'관찰 기회':'보조 관찰',
      meaning:opportunity?'조건별 평가 기회와 자료 범위를 비교합니다.':(metric?.guide?.[2]??'이 지표만으로는 어느 조건이 가설에 더 가까운지 판단하기 어렵습니다.')};
  }
  el('areaPurpose').textContent=areaPurpose[area];
  el('direction').textContent='기대 방향 · '+entry.direction;
  el('interpretation').textContent=entry.extent+' — '+entry.meaning;
  el('hypothesis').hidden=!el('showHypothesis').checked;
}
function draw() {
  if (!state.meta || el('status').textContent) return;
  const selected=state.rows.filter(r=>Object.keys(fields).every(k=>checkedValues[k]?.has(r[k]||'unknown')));
  const avgClient=el('avg-client').checked,avgCounselor=el('avg-counselor').checked;
  const averaging=avgClient||avgCounselor;
  const groups=compareGroups(selected,avgClient,avgCounselor);
  const axisLabel=optionLabel('axis'), label=optionLabel('metric');
  el('context').textContent=state.areas[state.meta.area]+' / '+axisLabel;
  el('heading').textContent=scope()?state.meta.kinds[selection.kind]+' · '+axisLabel+' · '+label:label;
  showExpectation();
  const byReading=['occurrence','frequency'].includes(selection.axis);
  el('guide').hidden=scope() && byReading;
  if (scope()) {
    el('guide').textContent=selection.axis==='strict_late'?'기존 후반에 도달한 장면만 셉니다. 수용·보류·거절 모두 연결될 수 있습니다.':byReading?'':'선택한 유형의 장면마다 해당 범주를 판정합니다. 반복 평가는 개별 판독으로 셉니다. '+state.meta.windows[selection.window]+' 기준입니다.';
  } else {
    const m=state.meta.metrics[selection.metric];
    el('guide').textContent=[...(m?.guide?.slice(0,2)??[]),pairwise()?'동일 반복에서 두 순서 모두 유효한 경우만 집계합니다.':'각 조합에서 유효한 대화별 값의 단순 평균을 계산합니다.'].join(' ');
  }
  const denominator=scope()?(byReading?'해당 / 전체 판독':selection.axis==='strict_late'?'해당 / 후반 장면':'해당 / 전체 장면'):'유효 / 전체 대화';
  el('coverage').textContent='전체 프로필 집계 · 프로필 '+new Set(selected.map(r=>r.profile)).size+'개 · 대화 '+new Set(selected.map(r=>r.document)).size+'개';
  el('averageNote').textContent=averaging?'유효한 버전 조합별 값을 동일 비중으로 평균합니다. 건수는 합계입니다.':'';
  el('pie').disabled=unit()!=='rate';
  el('pie').parentElement.title=el('pie').disabled?'비율 지표에서 선택할 수 있습니다.':'조건별로 해당 비율과 나머지를 표시합니다.';
  if (el('pie').disabled && el('pie').checked) el('chart').querySelector('[value=bar]').checked=true;
  const chart=el('chart').querySelector(':checked').value;
  const records=groups.flatMap(g=>[...g.branches.values()]);
  const max=unit()==='rate'?1:Math.max(1,...records.map(g=>g.value??0));
  const body=el('groups');body.replaceChildren();el('list').hidden=true;
  const branches=state.meta.outcomes?Object.keys(state.meta.outcomes):selection.window==='common_once' && scope()?['shared']:['provided','withheld'];
  for (const g of groups) {
    const card=node('section',undefined,'pairCard'), pair=node('div',undefined,'pair');
    card.append(node('h3',g.label),pair);
    for (const branch of branches) {
      if (filterValues.branch.includes(branch) && !checkedValues.branch.has(branch)) continue;
      const result=g.branches.get(branch);
      pair.append(renderCondition(branch,result,chart,max,denominator,averaging));
      if (result?.key===state.selected) showList(result);
    }
    body.append(card);
  }
  if (!groups.length) body.append(node('p','선택한 조건에 해당하는 대화가 없습니다.'));
}
function showList(g) {
  el('list').hidden=false;
  el('listTitle').textContent=g.label+' · '+(names[g.branch]??g.branch);
  el('docs').replaceChildren(...g.rows.map(r=>{
    const title=[r.profile,r.batch,r.repeat!=null?'판독 '+(Number(r.repeat)+1):'',format(r.value)].filter(Boolean).join(' · ');
    const btn=node('button',title);btn.onclick=()=>openDetail(r);return btn;
  }));
}
function eventCard(e,index) {
  const details=node('details');
  const data=e.track??e.data??e.trace??e;
  const turn=data.turn??data.opening?.turn??e.origin_turn;
  const title=[turn?'T'+turn:'',e.issue??e.axis??e.kind??e.anchor_id??'판정 '+(index+1),e.repeat!=null?'판독 '+(Number(e.repeat)+1):''].filter(Boolean).join(' · ');
  details.append(node('summary',title));
  const reason=data.reason??data.rationale;
  if (reason) details.append(node('p',reason,'reason'));
  if(data.ab && data.ba) for(const [order,label] of [['ab','A 제공 · B 미제공'],['ba','A 미제공 · B 제공']]) details.append(node('p',label+'　'+(data[order].winner??'미판정')+'　'+(data[order].reason??'')));
  if (e.track) {
    for (const [key,label] of Object.entries({opening:'시작',early:'초반',middle:'중반',late:'후반',last_evidence:'마지막 근거'})) {
      const ref=data[key];if(ref) details.append(node('p',label+' · T'+ref.turn+' '+(ref.channel==='client'?'내담자':'상담사')+' — '+ref.quote,'reason'));
    }
  }
  if (data.strict_late) {
    const s=data.strict_late;
    details.append(node('p', '후반 연결 · '+(state.meta.axes?.strict_late?.categories?.[s.status]??s.status)+' — '+s.reason));
    for (const ref of [s.first,s.second].filter(Boolean))
      details.append(node('p','T'+ref.turn+' '+(ref.channel==='client'?'내담자':'상담사')+' — '+ref.quote,'reason'));
  }
  if (data.followthrough) details.append(node('p','후속 행동 · '+({clarify:'구체적 확인',adjust:'실제 진행 조정',uncertain:'구분 불확실'}[data.followthrough])));
  const raw=node('details');raw.append(node('summary','저장된 판정 필드'),node('pre',JSON.stringify(e,null,2)));
  details.append(raw);details.open=index===0;return details;
}
function openDetail(r) {
  const current=el('run').value;
  const options=state.runs.map(x=>[x.id,state.areas[x.area]+' · '+x.id]);
  choices(el('evidenceRun'),options,current);
  el('evidenceRun').onchange=()=>readDetail(r);
  el('detail').showModal();
  return readDetail(r);
}
async function readDetail(r) {
  const target=el('evidenceRun').value, original=el('run').value;
  const request=++state.detail;
  el('detailTitle').textContent=r.profile+' · '+(names[r.branch]??r.branch);
  el('detailValue').textContent=r.client+' × '+r.counselor+' · '+r.batch+' · 선택 지표 '+format(r.value);
  el('evidence').textContent='판정을 읽는 중…';el('turns').replaceChildren();
  try {
    const d=await api('detail',{run:target,source:target===original?'':original,document:r.document});
    if(request!==state.detail)return;
    if(d.unmatched) {
      el('evidence').textContent='이 실행에는 같은 배치·프로필·분기에서 공개 발화 전체가 일치하는 대화가 없습니다.';
      return;
    }
    let events=d.events;
    if(target===original && pairwise()) events=events.filter(e=>e.kind===selection.metric);
    if (target===original && scope()) {
      const w=selection.window;
      events=events.filter(e=>e.kind===selection.kind && e.repeat===r.repeat && (w==='all'||e.origin===(w==='post_new'?'post':'common')));
    }
    el('evidence').replaceChildren(node('p',target===original && scope()?'선택한 유형·구간에 속한 장면':'이 대화에서 저장된 전체 평가 사건'),...events.map(eventCard));
    if (!events.length) el('evidence').append(node('p','해당하는 사건 기록이 없습니다.'));
    const turnNode=t=>{
      const box=node('div',undefined,'turn');box.append(node('strong','T'+t.turn));
      for (const [k,name] of [['counselor','상담사'],['client','내담자']]) if(t[k]) box.append(node('p',name+'　'+t[k]));
      return box;
    };
    el('turns').replaceChildren(...(d.peer_turns?[node('h3','제공 대화')]:[]),...d.turns.map(turnNode));
    if(d.peer_turns) el('turns').append(node('h3','미제공 대화'),...d.peer_turns.map(turnNode));
  } catch (e) {if(request===state.detail)el('evidence').textContent=e.message;}
}
const guidePreference='evalExplorer.showHypothesis';
try {
  el('showHypothesis').checked=localStorage.getItem(guidePreference)!=='off';
} catch { /* Browsers may disable storage. The current page still works. */ }
el('showHypothesis').onchange=()=>{
  const enabled=el('showHypothesis').checked;
  el('hypothesis').hidden=!enabled || !el('direction').textContent || !!el('status').textContent;
  try {localStorage.setItem(guidePreference,enabled?'on':'off');} catch { /* Session only. */ }
};
el('area').onchange=refreshRuns;
el('run').onchange=loadRun;
for (const id of ['avg-client','avg-counselor','split-batch','chart']) {
  el(id).onchange=()=>{state.selected=null;draw();};
}
el('reset').onclick=()=>{renderFilters(state.rows,false);state.selected=null;draw();};
el('close').onclick=()=>el('detail').close();
(async()=>{
  const {runs,areas}=await api('runs');
  if (!runs.length){el('heading').textContent='읽을 수 있는 완료 보고서가 없습니다.';return;}
  state.runs=runs;state.areas=areas;
  choices(el('area'),Object.entries(areas).filter(([k])=>runs.some(r=>r.area===k)));
  el('area').value=runs[0].area;
  await refreshRuns();
})().catch(e=>el('status').textContent=e.message);

"""cm variants: historical access is a single gate for records AND derived state.

All drafts and intermediate stages are local until the final atomic state write.
Stored history is retained in both conditions, never silently erased on a fork.
"""
import copy
from contextlib import nullcontext
import json
import time
from pathlib import Path

from client.Q1.runtime import parse_json
from client.Q3.tool_loop import run_turn
from counselor.P1.runtime import write
from runtime import reasoning_budget, retry_feedback
from runtime.cancellation import Cancelled
from runtime.experiment_schema import obj, array, enum, TEXT, TURN, validate, wire
from .runtime import MemoryRuntime, STANCE_STAGE, COMMIT, context, source, load, path, LOCK, tool
from .memory import chunk, encode
from .inner_router import route, main_source
from . import cm_revision as v2
from runtime import generation_recovery as recovery
from runtime.neon3 import session_progress
from . import cm_items, cm_selection
from . import NEON3_CLIENTS, STRICT_POSITION, ITEMS_CHOICE, RELATIONAL_VERSIONS

ROOT=Path(__file__).resolve().parent.parent
STAGES={
    'cm':(), 'cm_split':('reaction','expression'), 'cm_temporal':('temporal',),
    'cm_state':('state',), 'cm_tools':(), 'cm_review':('review',),
    'cm_full':('temporal','reaction','expression','review','state'),
}
STAGES.update({'Q3'+v:stages for v,stages in list(STAGES.items())})
STAGES['Q3cm_state']=('refresh','state')
STAGES['Q3cm_strict']=('refresh','reaction','expression','state')
STAGES['Q3cm_strict_compact']=STAGES['Q3cm_strict']
for version in RELATIONAL_VERSIONS:
    STAGES[version]=('refresh','reaction','expression','review','state')
STAGES[STRICT_POSITION]=STAGES['Q3cm_strict']
STAGES.update(dict.fromkeys(NEON3_CLIENTS, ('review',)))
STAGES['Q4_neon7'] = STAGES['Q4_neon6_harness5'] = STAGES['Q4_neon6_harness4'] = STAGES['Q4_neon6_harness3'] = STAGES['Q4_neon6_harness2'] = STAGES['Q4_neon6_harness'] = STAGES['Q4_neon6'] = STAGES['Q4_neon5'] = STAGES['Q4_neon4'] = ('speech', 'review', 'state')
STAGES['Q4_neon2'] = STAGES['Q4_neon'] = ('review',)
for _version in cm_items.VERSIONS:
    STAGES[_version]=('refresh','item_route','reaction','expression','state','item_update')
PP=STANCE_STAGE['function']['parameters']['properties']['private_position']['properties']
REACTION=obj(appraisal=STANCE_STAGE['function']['parameters']['properties']['appraisal'],
             actual_wish=PP['actual_wish'], counselor_stance=PP['counselor_stance'])
EXPRESSION=obj(response_plan=STANCE_STAGE['function']['parameters']['properties']['response_plan'],
               turn_goal=STANCE_STAGE['function']['parameters']['properties']['turn_goal'],
               private_position=obj(**{k:v for k,v in PP.items() if k not in ('actual_wish','counselor_stance')}))
TEMPORAL=obj(experiences=array(obj(turn=TURN,then_experience=TEXT,current_context=TEXT,uncertainty=TEXT),3))
STATE=obj(updates=array(obj(origin_turn=TURN,current_meaning=TEXT,
                            disclosure=enum('withheld','partial','voiced','uncertain'),
                            evidence_turns=array(TURN,8),change_reason=TEXT),12))
REVIEW=obj(decision=enum('keep','revise'),issues=array(obj(problem=TEXT,correction=TEXT),6))
READ=tool('read_private_turns','과거 턴 번호로 당시 내면을 조회합니다. 최대 두 번, 중복을 제외한 총 3턴까지. 기록이 없으면 빈 목록입니다.',obj(turns=array(TURN,3)))


REVISION = 'process_revision: 20261113'
LINK = obj(origin_turn=TURN, status=enum('maintained','changed','not_relevant','uncertain'),
           reason=TEXT, influence=TEXT, evidence_turns=array(TURN,8))
REFRESH = obj(updates=array(obj(origin_turn=TURN,current_meaning=TEXT,
                               evidence_turns=array(TURN,8),change_reason=TEXT),128))


def with_links(schema):
    result=copy.deepcopy(schema)
    result['properties']['experience_links']=array(LINK,128)
    result['required'].append('experience_links')
    return result


def validate_links(links, known, current_turn, exhaustive=False):
    ids=[x['origin_turn'] for x in links]
    if len(ids)!=len(set(ids)) or not set(ids)<=set(known):
        raise ValueError('경험 연결은 실제 제공된 사건 번호만 한 번씩 참조해야 합니다.')
    if exhaustive and set(ids)!=set(known):
        raise ValueError('강한 경험 검토에서 제공된 사건을 빠뜨렸습니다.')
    for link in links:
        if not link['evidence_turns'] or any(t<1 or t>current_turn for t in link['evidence_turns']):
            raise ValueError('경험 연결 근거는 현재까지의 공개 턴이어야 합니다.')


def bundle(version):
    return {s:(ROOT/version/(s+'.md')).read_text(encoding='utf-8') for s in STAGES[version]}


def short_reply(text):
    return sum(c.isalnum() for c in text) <= 3


def check_revision(value):
    if short_reply(value['utterance']):
        raise ValueError('내담자의 현재 상태나 한정을 한 문장으로 전하세요.')


def memory_access(ctx, body):
    """Return historical private turns and events only in the provided branch."""
    provided=body['compare_memory_mode']=='provided'
    return (ctx['records'] if provided else [], ctx['saved'].get('event_state',[]) if provided else [])


def merge_state(old, updates, known_records, current_turn):
    result=copy.deepcopy(old);mapping={x['origin_turn']:x for x in result};seen=set()
    for u in updates:
        t=u['origin_turn']
        if t not in known_records or t in seen or not u['evidence_turns'] or any(n<1 or n>current_turn for n in u['evidence_turns']):
            raise ValueError('내담자 사건 갱신의 근거/대상 턴 오류')
        seen.add(t)
        if t not in mapping:
            original=known_records[t]['inner']
            e={'origin_turn':t,'original_reaction':copy.deepcopy(original.get('appraisal',{})),
               'original_position':copy.deepcopy(original.get('private_position',{}))}
            mapping[t]=e;result.append(e)
        # Original experience is immutable; only its current interpretation/status changes.
        mapping[t].update(copy.deepcopy(u),updated_turn=current_turn)
    return result


class CompareRuntime(MemoryRuntime):
    def __init__(self,version):
        super().__init__(version)
        self.kind=version[2:] if version.startswith('Q3cm') else version
        self.compact=version in ('Q3cm_strict_compact','Q3cm_strict_compact_items')
        self.itemized=version in cm_items.VERSIONS
        if self.compact or self.itemized or version in (STRICT_POSITION, *RELATIONAL_VERSIONS):self.kind='cm_strict'
        self.review_speech = 'review' in STAGES[version]
        if self.kind=='cm_tools':self.TOOLS.append(copy.deepcopy(READ))
        if self.kind in ('cm_split','cm_full','cm_strict'):
            self.TOOLS.append(tool('choose_client_expression','이미 형성한 실제 반응을 바꾸지 않고 이번 표현을 결정합니다.',EXPRESSION))
        if self.review_speech:
            self.TOOLS.append(tool('draft_client_utterance','검토할 공개 발화 초안을 만듭니다. 아직 공개/저장하지 않습니다.',COMMIT['function']['parameters']))

    def specification(self):
        spec=super().specification()
        spec['description']='compare memory · '+self.version+' · 과거 내면/파생 상태 접근만 제공·미제공으로 분기'
        agents=[{'kind':'trait_router','label':'특성·배경 라우터 (공개 정보만)'}]
        if self.kind!='cm_tools':agents.append({'kind':'memory_selector','label':'과거 내면 선별'})
        agents.extend({'kind':s,'label':'cm '+s} for s in STAGES[self.version])
        spec['subagent_prompts']=agents
        return spec

    def execute(self,config,payload,client,upstream,frames,inspect,emit,cancelled,original,base_build,mode,runtime):
        body=config['_request_body']
        position = self.version == STRICT_POSITION
        choice = self.version == ITEMS_CHOICE
        relational = self.version in RELATIONAL_VERSIONS
        improved=relational or position or choice or (v2.REVISION in body.get('system_prompt','') and self.kind in ('cm','cm_split','cm_state','cm_strict'))
        compact=improved and self.compact
        itemized=improved and self.itemized
        revised=improved or (REVISION in body.get('system_prompt','') and self.kind in ('cm','cm_split','cm_state','cm_strict'))
        if self.kind=='cm' and not revised:
            return super().execute(config,payload,client,upstream,frames,inspect,emit,cancelled,original,base_build,mode,runtime)
        started=time.monotonic();options=body['memory_options']
        ctx=context(config,body,runtime)
        item_history=cm_items.accessible(ctx['saved'],body['compare_memory_mode']) if itemized else []
        item_route={'candidates':[]};item_candidates=[]
        builder=reasoning_budget.wrap_builder(base_build,body.get('client_reasoning_budgets'))
        prompts=body.get('cm_prompts',{});available,prior_events=memory_access(ctx,body)
        prior_relation = ctx['saved'].get('relational_state', {}) if relational and body['compare_memory_mode']=='provided' else {}
        refreshed=copy.deepcopy(prior_events);refresh_updates=[]
        inner_schema=with_links(STANCE_STAGE['function']['parameters']) if revised else STANCE_STAGE['function']['parameters']
        visible=[];requests=[];traces=[];usages={};selection={};retrievals=[]
        def event(section,action,data):emit('version_event',version=self.version,section=section,action=action,data=data)
        def size(req, selection=False):
            if len(encode(req))>options['input_char_limit']:
                if selection:
                    raise cm_selection.SelectionOverflow('input_char_limit')
                raise RuntimeError('cm 입력 길이 한도 초과. 자동 절삭하지 않았습니다.')
        def ask_once(stage,data,schema,as_tool=None,role='subagent',instruction=None,attempt=0):
            if cancelled():raise Cancelled('cm 단계 시작 전 중단')
            instruction=instruction if instruction is not None else prompts[stage]
            # Q4 only writes experience_links and experience_review during reaction.
            if improved and (not relational or stage == 'reaction'):
                instruction += v2.RULES
            definitions=[tool(as_tool,instruction,schema)] if as_tool else []
            req=builder(config,{'system_prompt':instruction,'messages':[{'role':'user','content':encode(data)}],
                'generation':copy.deepcopy(body.get('generation',config.get('generation',{}))),
                '_reasoning_budget_role':role},definitions,False)
            if as_tool:
                req['tool_choice']={'type':'function','function':{'name':as_tool}};req['parallel_tool_calls']=False
            else:req['structured_outputs']={'json':wire(schema)}
            retry_feedback.inject(req,stage,data)
            shrink_selection = relational and stage == 'selection'
            size(req, selection=shrink_selection)
            requests.append({'stage':stage,'payload':copy.deepcopy(req),**({'attempt':attempt} if improved else {})})
            final={};captured={};observed_usage={}
            class StageTool:
                opts={'max_calls':1,'max_result_chars':4000000};requires_finalize=True
                def call(self,name,args):
                    if name!=as_tool:raise ValueError('cm 단계 도구 이름 오류')
                    validate(args,schema);captured.update(copy.deepcopy(args))
                    return {'structuredContent':{'staged':True}}
                def terminal_response(self):return encode(captured) if captured else None
            def stage_event(kind,**values):
                if kind=='done':final.update(values)
                if improved and kind=='chunk':
                    for key,value in (values.get('data',{}).get('usage') or {}).items():
                        if key in ('prompt_tokens','completion_tokens','total_tokens') and type(value) in (int,float):
                            observed_usage[key]=observed_usage.get(key,0)+value
                emit('agent_event',agent_id=stage,agent_name=self.version+' '+stage,agent_kind=stage,
                     parent_agent_id='main',depth=1 if role=='subagent' else 0,event={'type':kind,**values})
                if improved and kind=='tool_result' and values.get('is_error'):
                    # Let the stage retry own recovery. The generic tool loop would
                    # otherwise make an extra, untracked request with tool_choice=none.
                    result=values.get('result',{})
                    raise ValueError('; '.join(c.get('text','') for c in result.get('content',[])) or 'cm 도구 응답 오류')
            stage_event('request',payload=copy.deepcopy(req),iteration=1)
            try:
                with cm_selection.detect_server_overflow(req.get('max_tokens')) if shrink_selection else nullcontext():
                    run_turn(config,req,StageTool() if as_tool else None,upstream,frames,inspect,stage_event,cancelled,[])
            finally:
                if improved:
                    usage_key=stage if attempt==0 else stage+'_repair_'+str(attempt)
                    usages[usage_key]=final.get('usage') or observed_usage
            recovered = final.get('finish_reason') == 'length' and not as_tool
            if recovered:
                parsed = recovery.length_object(final['response'], schema)
            elif final.get('finish_reason') == 'stop':
                parsed = captured if as_tool else parse_json(final['response'])
            else:
                raise ValueError('cm 단계 응답이 완료되지 않았습니다: '+stage)
            validate(parsed,schema)
            if not improved: usages[stage]=final.get('usage',{})
            traces.append({'stage':stage,'input':copy.deepcopy(data),'output':copy.deepcopy(parsed),
                           **({'recovered_length_whitespace': True} if recovered else {})})
            return parsed

        def ask(stage,data,schema,as_tool=None,role='subagent',instruction=None,checker=None):
            working=copy.deepcopy(data)
            if self.version == 'Q4_edit3_pace' and stage in ('reaction', 'expression', 'draft', 'review', 'revision', 'utterance'):
                working['session_progress'] = session_progress(ctx['turn'], body.get('planned_turns', 30))
            for attempt in range(2 if improved else 1):
                try:
                    with retry_feedback.stage(stage):
                        value=ask_once(stage,working,schema,as_tool,role,instruction,attempt)
                        if checker: checker(value)
                    return value
                except ValueError as exc:
                    if not improved: raise
                    traces.append({'stage':stage,'attempt':attempt,'status':'invalid','error':str(exc)})
                    if attempt: raise
                    working['validation_feedback']={'error':str(exc),
                        'instruction':'이 단계만 다시 작성하세요. 허용 번호와 현재 단계 역할을 지키고 길게 반복하지 마세요.'}

        event('memory_access','started',{'turn':ctx['turn'],'condition':self.version})
        try:
            _,req,usage=route(config,body,ctx,builder,upstream,frames,inspect,emit,cancelled,size)
            requests.append({'stage':'trait_router','payload':req});usages['trait_router']=usage
            if self.kind=='cm_tools':
                staged,speech,visible,retrievals,tool_trace,tool_requests,usage=self.tools_turn(
                    config,body,ctx,available,builder,upstream,frames,inspect,emit,cancelled,size)
                traces.extend(tool_trace);requests.extend(tool_requests);usages['main']=usage
            else:
                if available:
                    def report_drop(drop):
                        event('memory_access', 'selection_candidate_excluded', {'current_turn':ctx['turn'], **drop})
                    args = (available, source(ctx, []), ask, body['memory_selector_prompt'])
                    if self.version in ('Q4_edit2', 'Q4_edit3_pace'):
                        visible, selection = cm_selection.select_compact(*args)
                    else:
                        visible, selection = cm_selection.select(*args, report_drop if relational else None)
                data=main_source(ctx,visible)
                if self.kind in ('cm_state','cm_full','cm_strict'):data['event_state']=copy.deepcopy(prior_events)
                if improved:
                    if 'event_state' in data:data['event_state']=v2.state_view(prior_events)
                    known_ids=v2.allowed(data)
                    data.update(allowed_memory_turns=known_ids,current_turn=ctx['turn'])
                    inner_schema=v2.cognitive_schema(STANCE_STAGE['function']['parameters'],known_ids,ctx['turn'])
                if revised and self.kind in ('cm_state','cm_strict'):
                    if improved:
                        refresh_data={k:v for k,v in data.items() if k!='event_state'}
                        refresh_data['previous_events']=v2.state_view(prior_events)
                        refresh=ask('refresh',refresh_data,v2.state_schema(prior_events,ctx['turn']),
                                    checker=lambda x:v2.check_state(x,prior_events,ctx['turn']))
                    else:
                        refresh=ask('refresh',{**data,'previous_events':prior_events,'current_turn':ctx['turn']},REFRESH)
                    refresh_updates=refresh['updates']
                    known={r['turn']:r for r in available if r['turn'] in {x['turn'] for x in visible}|{e['origin_turn'] for e in prior_events}}
                    refreshed=retry_feedback.checked('refresh',merge_state,prior_events,refresh_updates,known,ctx['turn'])
                    data['event_state']=v2.state_view(refreshed) if improved else copy.deepcopy(refreshed)
                if prior_relation:
                    data['relational_state'] = prior_relation
                if itemized:
                    eligible=[x for x in item_history if x['status']!='disclosed']
                    if eligible:
                        item_route=ask('item_route',{**data,'private_items':eligible},cm_items.route_schema(eligible, choice),
                                       checker=lambda x:cm_items.check_route(x,eligible))
                    item_candidates=cm_items.candidates(eligible,item_route)
                    data['item_candidates']=item_candidates
                    known_ids=sorted(set(known_ids)|{x['origin_turn'] for x in item_candidates})
                    data['allowed_memory_turns']=known_ids
                if self.kind in ('cm_temporal','cm_full'):
                    temporal=ask('temporal',data,TEMPORAL)
                    if any(x['turn'] not in [r['turn'] for r in visible] for x in temporal['experiences']):
                        raise ValueError('제공되지 않은 과거 내면을 시간 구분 단계에서 확정했습니다.')
                    data['temporal_grounding']=temporal
                if self.kind in ('cm_split','cm_full','cm_strict'):
                    reaction_schema=(v2.cognitive_schema(REACTION,known_ids,ctx['turn'],self.kind=='cm_strict') if improved
                                     else with_links(REACTION) if revised else REACTION)
                    if position:
                        reaction_schema['properties']['current_position'] = array(
                            obj(target=v2.SHORT, accepted_scope=v2.SHORT, remaining_position=v2.SHORT), 1)
                        reaction_schema['required'].append('current_position')
                    reaction=ask('reaction',data,reaction_schema,
                                 checker=(lambda x:v2.check_links(x,known_ids,ctx['turn'],self.kind=='cm_strict')) if improved else None)
                    expression_schema=copy.deepcopy(EXPRESSION)
                    if revised:
                        expression_schema['properties']['expression_basis']=TEXT
                        expression_schema['required'].append('expression_basis')
                    if improved: expression_schema=v2.expression_schema(EXPRESSION, separate_basis=not compact)
                    if itemized:expression_schema=cm_items.expression_schema(expression_schema,item_candidates,choice)
                    expressed=ask('expression',{**data,'current_reaction':reaction},expression_schema,'choose_client_expression','main',
                                  checker=(lambda x:cm_items.check_decisions(x,item_candidates)) if itemized else None)
                    staged={'appraisal':reaction['appraisal'],'turn_goal':expressed['turn_goal'],'response_plan':expressed['response_plan'],
                            'private_position':{**expressed['private_position'],'actual_wish':reaction['actual_wish'],'counselor_stance':reaction['counselor_stance']}}
                    if revised:
                        staged['experience_links']=reaction['experience_links']
                        if not compact:
                            staged['response_plan']['reason'] += '\n표현 선택 근거: '+expressed['expression_basis']
                    if improved and self.kind=='cm_strict':staged['experience_review']=reaction['experience_review']
                    if itemized:staged['item_decisions']=expressed['item_decisions']
                    if position:staged['current_position']=reaction['current_position']
                    if choice:staged['current_choice']=expressed['current_choice']
                else:
                    staged=ask('inner',data,inner_schema,'stage_client_update','main',body['system_prompt'],
                               checker=(lambda x:v2.check_links(x,known_ids,ctx['turn'])) if improved else None)
                if improved:
                    v2.restore_compatibility(staged)
                else: validate(staged,inner_schema)
                if revised and not improved:
                    known={r['turn'] for r in visible}|{e['origin_turn'] for e in data.get('event_state',[])}
                    validate_links(staged['experience_links'],known,ctx['turn'],self.kind=='cm_strict')
                event('appraisal','staged',staged)
                draft_tool='draft_client_utterance' if self.review_speech else 'commit_client_utterance'
                speech_input={**data,'current_inner':staged}
                if improved:speech_input['expression_focus']=v2.expression_focus(staged)
                speech=ask('draft' if draft_tool.startswith('draft') else 'utterance',speech_input,COMMIT['function']['parameters'],draft_tool,'main',body['system_prompt'])['utterance'].strip()
                if self.review_speech:
                    review_input = {**data, 'current_inner':staged, 'draft':speech}
                    if relational:
                        review_input = {'public_dialogue':ctx['public'][-8:], 'current_inner':staged,
                                        'expression_focus':speech_input['expression_focus'], 'draft':speech}
                    review=ask('review',review_input,REVIEW)
                    if self.version in ('Q4_edit2', 'Q4_edit3_pace') and short_reply(speech):
                        review = {'decision':'revise', 'issues':[*review['issues'], {
                            'problem':'무발화·단답', 'correction':'숨긴 이유를 추가하지 말고 이번에 전하려던 상태나 조건을 한 문장으로 표현하세요.'}]}
                    if review['decision']=='revise':
                        speech=ask('revision',{**speech_input,'draft':speech,'review':review},COMMIT['function']['parameters'],'commit_client_utterance','main',body['system_prompt'],
                                   checker=check_revision if self.version in ('Q4_edit2', 'Q4_edit3_pace') else None)['utterance'].strip()
            event('memory_access','injected',{'turn':ctx['turn'],'selected_turns':[r['turn'] for r in visible],'records':visible})
            record={'turn':ctx['turn'],'turn_id':config['_turn_info']['turn_id'],'inner':staged,'utterance':speech,
                    'counselor_utterance':ctx['public'][-1]['content'],'condition':self.version,'memory_mode':body['compare_memory_mode'],
                    'memory_input':copy.deepcopy(visible),'selection':selection,'retrievals':retrievals,'selected_traits':copy.deepcopy(ctx['selected_traits'])}
            events=copy.deepcopy(ctx['saved'].get('event_state',[]))
            if self.kind in ('cm_state','cm_full','cm_strict'):
                # Withheld gets no old record or derived-state contents, even at the updater.
                if revised:
                    pre_known={r['turn']:r for r in available}
                    events=merge_state(events,refresh_updates,pre_known,ctx['turn'])
                update_source={**main_source(ctx,visible),'previous_events':copy.deepcopy(refreshed if revised else prior_events),
                               'current_turn':ctx['turn'],'current_inner':staged,'current_utterance':speech}
                if improved:
                    update_source['previous_events']=v2.state_view(refreshed)
                    update_source['allowed_memory_turns']=known_ids
                    schema=v2.state_schema(refreshed,ctx['turn'],after=True)
                    if relational:
                        if prior_relation:
                            update_source['relational_state'] = prior_relation
                        schema=obj(**schema['properties'], relational_state=obj(
                            perceived_counselor_attitude=v2.SHORT, trust_and_safety=v2.SHORT,
                            unresolved_tension=v2.SHORT, active_boundaries=v2.SHORT))
                        if self.version in ('Q4_edit1', 'Q4_edit2', 'Q4_edit3_pace'):
                            schema = obj(**schema['properties'], relation_change_basis=obj(
                                unresolved_tension=v2.SHORT, active_boundaries=v2.SHORT))
                    updates=ask('state',update_source,schema,
                                checker=lambda x:v2.check_state(x,refreshed,ctx['turn'],after=True))
                    if self.version in ('Q4_edit1', 'Q4_edit2', 'Q4_edit3_pace'):
                        for field, basis in updates['relation_change_basis'].items():
                            if prior_relation.get(field) and not basis.strip():
                                updates['relational_state'][field] = prior_relation[field]
                else:updates=ask('state',update_source,STATE)
                known={r['turn']:r for r in visible}
                known.update({r['turn']:r for r in available if r['turn'] in {e['origin_turn'] for e in prior_events}})
                known[ctx['turn']]=record
                if improved:
                    events=retry_feedback.checked('state',v2.merge_events,events,updates,known,ctx['turn'],after=True)
                elif revised:
                    # Old events' meaning is decided before speech; post-speech updates
                    # only describe the actual disclosure. New events retain their meaning.
                    for update in updates['updates']:
                        if update['origin_turn']<ctx['turn']:
                            update.pop('current_meaning',None)
                            update['disclosure_reason']=update.pop('change_reason')
                if not improved:events=retry_feedback.checked('state',merge_state,events,updates['updates'],known,ctx['turn'])
            if itemized:
                item_result=ask('item_update',{
                    **main_source(ctx,visible),'current_turn':ctx['turn'],'allowed_memory_turns':known_ids,
                    'current_inner':staged,'current_utterance':speech,
                    'private_items':item_history,'item_candidates':item_candidates,
                },cm_items.update_schema(item_history,item_candidates),
                    checker=lambda x:cm_items.check_update(x,item_history,item_candidates,staged))
                private_items=retry_feedback.checked('item_update',cm_items.apply,ctx['saved'].get('private_items',[]),
                                             staged['item_decisions'],item_result,ctx['turn'])
                record.update(item_input=copy.deepcopy(item_history),item_route=item_route,item_observation=item_result)
            total={};main_usage={};sub_usage={}
            main_stages={'expression','inner','draft','utterance','revision','main'}
            for stage,usage in usages.items():
                target=main_usage if stage.split('_repair_')[0] in main_stages else sub_usage
                for k,v in usage.items():
                    if type(v) in (int,float):total[k]=total.get(k,0)+v;target[k]=target.get(k,0)+v
            if relational:
                record['relational_state'] = updates['relational_state']
            record.update(model_requests=requests,agent_usage=usages,
                          state_input=(v2.state_view(refreshed) if improved else copy.deepcopy(refreshed if revised else prior_events)) if self.kind in ('cm_state','cm_full','cm_strict') else [],
                          process_revision=v2.LABEL if improved else '20261113' if revised else 'legacy',
                          pipeline={'version':self.version,'stages':traces,'llm_calls':len(requests)},
                          metrics={'latency_ms':round((time.monotonic()-started)*1000,2),'llm_usage':total,
                                   'injected_turns':[r['turn'] for r in visible],'search_calls':len(retrievals)})
            saved={'revision':ctx['saved']['revision']+1,'signature':ctx['signature'],'records':ctx['records']+[record],
                   'public_dialogue':ctx['public']+[{'role':'client','content':speech}], 'options':options,
                   'router_prompt':body['memory_router_prompt'],'selector_prompt':body['memory_selector_prompt'],
                   'cm_prompts':prompts,'event_state':events}
            if relational:
                saved['relational_state'] = record['relational_state']
            if itemized:saved['private_items']=private_items
            with LOCK:
                sid=config['_turn_info']['session_id']
                if load(config,self.version,sid)!=ctx['saved']:raise ValueError('cm 상태가 다른 실행에 의해 변경됐습니다.')
                if cancelled():raise Cancelled('cm 상태 확정 전 중단')
                target=path(config,self.version,sid);target.parent.mkdir(parents=True,exist_ok=True)
                write(target,json.dumps(saved,ensure_ascii=False,indent=2))
            event('utterance','committed',{'content':speech,'pending':False})
            emit('done',response=speech,finish_reason='stop',response_source='committed_utterance',usage=total,
                 main_usage=main_usage,subagent_usage=sub_usage,agent_usage=usages,experiment_version=self.version,
                 history=[{'role':'user' if m['role']=='counselor' else 'assistant','content':m['content']} for m in saved['public_dialogue']])
        except Exception:
            event('memory_access','discarded',{'turn':ctx['turn'],'message':'cm 단계 실패: 이번 턴은 확정하지 않았습니다.'})
            raise

    def tools_turn(self,config,body,ctx,available,builder,upstream,frames,inspect,emit,cancelled,size):
        data=main_source(ctx,[]);visible=[];retrievals=[];requests=[];trace=[];staged={};speech={};final={};reads=0;requested=set()
        definitions=[copy.deepcopy(STANCE_STAGE),copy.deepcopy(COMMIT),copy.deepcopy(READ)]
        payload=builder(config,{'system_prompt':body['system_prompt'],'messages':[{'role':'user','content':encode(data)}],
            'generation':copy.deepcopy(body.get('generation',config.get('generation',{}))),'_reasoning_budget_role':'main'},definitions,False)
        lookup={r['turn']:r for r in available}
        class Tools:
            opts={'max_calls':4,'max_result_chars':4000000};requires_finalize=True
            def call(self,name,args):
                nonlocal reads
                if name not in names():raise ValueError('cm 도구 단계 오류')
                schema=next(t['function']['parameters'] for t in definitions if t['function']['name']==name)
                validate(args,schema)
                if name=='read_private_turns':
                    ids=args['turns']
                    if len(ids)!=len(set(ids)) or any(t>=ctx['turn'] for t in ids):raise ValueError('과거 턴만 중복 없이 조회하세요.')
                    union=set(ids)|requested
                    if len(union)>3:raise ValueError('이번 턴에서 조회 가능한 과거 기록은 총 3턴입니다.')
                    requested.update(ids)
                    found=[chunk(lookup[t]) for t in ids if t in lookup]
                    visible[:]=[chunk(lookup[t]) for t in sorted(union) if t in lookup]
                    reads+=1;result={'records':found,'remaining_calls':2-reads}
                    retrievals.append({'requested_turns':ids,'results':copy.deepcopy(found)})
                elif name=='stage_client_update':
                    staged.update(copy.deepcopy(args));result={'recorded':True,'next':'commit_client_utterance'}
                else:speech.update(copy.deepcopy(args));result={'accepted':True}
                trace.append({'type':'tool','name':name,'arguments':copy.deepcopy(args),'result':copy.deepcopy(result)})
                return {'structuredContent':result}
            def terminal_response(self):return speech.get('utterance')
        def names():
            if staged:return ['commit_client_utterance']
            return ['stage_client_update']+(['read_private_turns'] if reads<2 else [])
        def prepare(req,iteration):
            if iteration>4:raise ValueError('cm 조회/내면/발화 호출 한도 초과')
            allowed=names();req['tools']=[d for d in definitions if d['function']['name'] in allowed]
            req['tool_choice']={'type':'function','function':{'name':allowed[0]}} if len(allowed)==1 else 'required'
            req['parallel_tool_calls']=False;size(req)
            requests.append({'stage':'main','payload':copy.deepcopy(req)})
            if iteration==1:emit('request',payload=copy.deepcopy(req),iteration=iteration,phase='cm 기억 조회 도구')
        def event(kind,**values):
            if kind=='done':final.update(values)
            else:emit(kind,**values)
        run_turn({**config,'_prepare_payload':prepare},payload,Tools(),upstream,frames,inspect,event,cancelled,[])
        if not staged or not speech:raise ValueError('cm 조회 버전의 내면/발화가 완료되지 않았습니다.')
        return staged,speech['utterance'].strip(),visible,retrievals,trace,requests,final.get('usage',{})

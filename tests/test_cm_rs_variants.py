"""Closed-loop mock-server tests for distinct pipelines and private-input isolation."""
import copy
from contextlib import ExitStack
import json
from pathlib import Path
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler
from urllib.request import urlopen
from unittest.mock import patch

from test_lab import fixture, close, post
from client.memory_access import CM_VERSIONS
from client.memory_access.runtime import load
from client.memory_access.cm_runtime import memory_access, merge_state
from counselor.rs_variants import SCENE_VARIANTS, VERSIONS as RS_VERSIONS
from counselor.rs_variants.runtime import update_ledger, commit_ledger, freeze
from runtime import profile_batch

PUBLIC='지금은 더 생각해 보고 싶어요.'


def sample(s):
    if 'enum' in s:return s['enum'][0]
    if s['type']=='object':return {k:sample(v) for k,v in s['properties'].items()}
    if s['type']=='array':return []
    if s['type']=='boolean':return False
    if s['type']=='integer':return s.get('minimum',0)
    return '기록'


class VariantModel(BaseHTTPRequestHandler):
    requests=[];lock=threading.Lock();fail_review=False
    bad_reaction=None;reaction_attempts=0
    bad_inner=False;inner_attempts=0
    review_decision='revise'
    fail_relation_turn=0
    overflow_selection=False
    edit2_retry_probe=False
    fail_item_update_turn=0
    def log_message(self,*args):pass
    def do_POST(self):
        request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        with self.lock:type(self).requests.append(copy.deepcopy(request))
        user=next((m['content'] for m in request.get('messages',[]) if m['role']=='user'),'')
        try:source=json.loads(user[user.index('{'):])
        except (ValueError,TypeError):source={}
        public=source.get('public_dialogue',[])
        latest=sum(m['role']=='client' for m in public) if public else user.count('] 내담자: ')
        turn=latest+1
        schema=request.get('structured_outputs',{}).get('json',{})
        name=None
        if request.get('tools'):
            names=[t['function']['name'] for t in request['tools']]
            previous=[c['function']['name'] for m in request['messages'] for c in m.get('tool_calls',[])]
            if 'finish_counselor_utterance' in names:
                if 'list_open_events' not in previous and 'list_open_events' in names:name='list_open_events'
                elif 'read_public_turns' not in previous and 'read_public_turns' in names:name='read_public_turns'
                elif 'update_event' in names and latest>=2:name='update_event'
                else:name='finish_counselor_utterance'
            elif 'read_private_turns' in names and latest and 'read_private_turns' not in previous:name='read_private_turns'
            else:name=names[0]
            schema=next(t['function']['parameters'] for t in request['tools'] if t['function']['name']==name)
        value=sample(schema) if schema else {}
        props=schema.get('properties',{})
        if self.overflow_selection and 'turns' in props and turn in (3,4):
            if len(source['private_turns'])>1:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'{"error":{"code":"context_length_exceeded"}}')
                return
        if 'selections' in props:
            value={'selections':[{'trait_id':source['traits'][0]['trait_id'],'background_ids':[],'relevance':'공개 맥락'}] if source['traits'] else []}
        elif 'turns' in props and 'private_turns' in source:value={'turns':[r['turn'] for r in source['private_turns'][:3]]}
        elif 'recommend' in props:
            value.update(marker={'found':False,'kind':'none','quote':''},recommend='check_in' if latest>=2 else 'continue',
                         target_turn=2 if latest>=2 else 0,advice='CONTINUE_DIRECTION_SENTINEL' if latest<2 else '대상 발언을 확인하세요.')
        elif 'move' in props:
            value.update(move='suggest' if latest<2 else 'check_in',rupture_turn=0,check_turn=2 if latest>=2 else 0,
                         utterance=f'상담사 발화 {turn}')
            if 'marker' in props:value['marker']={'found':False,'kind':'none','quote':''}
        elif 'action' in props and 'public_basis' in props:
            value.update(action=props['action']['enum'][0], proposal='공개 장면 탐색', public_basis=PUBLIC)
            if self.edit2_retry_probe and 'suggest' in props['action']['enum'] and 'validation_feedback' not in source:
                value['action']='invalid'
        elif 'action' in props:
            intervention='제안·해석·실천 제안 후보' in request['messages'][0]['content']
            value.update(action='suggest' if intervention else 'check_in' if latest>=2 else 'none',
                         target_turn=0 if intervention or latest<2 else 2,proposal='후보',reason='공개 근거',evidence=[])
        elif 'decision' in props:
            if self.fail_review:
                value={'invalid':True}
            elif self.review_decision=='keep':value={'decision':'keep','issues':[]}
            else:value={'decision':'revise','issues':[{'problem':'표현 점검','correction':'현재 의도를 유지하세요.'}]}
        elif 'updates' in props:
            if 'current_inner' in source:
                value={'updates':[{'origin_turn':source['current_turn'],'current_meaning':f'STATE_SECRET_T{source["current_turn"]}',
                                   'disclosure':'withheld','evidence_turns':[source['current_turn']],'change_reason':'현재 근거'}]}
                if 'new_events' in props:
                    new=value['updates'][0]
                    new.update(focus_kind='counselor_reaction',event_focus='이번 상담사 제안에 대한 반응',
                               remaining_concern='우려',disclosed_content='없음')
                    value={'updates':[], 'new_events':[new]}
            elif source.get('events'):
                value={'updates':[{'event_turn':source['events'][0]['event_turn'],'status':'unconfirmed','public_response':PUBLIC,
                                   'unresolved':'수용 정도','evidence':[{'turn':latest,'role':'client','quote':PUBLIC}]}]}
        if 'relational_state' in props:
            value['relational_state'] = dict.fromkeys(props['relational_state']['properties'], f'REL_SECRET_T{turn}')
            if self.fail_relation_turn==turn:value['relational_state']={}
            if 'relation_change_basis' in props:
                value['relation_change_basis'] = {'active_boundaries':'', 'unresolved_tension':'공개 답변으로 조건 변경'}
        if 'experience_links' in props:
            known={r['turn'] for r in source.get('private_turns',[])}|{e['origin_turn'] for e in source.get('event_state',[])}
            known|={i['origin_turn'] for i in source.get('item_candidates',[])}
            value['experience_links']=[{'origin_turn':t,'status':'maintained','reason':'현재 공개 근거','influence':'이번 반응과 연결',
                                       'evidence_turns':[turn]} for t in sorted(known)]
            if 'experience_review' in props:
                value['experience_review']=[{'origin_turn':t,'relevance':'related'} for t in sorted(known)]
        if 'priority' in props:
            events=source.get('events',[])
            value={'priority':'followup' if events else 'new_work','event_turn':events[0]['event_turn'] if events else 0,
                   'reason':'공개 사건 후속 처리','next_focus':'남은 반응'}
        if 'selection_reason' in props:
            value['selection_reason']={'selected':'checking' if latest>=2 else 'intervention','reason':'현재 요청','deferred_reason':'다음 기회'}
            if 'mode' in props['selection_reason']['properties']:
                value['selection_reason'].update(mode='direct',modification_reason='')
            if 'choice' in props['selection_reason']['properties']:
                selected = value['selection_reason'].pop('selected')
                value['selection_reason'].update(choice=selected+'_direct', modification_reason='')
                if {'attunement', 'scope_negotiator'}.intersection(source.get('candidates',{})):
                    value['selection_reason']['choice']='other_independent'
                    if self.edit2_retry_probe and 'review' in source and 'validation_feedback' not in source:
                        value['check_turn']=999
        if 'updates' in props and 'previous_events' in source and 'current_inner' not in source:
            prior=source.get('previous_events',[]);records=source.get('private_turns',[])
            ids={e['origin_turn'] for e in prior}|{r['turn'] for r in records}
            revised='remaining_concern' in props['updates']['items']['properties']
            if revised:ids={e['origin_turn'] for e in prior}
            value={'updates':[{'origin_turn':t,'current_meaning':f'REFRESHED_SECRET_T{t}',
                               'evidence_turns':[source['current_turn']],'change_reason':'최신 공개 상호작용'} for t in sorted(ids)]}
            if revised:
                for u in value['updates']:u['remaining_concern']='우려'
        if 'appraisal' in value:value['appraisal']['interpretation']=f'SECRET_T{turn}'
        if 'private_position' in value:
            pp=value['private_position']
            if 'withheld_groups' in pp:pp['withheld_groups']['counselor_reaction']=f'SECRET_T{turn}_WITHHELD'
            else:pp['withheld_content']=f'SECRET_T{turn}_WITHHELD'
        if 'utterance' in props and 'move' not in props:value={'utterance':PUBLIC}
        if name=='read_private_turns':value={'turns':[latest]}
        if name=='read_public_turns':value={'turns':[1]}
        if name=='update_event':value={'event_turn':2,'status':'unconfirmed','public_response':PUBLIC,'unresolved':'수용 정도',
                                      'evidence':[{'turn':latest,'role':'client','quote':PUBLIC}]}
        if 'actual_wish' in props and 'experience_links' in props:
            with self.lock:
                type(self).reaction_attempts+=1
                corrupt=self.bad_reaction=='always' or self.bad_reaction=='once' and self.reaction_attempts==1
            if corrupt:
                value['experience_links']=[{'origin_turn':999,'status':'maintained','reason':'잘못된 프로필 번호',
                                           'influence':'오류','evidence_turns':[turn]}]
        if 'private_position' in props and 'experience_links' in props:
            with self.lock:
                type(self).inner_attempts+=1
                corrupt=self.bad_inner and self.inner_attempts==1
            if corrupt:value['experience_links']=[{'origin_turn':999,'status':'maintained','reason':'오류',
                                                   'influence':'오류','evidence_turns':[turn]}]
        if 'candidates' in props and 'private_items' in source:
            value={'candidates':[{'item_id':i['item_id'],'reason':'현재 질문과 관련'} for i in source['private_items'][:3]]}
            if 'trigger' in props['candidates']['items']['properties']:
                for row in value['candidates']:row['trigger']='new_choice'
                if turn==3:value['candidates']=[]
        if 'current_position' in props and latest:
            value['current_position']=[{'target':'메모 작성','accepted_scope':'혼자 쓰기','remaining_position':'공유는 미정'}]
        if 'item_decisions' in props:
            value['item_decisions']=[{'item_id':i['item_id'],'decision':('disclose','withhold','defer')[n%3],
                                      'reason':'현재 공개 맥락의 근거'} for n,i in enumerate(source['item_candidates'])]
            if 'current_choice' in props:
                value['current_choice']='혼자 쓰기'
                for row in value['item_decisions']:row['choice_effect']='affects'
        if 'new_items' in props:
            value={'observations':[{'item_id':i['item_id'],'extent':'none','disclosed_content':'없음','evidence':'없음'}
                                    for i in source['item_candidates']],
                   'new_items':[] if source['private_items'] else [
                       {'source_group':'counselor_reaction','content':f'ITEM_SECRET_T{turn}_{suffix}',
                        'withholding_reason':'평가 걱정'} for suffix in ('A','B','C')]}
            if self.fail_item_update_turn==turn:value={'invalid':True}
        # New counselor contract: realistic public-only notes for the mock protocol.
        if 'interventions' in props:
            value['interventions']=[{'kind':value['move'],'quote':value['utterance']}] if value['move'] in ('suggest','interpret','task') else []
            value['reaction_check']={'kind':value['move'] if value['move'] in ('check_in','rupture_explore') else 'none',
                                     'target_turn':value['check_turn'] or value['rupture_turn']}
        if 'response_assessment' in props:
            value['response_assessment']={'event_turn':2 if latest>=2 else 0,'response_present':latest>=2,
                'meaning_sufficient':False,'confirmed_response':'공개 반응','unconfirmed_parts':['수용 정도'] if latest>=2 else []}
        if 'question_id' in props and 'priority' in props:
            events=source.get('events',[])
            value['question_id']=events[0]['question_items'][0]['question_id'] if events else ''
            value['method']='clarify' if events else 'new_work'
        if 'open_question' in props:
            events=source.get('events',[])
            value['open_question']=events[0]['open_questions'][0] if events else ''
            value['method']='clarify' if events else 'new_work'
        if 'correction' in props and 'decision' in props:
            value={'decision':'revise','reason':'선택한 미확인점 연결 필요','correction':'선택한 반응을 명료화하세요.'}
            if self.fail_review:value={'invalid':True}
        if ('updates' in props and 'confirmed_response' in props['updates']['items'].get('properties',{})) or 'confirmed_response' in props:
            events=source.get('events',source.get('recent_interventions',[]))
            required=source.get('required_update_turns',[])
            done={json.loads(c['function']['arguments'])['event_turn'] for m in request['messages'] for c in m.get('tool_calls',[]) if c['function']['name']=='update_event'}
            e=next((e for e in events if e['event_turn'] in set(required)-done),events[0] if events else None)
            update={'event_turn':e['event_turn'],'status':'answered','public_response':PUBLIC,'confirmed_response':PUBLIC,
                'open_questions':e['open_questions'],'related_topics':[],'closed_questions':[],
                'next_action':'clarify','evidence':[{'turn':latest,'role':'client','quote':PUBLIC}]} if e else None
            update_props=props['updates']['items']['properties'] if 'updates' in props else props
            if update and 'question_updates' in update_props:
                del update['open_questions'];del update['closed_questions']
                update.update(question_updates=[],question_closures=[],new_questions=[])
            value={'updates':[update] if update else []} if 'updates' in props else update
        if 'scene_state' in props or 'active' in props:
            state = {'active': [{'kind': 'task_scope', 'issue': f'공개 사안 {latest}', 'counselor_offer': '개인 기록',
                                 'client_position': '', 'agreed_scope': '', 'open_point': '범위'}] if latest else [], 'deferred': []}
            if state['active'] and 'active' in props and 'agreement_basis' in props['active']['items']['properties']:
                state['active'][0].update(agreement_basis='', pending_result='메모를 해 본 결과')
            if 'agenda' in props:
                state['agenda'] = [{'topic': PUBLIC, 'source_turn': latest,
                                    'status': 'deferred'}] if latest else []
            if 'scene_state' in props:
                value['scene_state'] = state
            else:
                value = state
        if 'scope_decision' in props:
            value.update(proposed_action='메모 공동 검토', scope_decision='offer_choice',
                         next_action='함께 검토하고 싶은지 선택을 열어 둔다.')
        if name:
            delta={'tool_calls':[{'index':0,'id':'call_'+uuid.uuid4().hex,'type':'function','function':{'name':name,'arguments':json.dumps(value,ensure_ascii=False)}}]}
            finish='tool_calls'
        else:delta={'content':json.dumps(value,ensure_ascii=False),'reasoning_content':'MOCK_REASON'};finish='stop'
        frame={'choices':[{'index':0,'delta':delta,'finish_reason':finish}], 'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}}
        if self.overflow_selection and 'turns' in props and turn == 4:
            frame = {'choices':[{'delta':{'reasoning_content':'선별 중'}, 'finish_reason':'length'}],
                     'usage':{'prompt_tokens':32482,'completion_tokens':286,'total_tokens':32768}}
        try:
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            self.wfile.write(('data: '+json.dumps(frame)+'\n\ndata: [DONE]\n\n').encode())
        except (BrokenPipeError,ConnectionResetError):pass


class VariantPipelineTests(unittest.TestCase):
    def setUp(self):
        VariantModel.requests=[];VariantModel.fail_review=False
        VariantModel.bad_reaction=None;VariantModel.reaction_attempts=0
        VariantModel.bad_inner=False;VariantModel.inner_attempts=0
        VariantModel.fail_relation_turn=0
        VariantModel.review_decision='revise'
        VariantModel.overflow_selection=False
        VariantModel.edit2_retry_probe=False
        VariantModel.fail_item_update_turn=0
        self.server,self.model,self.temp=fixture(model_handler=VariantModel)
    def tearDown(self):
        for worker in self.server.batch_workers.values():
            worker['flag'].set();worker['thread'].join(10)
        close(self.server,self.model,self.temp)
    def get(self,path):return json.loads(urlopen('http://127.0.0.1:'+str(self.server.server_port)+path).read())
    def job(self,client,counselor='P3rs',turns=3):
        body={'profile_directory':profile_batch.DEFAULT_DIRECTORY,'filenames':['gold_ccd_profile_001.json'],
              'mode':'compare','compare_version':client,'counselor_version':counselor,'turns':turns,'fork_turn':2,'concurrency':1,'retries':0}
        job=json.loads(post(self.server,'/api/profile_batch/create',body))
        post(self.server,'/api/profile_batch/start',{'id':job['id']})
        return self.wait_for_job(job)
    def wait_for_job(self,job):
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            job=self.get('/api/profile_batch/job?id='+job['id'])
            if job['status'] not in ('running','stopping'):return job
            time.sleep(.03)
        self.fail('batch timeout')
    def detail(self,job,branch):
        row=next(r for r in job['rows'] if r['branch']==branch)
        data=self.get('/api/profile_batch/detail?id='+job['id']+'&session_id='+row['session_id'])
        session=data['session']
        data['records']=load({'_storage_dir':session['client_storage_dir']},session['client_version'],session['session_id'])['records']
        return data

    def test_all_clients_fork_and_gate_all_historical_inputs(self):
        for version in CM_VERSIONS:
            with self.subTest(version=version):
                job=self.job(version)
                self.assertEqual(job['status'],'completed',job['rows'])
                provided=self.detail(job,'provided');withheld=self.detail(job,'withheld')
                self.assertEqual(provided['records'][0]['inner'],withheld['records'][0]['inner'])
                for branch,data in [('provided',provided),('withheld',withheld)]:
                    rec=data['records'][-1]
                    self.assertEqual(rec['memory_mode'],branch)
                    if branch=='withheld':
                        self.assertEqual(rec['memory_input'],[])
                        self.assertEqual(rec.get('state_input',[]),[])
                        for req in rec['model_requests']:
                            text=json.dumps(req,ensure_ascii=False)
                            for t in (1,2):self.assertNotIn(f'SECRET_T{t}',text)
                    else:self.assertTrue(rec['memory_input'])
                stages=[r['stage'] for r in provided['records'][-1]['model_requests']]
                expected={'Q3cm_split':['reaction','expression'],'Q3cm_temporal':['temporal'],'Q3cm_state':['refresh','state'],'Q3cm_strict':['refresh','reaction','expression','state'],
                          'Q3cm_strict_compact':['refresh','reaction','expression','state'],
                          'Q3cm_review':['review','revision'],'Q3cm_full':['temporal','reaction','expression','review','revision','state']}
                for s in expected.get(version,[]):self.assertIn(s,stages)
                if version in ('Q3cm_split','Q3cm_full','Q3cm_strict','Q3cm_strict_compact'):
                    trace={s['stage']:s for s in provided['records'][-1]['pipeline']['stages']}
                    rec=provided['records'][-1]
                    self.assertEqual(rec['inner']['appraisal'],trace['reaction']['output']['appraisal'])
                    self.assertEqual(rec['inner']['private_position']['actual_wish'],trace['reaction']['output']['actual_wish'])
                if version in ('Q3cm_state','Q3cm_full','Q3cm_strict','Q3cm_strict_compact'):
                    state=load({'_storage_dir':withheld['session']['client_storage_dir']},version,withheld['session']['session_id'])
                    self.assertEqual({e['origin_turn'] for e in state['event_state']},{1,2,3})
                if version in ('Q3cm_state','Q3cm_strict','Q3cm_strict_compact'):
                    rec=provided['records'][-1]
                    trace={s['stage']:s for s in provided['records'][-1]['pipeline']['stages']}
                    main='inner' if version=='Q3cm_state' else 'reaction'
                    self.assertLess(stages.index('refresh'),stages.index(main))
                    self.assertIn('REFRESHED_SECRET_T',json.dumps(trace[main]['input']['event_state']))
                    self.assertNotIn('event_state',trace['refresh']['input'])
                    self.assertEqual(rec['state_input'],trace[main]['input']['event_state'])
                    self.assertLess(stages.index('utterance'),stages.index('state'))
                if version in ('Q3cm','Q3cm_split','Q3cm_state','Q3cm_strict','Q3cm_strict_compact'):
                    self.assertTrue(provided['records'][-1]['inner']['experience_links'])
                    self.assertEqual(withheld['records'][-1]['inner']['experience_links'],[])
                if version=='Q3cm_tools':self.assertTrue(withheld['records'][-1]['retrievals'])

    def test_edit_stability_pair_corrects_silence_in_both_branches(self):
        from unittest.mock import patch
        from client.memory_access import cm_runtime
        original = cm_runtime.run_turn
        VariantModel.review_decision = 'keep'
        def short_draft(config, req, tool, *args):
            if tool and req['tools'][0]['function']['name'] == 'draft_client_utterance':
                call = tool.call
                tool.call = lambda name, values: call(name, {'utterance':'…'})
            return original(config, req, tool, *args)
        with patch.object(cm_runtime, 'run_turn', short_draft):
            job = self.job('Q4_edit2', 'P4_edit4')
        self.assertEqual(job['status'], 'completed', job['rows'])
        for branch in ('provided', 'withheld'):
            detail = self.detail(job, branch)
            row = detail['records'][-1]
            stages = {s['stage']:s for s in row['pipeline']['stages']}
            self.assertEqual(stages['draft']['output']['utterance'], '…')
            self.assertEqual(stages['review']['output']['decision'], 'keep')
            self.assertEqual(stages['revision']['input']['review']['decision'], 'revise')
            self.assertEqual(row['utterance'], PUBLIC)
            self.assertEqual('selection' in stages, branch == 'provided')
            self.assertEqual('relational_state' in stages['reaction']['input'], branch == 'provided')
            self.assertNotIn('SECRET_T', json.dumps(detail['session']['counselor_checkpoint']))
            if branch == 'provided':
                self.assertNotIn('inner', stages['selection']['input']['private_turns'][0])
                self.assertIn('inner', stages['reaction']['input']['private_turns'][0])
                self.assertEqual(row['selection']['excluded'], [])

    def test_edit_pair_local_retries_and_private_state_boundary(self):
        VariantModel.edit2_retry_probe = True
        job = self.job('Q4_edit1', 'P4_edit2')
        self.assertEqual(job['status'], 'completed', job['rows'])
        for branch in ('provided', 'withheld'):
            detail = self.detail(job, branch)
            record = detail['records'][-1]
            traces = {s['stage']:s for s in record['pipeline']['stages']}
            self.assertIn('intended_message', traces['review']['input']['current_inner']['private_position'])
            state = record['relational_state']
            self.assertEqual(state['unresolved_tension'], 'REL_SECRET_T3')
            self.assertEqual(state['active_boundaries'], 'REL_SECRET_T1' if branch=='provided' else 'REL_SECRET_T3')
            self.assertEqual('relational_state' in traces['state']['input'], branch=='provided')
            cp = detail['session']['counselor_checkpoint']
            self.assertNotIn('SECRET_T', json.dumps(cp))
            row = cp['records'][-1]
            stages = row['pipeline']['stages']
            self.assertCountEqual([s['stage'] for s in stages if s.get('status')=='invalid'],
                                  ['progress', 'revision'])
            self.assertEqual(row['pipeline']['llm_calls'], 9)
            stages = {s['stage']:s for s in stages if s.get('status') != 'invalid'}
            for stage in ('progress','revision'):
                self.assertIn('validation_feedback', stages[stage]['input'])
            self.assertEqual(set(stages['plan']['input']['candidates']), {'attunement','progress'})
            for role in ('attunement','progress'):
                self.assertEqual(set(stages[role]['output']), {'action','proposal','public_basis'})
            self.assertEqual(stages['plan']['input']['planned_turns'], 3)
            board = cp['working_board']
            prev = stages['working_board']['input']['previous_board']
            self.assertEqual(board['consecutive_mode_turns'], prev['consecutive_mode_turns']+1)
            self.assertEqual(stages['review']['input']['working_board'], board)
            self.assertEqual(row['selection_reason']['mode'], 'independent')

    def test_q4_p4_fork_reload_and_review(self):
        for decision in ('keep','revise'):
            with self.subTest(decision=decision):
                VariantModel.review_decision = decision
                job = self.job('Q4','P4')
                self.assertEqual(job['status'],'completed',job['rows'])
                for branch in ('provided','withheld'):
                    detail = self.detail(job,branch)
                    session = detail['session']
                    state = load({'_storage_dir':session['client_storage_dir']},'Q4',session['session_id'])
                    self.assertEqual(state['relational_state']['trust_and_safety'],'REL_SECRET_T3')
                    for turn_record in detail['records'][1:]:
                        turn = turn_record['turn']
                        trace = {s['stage']:s for s in turn_record['pipeline']['stages']}
                        self.assertEqual('revision' in trace,decision=='revise')
                        self.assertEqual(trace['state']['input']['current_utterance'],turn_record['utterance'])
                        for req in turn_record['model_requests']:
                            if req['stage'] in ('draft','review','revision'):
                                system = req['payload']['messages'][0]['content']
                                self.assertNotIn('experience_review',system)
                                self.assertNotIn('experience_links',system)
                        self.assertNotIn('basic_profile',trace['review']['input'])
                        self.assertNotIn('selected_traits',trace['review']['input'])
                        for stage in ('reaction','expression','state'):
                            source = trace[stage]['input']
                            if branch=='provided':
                                self.assertEqual(source['relational_state']['trust_and_safety'],f'REL_SECRET_T{turn-1}')
                            else:
                                self.assertNotIn('relational_state',source)
                        if branch=='withheld':
                            self.assertNotIn('REL_SECRET_T',json.dumps(turn_record['model_requests']))
                    for row in session['counselor_checkpoint']['records']:
                        trace = {s['stage']:s for s in row['pipeline']['stages']}
                        self.assertEqual('revision' in trace,decision=='revise')
                        self.assertEqual(trace['draft']['output'],trace['review']['input']['draft'])
                        for event in trace['review']['input']['events']:
                            self.assertIn('question_items',event)
                            self.assertNotIn('question_serial',event)
                            self.assertNotIn('closed_questions',event)
                        self.assertNotIn('SECRET_T',json.dumps(trace))

    def test_q4_selection_retries_overflow_and_restores_candidates_next_turn(self):
        VariantModel.overflow_selection=True
        job=self.job('Q4','P4',turns=5)
        self.assertEqual(job['status'],'completed',job['rows'])
        records=self.detail(job,'provided')['records']
        for record,offered,selected in zip(records[2:], ([[1,2],[2]], [[1,2,3],[2,3],[3]], [[1,2,3,4]]),
                                           ([2], [], [1,2,3])):
            selection=record['selection']
            self.assertEqual(selection['selected_turns'],selected)
            self.assertEqual([r['turn'] for r in record['memory_input']],selected)
            self.assertEqual(selection['source_count'],record['turn']-1)
            requests=[r['payload'] for r in record['model_requests'] if r['stage']=='selection']
            sources=[json.loads(req['messages'][1]['content']) for req in requests]
            self.assertEqual([[r['turn'] for r in d['private_turns']] for d in sources],offered)
            for req,src,ids in zip(requests,sources,offered):
                self.assertEqual(req['structured_outputs']['json']['properties']['turns']['items']['enum'],ids)
                self.assertEqual(src['public_dialogue'],sources[0]['public_dialogue'])
                self.assertEqual(src['profile'],sources[0]['profile'])
            kept=offered[-1] if selected else []
            self.assertEqual(selection['candidate_turns'],kept)
            self.assertEqual(selection['excluded'],[{'turn':t,'reason':'shortened_output_budget' if record['turn']==4 and t==3 else 'server_context_limit'}
                                                    for t in offered[0] if t not in kept])
        for record in self.detail(job,'withheld')['records'][1:]:
            self.assertEqual(record['selection'],{})

    def test_q4_selection_local_character_limit(self):
        from client.memory_access import cm_runtime
        encode=cm_runtime.encode
        def oversized_selector(req):
            schema=req.get('structured_outputs',{}).get('json',{}).get('properties',{}) if isinstance(req,dict) else {}
            if 'turns' in schema and len(schema['turns']['items']['enum'])>1:
                return 'x'*240001
            return encode(req)
        with patch.object(cm_runtime,'encode',side_effect=oversized_selector):
            job=self.job('Q4','P4')
        self.assertEqual(job['status'],'completed',job['rows'])
        record=self.detail(job,'provided')['records'][-1]
        self.assertEqual(record['selection']['excluded'],[{'turn':1,'reason':'input_char_limit'}])
        self.assertEqual(record['selection']['selected_turns'],[2])
        self.assertEqual(sum(r['stage']=='selection' for r in record['model_requests']),1)

    def test_q4_failed_state_resumes_from_last_committed_relation(self):
        VariantModel.fail_relation_turn = 3
        job = self.job('Q4','P4')
        self.assertEqual(job['status'],'failed')
        for branch in ('provided','withheld'):
            records = self.detail(job,branch)['records']
            self.assertEqual([r['turn'] for r in records],[1,2])
        VariantModel.fail_relation_turn = 0
        post(self.server,'/api/profile_batch/start',{'id':job['id']})
        job = self.wait_for_job(job)
        self.assertEqual(job['status'],'completed',job['rows'])
        for branch in ('provided','withheld'):
            records = self.detail(job,branch)['records']
            self.assertEqual([r['turn'] for r in records],[1,2,3])
            reaction = next(s for s in records[-1]['pipeline']['stages'] if s['stage']=='reaction')
            self.assertEqual(reaction['input'].get('relational_state'),
                             records[1]['relational_state'] if branch=='provided' else None)

    def test_position_and_item_choice_handoffs_in_both_branches(self):
        for version in ('Q3cm_strict_position','Q3cm_strict_items_choice'):
            job=self.job(version)
            self.assertEqual(job['status'],'completed',job['rows'])
            for branch in ('provided','withheld'):
                records=self.detail(job,branch)['records']
                rec=records[-1]
                stages={s['stage']:s for s in rec['pipeline']['stages']}
                if version=='Q3cm_strict_position':
                    position=rec['inner']['current_position']
                    self.assertEqual(position[0]['remaining_position'],'공유는 미정')
                    self.assertEqual(stages['expression']['input']['current_reaction']['current_position'],position)
                    self.assertEqual(stages['utterance']['input']['current_inner']['current_position'],position)
                else:
                    self.assertEqual(stages['utterance']['input']['current_inner']['current_choice'],'혼자 쓰기')
                    self.assertEqual(rec['inner']['item_decisions'],[])
                    if branch=='provided':
                        previous=records[-2]
                        previous_stages={s['stage']:s for s in previous['pipeline']['stages']}
                        candidate=previous_stages['expression']['input']['item_candidates'][1]
                        self.assertEqual(candidate['trigger'],'new_choice')
                        decision=previous['inner']['item_decisions'][1]
                        self.assertEqual((decision['decision'],decision['choice_effect']),('withhold','affects'))
                        self.assertEqual(previous['item_observation']['observations'][1]['extent'],'none')
                        self.assertTrue(stages['item_route']['input']['private_items'])
                    else:
                        self.assertEqual(rec['item_input'],[])
                        self.assertNotIn('item_route',stages)

    def test_compact_strict_keeps_review_and_only_one_expression_reason(self):
        job=self.job('Q3cm_strict_compact')
        self.assertEqual(job['status'],'completed',job['rows'])
        for branch,count in [('provided',7),('withheld',6)]:
            data=self.detail(job,branch);rec=data['records'][-1]
            self.assertEqual(rec['pipeline']['version'],'Q3cm_strict_compact')
            self.assertEqual(rec['pipeline']['llm_calls'],count)
            trace={s['stage']:s for s in rec['pipeline']['stages']}
            output=trace['expression']['output']
            self.assertNotIn('expression_basis',output)
            self.assertEqual(rec['inner']['response_plan']['reason'],output['response_plan']['reason'])
            self.assertNotIn('표현 선택 근거:',rec['inner']['response_plan']['reason'])
            review=rec['inner']['experience_review']
            self.assertEqual({r['origin_turn'] for r in review},set(trace['reaction']['input']['allowed_memory_turns']))
            self.assertIn('withheld_content',rec['inner']['private_position'])
            self.assertIn('withholding_reason',rec['inner']['private_position'])
            for stage in ('reaction','expression','refresh','state'):
                self.assertIn(stage,data['session']['settings']['cm_prompts'])

    def test_item_versions_route_count_and_gate_history(self):
        for version in ('Q3cm_strict_items','Q3cm_strict_compact_items'):
            with self.subTest(version=version):
                job=self.job(version)
                self.assertEqual(job['status'],'completed',job['rows'])
                for branch,count in [('provided',9),('withheld',7)]:
                    data=self.detail(job,branch);session=data['session'];rec=data['records'][-1]
                    saved=load({'_storage_dir':session['client_storage_dir']},version,session['session_id'])
                    self.assertEqual(rec['pipeline']['llm_calls'],count)
                    self.assertEqual(saved['private_items'][1]['withhold_count'],2 if branch=='provided' else 0)
                    self.assertEqual(saved['private_items'][2]['defer_count'],2 if branch=='provided' else 0)
                    self.assertEqual(saved['private_items'][0]['status'],'withheld')  # disclose plan != actual speech
                    stages={s['stage']:s for s in rec['pipeline']['stages']}
                    expression=stages['expression']['output']
                    self.assertEqual('expression_basis' in expression,version=='Q3cm_strict_items')
                    if branch=='withheld':
                        self.assertEqual(rec['item_input'],[])
                        self.assertEqual(rec['inner']['item_decisions'],[])
                        self.assertNotIn('item_route',stages)
                        text=json.dumps(rec['model_requests'])
                        for t in (1,2):self.assertNotIn(f'ITEM_SECRET_T{t}',text)
                    else:
                        self.assertEqual(len(rec['inner']['item_decisions']),3)
                        self.assertEqual(saved['private_items'][0]['review_count'],2)
                    for stage in ('item_route','item_update'):
                        self.assertIn(stage,session['settings']['cm_prompts'])

    def test_item_update_failure_and_resume_do_not_double_count(self):
        VariantModel.fail_item_update_turn=3
        job=self.job('Q3cm_strict_items')
        self.assertEqual(job['status'],'failed')
        def saved_provided():
            data=self.detail(job,'provided');s=data['session']
            return load({'_storage_dir':s['client_storage_dir']},s['client_version'],s['session_id'])
        saved=saved_provided()
        self.assertEqual(len(saved['records']),2)
        self.assertEqual(saved['private_items'][1]['withhold_count'],1)
        VariantModel.fail_item_update_turn=0
        post(self.server,'/api/profile_batch/start',{'id':job['id']})
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            job=self.get('/api/profile_batch/job?id='+job['id'])
            if job['status'] not in ('running','stopping'):break
            time.sleep(.03)
        self.assertEqual(job['status'],'completed',job['rows'])
        saved=saved_provided()
        self.assertEqual(len(saved['records']),3)
        self.assertEqual(saved['private_items'][1]['withhold_count'],2)

    def test_old_frozen_cm_versions_keep_legacy_pipeline(self):
        from client.memory_access.runtime import RUNTIMES
        for version in ('Q3cm','Q3cm_state'):
            runtime=RUNTIMES[version];spec=runtime.specification()
            spec['system_prompt']=spec['system_prompt'].replace('process_revision: 20261113','legacy_revision')
            with ExitStack() as stack:
                stack.enter_context(patch.object(runtime,'specification',return_value=spec))
                if version=='Q3cm_state':
                    stack.enter_context(patch('client.memory_access.cm_runtime.bundle',return_value={'state':'이전 상태 갱신 지침'}))
                job=self.job(version)
            self.assertEqual(job['status'],'completed',job['rows'])
            rec=self.detail(job,'provided')['records'][-1]
            self.assertNotIn('experience_links',rec['inner'])
            self.assertNotIn('refresh',[r['stage'] for r in rec['model_requests']])
            # The fixed session prompt, not newly edited files, controls another turn.
            row=next(r for r in job['rows'] if r['branch']=='provided')
            session=self.detail(job,'provided')['session']
            self.assertNotIn('process_revision: 20261113',session['settings']['system_prompt'])

    def test_reaction_is_repaired_before_expression(self):
        VariantModel.bad_reaction='once'
        job=self.job('Q3cm_split')
        self.assertEqual(job['status'],'completed',job['rows'])
        rec=self.detail(job,'provided')['records'][0]
        stages=[r['stage'] for r in rec['model_requests']]
        self.assertEqual(stages.count('reaction'),2)
        self.assertLess([i for i,s in enumerate(stages) if s=='reaction'][-1],stages.index('expression'))
        repaired=next(r for r in rec['model_requests'] if r['stage']=='reaction' and r['attempt']==1)
        data=json.loads(next(m['content'] for m in repaired['payload']['messages'] if m['role']=='user'))
        self.assertEqual(data['allowed_memory_turns'],[])
        self.assertIn('validation_feedback',data)
        self.assertIn('reaction_repair_1',rec['agent_usage'])
        self.assertEqual(rec['inner']['experience_links'],[])

    def test_persistent_invalid_reaction_never_reaches_expression_or_commit(self):
        VariantModel.bad_reaction='always'
        job=self.job('Q3cm_split')
        self.assertEqual(job['status'],'failed')
        self.assertEqual(VariantModel.reaction_attempts,2)
        tools=[t['function']['name'] for r in VariantModel.requests for t in r.get('tools',[])]
        self.assertNotIn('choose_client_expression',tools)
        self.assertNotIn('commit_client_utterance',tools)
        row=next(r for r in job['rows'] if r['branch']=='common')
        detail=self.get('/api/profile_batch/detail?id='+job['id']+'&session_id='+row['session_id'])
        self.assertEqual(detail['records'],[])

    def test_tool_validation_retries_without_hidden_extra_request(self):
        VariantModel.bad_inner=True
        job=self.job('Q3cm')
        self.assertEqual(job['status'],'completed',job['rows'])
        rec=self.detail(job,'provided')['records'][0]
        self.assertEqual([r['stage'] for r in rec['model_requests']],['trait_router','inner','inner','utterance'])
        self.assertEqual(rec['agent_usage']['inner']['total_tokens'],15)
        self.assertEqual(rec['agent_usage']['inner_repair_1']['total_tokens'],15)
        self.assertEqual(rec['metrics']['llm_usage']['total_tokens'],60)
        for request in VariantModel.requests:
            self.assertNotEqual(request.get('tool_choice'),'none')

    def test_previous_revision_keeps_its_schema(self):
        from client.memory_access.runtime import RUNTIMES
        for version in ('Q3cm','Q3cm_split','Q3cm_state','Q3cm_strict'):
            runtime=RUNTIMES[version];spec=runtime.specification()
            spec['system_prompt']=spec['system_prompt'].replace('20261113_v2','20261113')
            with patch.object(runtime,'specification',return_value=spec):job=self.job(version)
            self.assertEqual(job['status'],'completed',job['rows'])
            rec=self.detail(job,'provided')['records'][-1]
            self.assertEqual(rec['process_revision'],'20261113')
            self.assertNotIn('withheld_groups',rec['inner']['private_position'])

    def test_legacy_cm_full_still_runs_with_original_identity(self):
        job=self.job('cm_full')
        self.assertEqual(job['status'],'completed',job['rows'])
        data=self.detail(job,'provided')
        self.assertEqual(data['session']['client_version'],'cm_full')
        self.assertTrue(data['records'][-1]['memory_input'])
        self.assertIn('state',[r['stage'] for r in data['records'][-1]['model_requests']])

    def test_all_counselors_execute_distinct_stages_without_client_private_data(self):
        for version in RS_VERSIONS:
            with self.subTest(version=version):
                job=self.job('Q3cm_full',version)
                self.assertEqual(job['status'],'completed',job['rows'])
                detail=self.detail(job,'provided');session=detail['session']
                row=session['counselor_checkpoint']['records'][-1]
                self.assertIn('pipeline',row)
                stages=row['pipeline']['stages'];names=[s.get('stage') for s in stages]
                self.assertNotIn('SECRET_T',json.dumps(stages,ensure_ascii=False))
                if version in SCENE_VARIANTS:
                    family, layer = SCENE_VARIANTS[version]
                    by_stage = {s['stage']: s for s in stages}
                    speech_stage = 'draft' if version in ('P4','P4_edit1') else 'main'
                    main = by_stage[speech_stage]['input']
                    expected = {'ledger', speech_stage} if family == 'P3rs_ledger' else {'intervention', 'checking', speech_stage}
                    if version in ('P4','P4_edit1'):
                        expected.update(('review','revision'))
                        self.assertEqual(by_stage['review']['input']['action_plan'], main['action_plan'])
                        self.assertEqual(by_stage['revision']['input']['draft'], by_stage['draft']['output'])
                    if layer in ('scene', 'plan'):
                        updater = 'ledger' if family == 'P3rs_ledger' else 'scene'
                        expected.add(updater)
                        self.assertEqual(by_stage[updater]['input']['previous_scene_state']['active'][0]['issue'], '공개 사안 1')
                        self.assertEqual(main['scene_state'], session['counselor_checkpoint']['scene_state'])
                        self.assertEqual(main['scene_state']['active'][0]['issue'], '공개 사안 2')
                        if family == 'P3rs_dual':
                            for candidate in ('intervention', 'checking'):
                                self.assertEqual(by_stage[candidate]['input']['scene_state'], main['scene_state'])
                    else:
                        self.assertNotIn('scene_state', main)
                    if layer == 'plan':
                        expected.add('plan')
                        self.assertEqual(main['action_plan'], by_stage['plan']['output'])
                        self.assertEqual(by_stage['plan']['input'].get('candidates'), main.get('candidates'))
                        if version in ('P3rs_dual_plan_scope','P4','P4_edit1'):
                            self.assertEqual(by_stage['plan']['input']['scene_state']['active'][0]['pending_result'],'메모를 해 본 결과')
                            self.assertEqual(main['action_plan']['scope_decision'],'offer_choice')
                            self.assertNotEqual(main['action_plan']['next_action'],main['action_plan']['proposed_action'])
                        if version == 'P4_edit1':
                            previous_stages = session['counselor_checkpoint']['records'][-2]['pipeline']['stages']
                            previous_plan = next(s['output'] for s in previous_stages if s['stage']=='plan')
                            self.assertEqual(by_stage['plan']['input']['previous_plan'],
                                             {k: previous_plan[k] for k in ('direction','next_action')})
                            self.assertEqual(by_stage['scene']['input']['previous_scene_state']['agenda'][0]['source_turn'],1)
                            self.assertEqual(by_stage['plan']['input']['scene_state']['agenda'],
                                             [{'topic': PUBLIC, 'source_turn': 2, 'status':'deferred'}])
                        elif version == 'P4':
                            self.assertNotIn('previous_plan', by_stage['plan']['input'])
                            self.assertNotIn('agenda', main['scene_state'])
                    self.assertEqual(set(names), expected)
                    self.assertEqual(row['pipeline']['llm_calls'], len(expected))
                if version=='P3rs_sub_gate':
                    first=session['counselor_checkpoint']['records'][0]
                    self.assertEqual(first['observer']['recommend'],'continue')
                    main=next(s for s in first['pipeline']['stages'] if s.get('stage')=='main')
                    self.assertNotIn('CONTINUE_DIRECTION_SENTINEL',json.dumps(main['input']))
                if version=='P3rs_observe':
                    main=next(s for s in stages if s.get('stage')=='main')
                    self.assertIn('observations',main['input']);self.assertNotIn('advice',main['input'])
                if version in ('P3rs_dual','P3rs_full'):
                    for s in ('intervention','checking'):
                        self.assertIn(s,names)
                        self.assertNotIn('candidates',next(x for x in stages if x.get('stage')==s)['input'])
                if version in ('P3rs_review','P3rs_full'):
                    self.assertIn('revision',names)
                    review=next(s for s in stages if s.get('stage')=='review')
                    self.assertNotIn('pipeline',json.dumps(review['input']['recent_actions']))
                if version in ('P3rs_ledger','P3rs_tools','P3rs_dual','P3rs_followup'):
                    self.assertEqual(row['process_revision'],'20261115')
                    self.assertIn('followup_updates',row)
                if version=='P3rs_dual':self.assertEqual(row['selection_reason']['selected'],'checking')
                if version=='P3rs_followup':
                    self.assertIn('followup',names)
                    self.assertIn('focus_review',names)
                    self.assertIn('revision',names)
                    self.assertFalse(row['focus_review']['revision_rechecked'])
                    self.assertEqual(row['followup_plan']['priority'],'followup')
                    self.assertNotIn(row['move'],('suggest','interpret','task'))
                if version=='P3rs_tools':
                    self.assertGreater(row['pipeline']['tool_calls'],1)
                    self.assertIn('update_event',[s.get('name') for s in stages])
                self.assertEqual(session['settings']['rs_prompt_bundle'],session['counselor_checkpoint']['prompt_bundle'])

    def test_previous_counselor_revision_runs_without_new_stage_or_fields(self):
        from counselor.rs_variants.runtime import RUNTIMES, bundle
        for version in ('P3rs_ledger','P3rs_tools','P3rs_dual','P3rs_followup'):
            with self.subTest(version=version):
                runtime=RUNTIMES[version];spec=runtime.specification()
                spec['system_prompt']=spec['system_prompt'].replace('20261114','20261113')
                old=bundle(version);old['system']=spec['system_prompt'];old.pop('focus_review',None)
                with patch.object(runtime,'specification',return_value=spec), patch('counselor.rs_variants.runtime.bundle',return_value=old):
                    job=self.job('Q3cm',version)
                self.assertEqual(job['status'],'completed',job['rows'])
                row=self.detail(job,'provided')['session']['counselor_checkpoint']['records'][-1]
                self.assertEqual(row['process_revision'],'20261113')
                self.assertNotIn('reaction_check',row)
                self.assertNotIn('focus_review',[s.get('stage') for s in row['pipeline']['stages']])

    def test_followup_review_failure_does_not_publish_draft(self):
        VariantModel.fail_review=True
        job=self.job('Q3cm','P3rs_followup')
        self.assertEqual(job['status'],'failed')
        row=next(r for r in job['rows'] if r['branch']=='common')
        detail=self.get('/api/profile_batch/detail?id='+job['id']+'&session_id='+row['session_id'])
        # Default opening is seeded; no model-generated counselor turn is committed.
        self.assertEqual(sum(m['role']=='counselor' for m in detail['session']['public_dialogue']),1)
        self.assertFalse((detail['session'].get('counselor_checkpoint') or {}).get('records'))

    def test_failed_review_does_not_commit_a_draft(self):
        VariantModel.fail_review=True
        job=self.job('Q3cm_review')
        self.assertEqual(job['status'],'failed')
        row=next(r for r in job['rows'] if r['branch']=='common')
        detail=self.get('/api/profile_batch/detail?id='+job['id']+'&session_id='+row['session_id'])
        self.assertEqual(detail['records'],[])
        self.assertEqual(len(detail['session']['public_dialogue']),1)

    def test_version_lists_and_prompt_sources(self):
        options=self.get('/api/profile_batch/options')
        self.assertTrue(set(CM_VERSIONS)<={r['id'] for r in options['compare']['versions']})
        self.assertTrue(set(RS_VERSIONS)<={r['id'] for r in options['counselors']})
        for version in CM_VERSIONS:
            self.get('/api/prompts/source?role=client&version='+version+'&kind=system')
        for version in RS_VERSIONS:
            for kind in ('system','user'):
                self.get('/api/prompts/source?role=counselor&version='+version+'&kind='+kind)


class VariantStateTests(unittest.TestCase):
    def test_candidate_quote_similarity_within_one_public_turn(self):
        from counselor.rs_variants.runtime import evidence_ok
        public = [{'role':'client','content':'앞부분 ABCDEFGHIJ 뒷부분'},
                  {'role':'counselor','content':'다른 발화입니다'},
                  {'role':'client','content':'두 번째 답변입니다'}]
        for quote in ('ABCDEFGHIJ', 'ABXDEFGHIJ', 'ABCDXEFGHIJ'):
            evidence_ok([{'turn':1,'role':'client','quote':quote}], public, allow_close_quote=True)
        for turn, role, quote in [(1,'client','ABXYEFGHIJ'), (1,'client','ABXDEFGHI'),
                                  (1,'client',' '), (2,'client','ABXDEFGHIJ'),
                                  (1,'counselor','ABXDEFGHIJ'), (3,'client','ABCDEFGHIJ')]:
            with self.subTest(turn=turn, role=role, quote=quote), self.assertRaises(ValueError):
                evidence_ok([{'turn':turn,'role':role,'quote':quote}], public, allow_close_quote=True)
        with self.assertRaises(ValueError):
            evidence_ok([{'turn':1,'role':'client','quote':'ABXDEFGHIJ'}], public)

    def test_p4_wire_choices_only_include_available_candidates(self):
        from counselor.rs_variants import process_ids
        from counselor.rs_variants.runtime import SCHEMA
        base = process_ids.speech_schema(SCHEMA, dual=True)
        for intervention in ('none','suggest'):
            for checking in ('none','check_in'):
                candidates = {'intervention':{'action':intervention}, 'checking':{'action':checking}}
                schema = process_ids.candidate_speech_schema(base, candidates)
                choices = schema['properties']['selection_reason']['properties']['choice']['enum']
                expected = ['other_independent']
                if intervention != 'none': expected += ['intervention_direct','intervention_modified']
                if checking != 'none': expected += ['checking_direct','checking_modified']
                self.assertCountEqual(choices, expected)
        self.assertIn('selected',base['properties']['selection_reason']['properties'])

    def test_empty_selector_with_normal_output_exhaustion_keeps_candidates(self):
        from client.Q3.tool_loop import EmptyTextResponse
        from client.memory_access.cm_selection import detect_server_overflow
        for finish, limit, usage in [('length',286,{'prompt_tokens':32482,'completion_tokens':286,'total_tokens':32768}),
                                     ('length',4096,{}),
                                     ('stop',4096,{'prompt_tokens':32482,'completion_tokens':286,'total_tokens':32768})]:
            with self.assertRaises(EmptyTextResponse), detect_server_overflow(limit):
                raise EmptyTextResponse(finish, usage)

    def test_selector_only_trims_confirmed_context_errors(self):
        from io import BytesIO
        from urllib.error import HTTPError
        from client.memory_access.cm_selection import detect_server_overflow, SelectionOverflow

        for message in (json.dumps({"message":"This model's maximum context length is 32768 tokens."}),
                        "모델 오류 응답: {'message': 'The decoder prompt (length 101) is longer than the maximum model length of 100.'}"):
            with self.assertRaises(SelectionOverflow), detect_server_overflow():
                raise ValueError(message)
        for error in (ValueError('실험 응답 필드 오류'), ValueError('cm 단계 응답이 완료되지 않았습니다: selection'),
                      ConnectionError('connection lost')):
            with self.assertRaises(type(error)) as caught, detect_server_overflow():
                raise error
            self.assertIs(caught.exception,error)
        body=b'{"error":{"message":"invalid structured outputs"}}'
        with self.assertRaises(HTTPError) as caught, detect_server_overflow():
            raise HTTPError('http://localhost',400,'Bad Request',{},BytesIO(body))
        self.assertEqual(caught.exception.read(),body)

    def test_private_gate_includes_derived_state(self):
        ctx={'records':[{'secret':'original'}],'saved':{'event_state':[{'secret':'derived'}]}}
        self.assertEqual(memory_access(ctx,{'compare_memory_mode':'withheld'}),([],[]))
        self.assertEqual(memory_access(ctx,{'compare_memory_mode':'provided'}),(ctx['records'],ctx['saved']['event_state']))

    def test_state_origins_are_immutable_and_unavailable_origins_rejected(self):
        old=[{'origin_turn':1,'original_reaction':{'feeling':'then'},'original_position':{}}]
        update={'origin_turn':1,'current_meaning':'now','disclosure':'voiced','evidence_turns':[2],'change_reason':'new context'}
        got=merge_state(old,[update],{1:{'inner':{}}},2)
        self.assertEqual(got[0]['original_reaction'],{'feeling':'then'})
        self.assertNotIn('current_meaning',old[0])
        with self.assertRaises(ValueError):merge_state(old,[update],{},2)

    def test_counselor_notes_need_public_evidence_and_asking_is_not_resolution(self):
        public=[{'role':'counselor','content':'제안'},{'role':'client','content':'네'}]
        events=[{'event_turn':1,'utterance':'제안','status':'unconfirmed'}]
        update={'event_turn':1,'status':'answered','public_response':'네','unresolved':'','evidence':[{'turn':1,'role':'client','quote':'invented'}]}
        with self.assertRaises(ValueError):update_ledger(events,[update],public)
        parsed={'move':'check_in','check_turn':1,'rupture_turn':0,'utterance':'어땠나요?'}
        self.assertEqual(commit_ledger(events,parsed,2)[0]['status'],'asked')
        self.assertEqual(events[0]['status'],'unconfirmed')

    def test_experience_links_cannot_invent_or_skip_strict_origins(self):
        from client.memory_access.cm_runtime import validate_links
        link={'origin_turn':1,'status':'maintained','reason':'근거','influence':'영향','evidence_turns':[2]}
        validate_links([link],{1},2,True)
        with self.assertRaises(ValueError):validate_links([link],set(),2)
        with self.assertRaises(ValueError):validate_links([],{1},2,True)
        with self.assertRaises(ValueError):validate_links([link,link],{1},2)
        validate_links([],set(),2,True)

    def test_question_keeps_event_until_actual_public_reply(self):
        from counselor.rs_variants import followup
        public=[{'role':'counselor','content':'제안'},{'role':'client','content':'네'}]
        parsed={'move':'check_in','check_turn':1,'rupture_turn':0,'utterance':'어떻게 들렸나요?','followup_updates':[]}
        events=followup.finish([],parsed,public)
        self.assertEqual(events[0]['last_question_turn'],2)
        self.assertEqual(events[0]['status'],'asked')
        update={'event_turn':1,'status':'answered','public_response':'네','unresolved':'아직 모름',
                'evidence':[{'turn':1,'role':'client','quote':'네'}]}
        with self.assertRaises(ValueError):followup.apply_updates(events,[update],public)
        public += [{'role':'counselor','content':'어떻게 들렸나요?'},{'role':'client','content':'좀 부담됐어요'}]
        update.update(public_response='부담',evidence=[{'turn':2,'role':'client','quote':'부담됐어요'}])
        result=followup.apply_updates(events,[update],public)
        self.assertEqual(result[0]['status'],'answered')
        self.assertEqual(followup.summary(result)[0]['unresolved'],'아직 모름')
        self.assertEqual(events[0]['status'],'asked')

    def test_freeze_does_not_reload_changed_aux_prompts(self):
        request={'counselor_version':'P3rs_full'};freeze(request)
        original=copy.deepcopy(request)
        with patch('counselor.rs_variants.runtime.bundle',return_value={'system':'changed'}):freeze(request)
        self.assertEqual(request,original)


if __name__=='__main__':unittest.main()

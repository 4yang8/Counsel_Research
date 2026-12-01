#!/usr/bin/env python3
"""Freeze latest batches, run blinded Codex judges, summarize and plot."""
import argparse
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from datetime import datetime, timezone

from data import discover, extract, packet, read, write, digest, file_hash
from schema import SCHEMAS, validate, RUBRIC_VERSION
from progress import Progress, read_json_progress
from result_store import initialize, manifest_at, input_packet, task_state, save_task, prime_inputs
from output_layout import reserve_run, AXIS_DIR, COMBO_DIR, area_label

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def implementation():
    files = [HERE/n for n in ('run.py','data.py','schema.py','report.py','result_store.py','progress.py','area2.py','area2_schema.py','area2_report.py','area2_validation.py','output_layout.py','combo_figures.py','area3.py','area3_schema.py','area3_validation.py','area3_metrics.py','area3_report.py','graph_guides.py','core.py','core_schema.py','core_validation.py','core_metrics.py','core_report.py','real.py','real_schema.py','real_metrics.py','real_strict_metrics.py','real_report.py','scope_analysis.py','scope_report.py','scope_figures.py')]
    files += sorted(HERE.glob('area5*.py')) + sorted(HERE.glob('area6*.py')) + sorted(HERE.glob('area_final*.py'))
    files += sorted((HERE/'prompts').rglob('*.md'))
    return {str(p.relative_to(HERE)):file_hash(p) for p in files}


AGENTS=('codex','claude')
CLAUDE_EFFORTS=('low','medium','high','xhigh','max')


def agent_of(config):
    """Evaluator CLI. Missing key means codex so frozen older manifests keep their meaning."""
    agent=config.get('agent','codex')
    if agent not in AGENTS:
        raise ValueError(f'agent must be one of {AGENTS}, got {agent!r}')
    return agent


def cli_command(config, sandbox, schema_file, output):
    if agent_of(config)=='claude':
        # No built-in tools, MCP, skills or settings/CLAUDE.md; the structured answer arrives
        # in the final stream-json result event and is written to `output` by finish_agent().
        return ['claude','-p','--model',config['model'],'--effort',config['effort'],
                '--tools','','--strict-mcp-config','--disable-slash-commands','--setting-sources','',
                '--no-session-persistence','--output-format','stream-json','--verbose',
                '--json-schema',json.dumps(read(schema_file),ensure_ascii=False)]
    local_flags=[]
    if os.environ.get('COUNSEL_EVAL_LOCAL')=='1':
        local_flags=['-c','sqlite_home='+json.dumps(os.environ['CODEX_HOME'])]
    return ['codex','exec',*local_flags,'--ignore-user-config','--ephemeral','--skip-git-repo-check',
            '--sandbox','read-only','--cd',str(sandbox),'--model',config['model'],
            '-c',f'model_reasoning_effort={json.dumps(config["effort"])}',
            '-c','approval_policy="never"','-c','project_doc_max_bytes=0',
            '-c','web_search="disabled"','-c','features.shell_tool=false',
            '-c','features.multi_agent=false','-c','features.apps=false',
            '-c','features.skill_search=false','-c','features.skip_host_skill_discovery=true',
            '--output-schema',str(schema_file),'--output-last-message',str(output),
            '--json','--color','never','-']


def preflight(config):
    if agent_of(config)=='claude':
        if not shutil.which('claude'):
            raise RuntimeError('claude CLI not found in PATH. Install/login before evaluation.')
        version=subprocess.run(['claude','--version'],capture_output=True,text=True,check=True).stdout.strip()
        help_text=subprocess.run(['claude','--help'],capture_output=True,text=True,check=True).stdout
        for flag in ('--json-schema','--no-session-persistence','--tools','--setting-sources','--effort'):
            if flag not in help_text:
                raise RuntimeError(f'Installed claude CLI lacks required {flag}; update CLI (no fallback used).')
        if config['effort'] not in CLAUDE_EFFORTS:
            raise RuntimeError(f'claude effort must be one of {CLAUDE_EFFORTS}: {config["effort"]}')
        return {'agent':'claude','cli':version,'model':config['model'],'effort':config['effort'],
                'model_in_local_catalog':None,'supported_efforts':list(CLAUDE_EFFORTS)}
    if not shutil.which('codex'):
        raise RuntimeError('codex CLI not found in PATH. Install/login before evaluation.')
    version=subprocess.run(['codex','--version'],capture_output=True,text=True,check=True).stdout.strip()
    help_text=subprocess.run(['codex','exec','--help'],capture_output=True,text=True,check=True).stdout
    for flag in ('--ignore-user-config','--ephemeral','--output-schema'):
        if flag not in help_text:
            raise RuntimeError(f'Installed CLI lacks required {flag}; update CLI (no fallback used).')
    cache=Path(os.environ.get('CODEX_HOME',str(Path.home()/'.codex')))/'models_cache.json'
    matched=None
    if cache.exists():
        matched=next((m for m in read(cache).get('models',[]) if m.get('slug')==config['model']),None)
        if matched:
            supported=[x['effort'] for x in matched.get('supported_reasoning_levels',[])]
            if supported and config['effort'] not in supported:
                raise RuntimeError(f'{config["model"]} does not list effort {config["effort"]}: {supported}')
    return {'agent':'codex','cli':version,'model':config['model'],'effort':config['effort'],
            'model_in_local_catalog':matched is not None,
            'supported_efforts':None if matched is None else [x['effort'] for x in matched.get('supported_reasoning_levels',[])]}


def read_events(path, errors=None):
    usage={};tools=[]
    for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
        try:e=json.loads(line)
        except ValueError:continue
        if errors is not None and e.get('type') in ('error','turn.failed'):
            detail=e.get('error') or e.get('message') or e
            if isinstance(detail,dict):detail=detail.get('message') or json.dumps(detail,ensure_ascii=False)
            detail=str(detail)
            if detail not in errors:errors.append(detail)
        if e.get('type')=='turn.completed':
            for k,v in (e.get('usage') or {}).items():
                if isinstance(v,(int,float)):usage[k]=usage.get(k,0)+v
        item=e.get('item') or {}
        it=item.get('type','')
        if it in ('command_execution','mcp_tool_call','web_search','file_change','collab_tool_call') or 'tool_call' in it:
            tools.append(it)
    if tools:
        raise ValueError('Judge used tools; blinded evaluation rejected: '+str(tools))
    return usage


def read_claude_events(path, answer_file, errors=None):
    """Parse claude stream-json: reject real tool use, collect usage, write the structured answer."""
    usage={};final=None;tools=[]
    for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
        try:e=json.loads(line)
        except ValueError:continue
        if e.get('type')=='assistant':
            for block in (e.get('message') or {}).get('content') or []:
                # StructuredOutput is the CLI's internal JSON-schema return channel, not an external tool.
                if isinstance(block,dict) and block.get('type') in ('tool_use','server_tool_use') and block.get('name')!='StructuredOutput':
                    tools.append(block.get('name') or block['type'])
        elif e.get('type')=='result':
            final=e
    if tools:
        raise ValueError('Judge used tools; blinded evaluation rejected: '+str(tools))
    if final is None:
        raise RuntimeError('claude produced no result event')
    for k,v in (final.get('usage') or {}).items():
        if isinstance(v,(int,float)) and not isinstance(v,bool):usage[k]=v
    if final.get('total_cost_usd') is not None:usage['total_cost_usd']=final['total_cost_usd']
    if final.get('is_error') or final.get('subtype')!='success':
        detail=str(final.get('result') or final.get('subtype') or final.get('api_error_status') or 'error')
        if errors is not None:errors.append(detail)
        raise RuntimeError('claude error: '+detail[:4000])
    if not isinstance(final.get('structured_output'),dict):
        raise ValueError('claude returned no structured_output: '+str(final.get('result'))[:500])
    write(answer_file,final['structured_output'])
    return usage


def judge(run,task,config):
    run=Path(run)
    manifest=manifest_at(str(run.resolve()))
    try:
        p=input_packet(run,task)
    except ValueError as exc:
        if not task.get('depends_on'):raise
        save_task(run,task,{'status':'blocked','error':str(exc)})
        return 'blocked'
    if task['kind'] in ('anchors','trajectory') or task['kind'].startswith(('a3_','core_')):
        if task['kind'].startswith('core_'):
            from core import automatic_result
        elif task['kind'].startswith('a3_'):
            from area3 import automatic_result
        else:
            from area2 import automatic_result
        automatic=automatic_result(p,task['kind'])
        if automatic is not None:
            validate(automatic,p,task['kind'])
            save_task(run,task,{'status':'completed','result':automatic,'automatic':True,'elapsed_seconds':0,'usage':{},
                               **({'fixed_anchors':p['anchors'],'anchor_selection_task':task['depends_on']} if task['kind'] in ('trajectory','core_trajectory') else {}),
                               **({'fixed_seeds':p['seeds'],'seed_selection_task':task['depends_on']} if task['kind']=='a3_process' else {})})
            return 'completed'
    prompt=manifest['prompts'][task['kind']]
    if task['kind'] not in ('area5_public_anchors', 'area_final_public_anchors'):
        prompt=manifest['prompts']['common']+'\n\n'+prompt
    prompt+='\n\n평가 입력 JSON:\n'+json.dumps(p,ensure_ascii=False)
    if task['kind'] in ('public','private'):
        required=[t['turn'] for t in p['turns'] if task['kind']=='private' or t['turn']>=p['scope']['counselor_start']]
        field='hidden_reactions' if task['kind']=='private' else 'counselor_actions'
        prompt+=f'\n\n누락 점검: {field} 배열에 반드시 포함할 turn 목록은 {required}이다. 각 번호를 정확히 한 번씩 포함하라.'
    elif task['kind']=='a3_process':
        prompt+='\n\n고정 추적 ID: '+json.dumps([s['id'] for s in p['seeds']])+'. traces에 모든 ID를 한 번씩 포함하라.'
    elif task['kind'] in ('trajectory','core_trajectory'):
        prompt+='\n\n고정 추적 ID: '+json.dumps([a['id'] for a in p['anchors']])+'. 모든 ID에 정확히 하나의 traces 항목을 출력하라.'
    agent=agent_of(config)
    fingerprint=digest({'prompt':prompt,'model':config['model'],'effort':config['effort'],
                        'schema':SCHEMAS[task['kind']],'implementation':manifest['implementation'],
                        **({'agent':agent} if agent!='codex' else {})})
    item_review = None
    if task['kind'].startswith('area5_'):
        from area5_validation import review as item_review
    if task['kind'].startswith('area6_'):
        from area6_validation import review as item_review
    if task['kind'].startswith('area_final_'):
        from area_final_validation import review as item_review
    # Preserve raw ratings and a join-ready, validated projection for consumers.
    project = bool(item_review and task['kind'] not in ('area5_private', 'area_final_private'))
    prior=task_state(run,task)
    if prior.get('status')=='completed' and prior.get('fingerprint')==fingerprint:
        try:
            if item_review:
                _, audit = item_review(prior.get('raw_result', prior['result']), p, task['kind'])
                if audit['quality'] in ('complete', 'partial'):
                    return 'cached_partial' if audit['quality'] == 'partial' else 'cached'
                raise ValueError('No usable area5 observations')
            validate(prior['result'],p,task['kind'])
            return 'cached_partial' if prior.get('validation',{}).get('quality') in ('partial','unusable') else 'cached'
        except Exception:pass
    start=time.monotonic();error='';total_usage=dict(prior.get('usage') or {})
    history=list(prior.get('failed_attempts',[]))
    first=prior.get('attempt',0)+1
    partial_response = None
    result=None
    for attempt in range(first,first+config['retries']+1):
        result=None
        validation={}
        full_prompt=prompt+(f'\n\n직전 응답 검증 실패: {error}\n스키마와 근거/턴 규칙을 지켜 새로 평가하라.' if error else '')
        save_task(run,task,{'status':'running','fingerprint':fingerprint,'attempt':attempt,
                           'usage':total_usage,'failed_attempts':history})
        try:
            if len(full_prompt)>config['max_input_chars']:
                raise ValueError('Input too large; not silently truncating. Increase max_input_chars or add a documented window adapter.')
            # All CLI artifacts are temporary, including stdout/stderr and raw JSON.
            # No input/version paths are exposed to the judge.
            with tempfile.TemporaryDirectory(prefix='counsel-judge-') as td:
                td=Path(td)
                schema_file=td/'schema.json';answer_file=td/'answer.json'
                write(schema_file,SCHEMAS[task['kind']])
                command=cli_command(config,td,schema_file,answer_file)
                with (td/'events.jsonl').open('w',encoding='utf-8') as out, (td/'stderr.txt').open('w',encoding='utf-8') as err:
                    proc=subprocess.run(command,input=full_prompt,text=True,stdout=out,stderr=err,cwd=td,
                                        timeout=config['timeout_seconds'])
                api_errors=[]
                if agent=='claude':
                    try:usage=read_claude_events(td/'events.jsonl',answer_file,api_errors)
                    except RuntimeError:
                        if proc.returncode:
                            tail=(td/'stderr.txt').read_text(encoding='utf-8',errors='replace')[-1600:]
                            raise RuntimeError(f'claude exit {proc.returncode}: '+(api_errors[-1][:4000]+'\n' if api_errors else '')+tail)
                        raise
                else:
                    usage=read_events(td/'events.jsonl',api_errors)
                for k,v in usage.items():total_usage[k]=total_usage.get(k,0)+v
                if proc.returncode:
                    tail=(td/'stderr.txt').read_text(encoding='utf-8',errors='replace')[-1600:]
                    detail='\n'.join(message[:4000] for message in api_errors[-3:])
                    raise RuntimeError(f'{agent} exit {proc.returncode}: '+(detail+'\n'+tail if detail else tail))
                result=read(answer_file)
                if item_review:
                    clean, validation = item_review(result, p, task['kind'])
                    if validation['quality'] != 'complete':
                        if validation['quality'] == 'partial':
                            partial_response = (result, clean, validation, attempt)
                        if validation['quality'] == 'unusable' or attempt < first + config['retries']:
                            issues = validation['dropped_items'][:3]
                            raise ValueError('항목 판정 오류: ' + '; '.join(
                                f"{i['path']} {i['reason']}" for i in issues))
                else:
                    validate(result,p,task['kind'])
                if task['kind'] in ('real','real_strict'):
                    from real_schema import review as review_real
                    _,validation=review_real(result,p,task['kind'])
                if task['kind'] in ('a3_process','a3_counselor','a3_traits'):
                    from area3_validation import review as review3
                    _,validation=review3(result,p,task['kind'])
                if task['kind'] in ('trajectory','core_trajectory'):
                    if task['kind']=='core_trajectory':
                        from core_validation import review
                    else:
                        from area2_validation import review
                    _,validation=review(result,p)
                elif task['kind'] in ('anchors','core_anchors','scope','scope_strict') and result.get('packet_id')!=p['packet_id']:
                    validation={'quality':'complete','warnings':[{'code':'packet_id_echo_mismatch','returned':result.get('packet_id'),'assigned':p['packet_id']}]}
            save_task(run,task,{'status':'completed','fingerprint':fingerprint,'attempt':attempt,
                               'elapsed_seconds':round(time.monotonic()-start,3),'usage':total_usage,
                               'failed_attempts':history,'result':clean if project else result,'validation':validation,
                               **({'raw_result':result} if project and result != clean else {}),
                               **({'fixed_anchors':p['anchors'],'anchor_selection_task':task['depends_on']} if task['kind'] in ('trajectory','core_trajectory') else {}),
                               **({'fixed_seeds':p['seeds'],'seed_selection_task':task['depends_on']} if task['kind']=='a3_process' else {})})
            return 'partial' if validation.get('quality') in ('partial','unusable') else 'completed'
        except Exception as exc:
            error=str(exc)
            history.append({'attempt':attempt,'error':error})
            fatal_runtime=isinstance(exc,RuntimeError) and any(x in error.lower() for x in ('unsupported','not supported','unauthorized','model not found','authentication','invalid_json_schema','invalid schema for response_format','not_found_error','invalid x-api-key','not logged in','invalid api key','credit balance'))
            if fatal_runtime or error.startswith(('Input too large','Judge used tools')):
                break
    if partial_response is not None:
        raw, clean, audit, source_attempt = partial_response
        save_task(run,task,{'status':'completed','fingerprint':fingerprint,'attempt':attempt,
                           'result_attempt':source_attempt,'result':clean if project else raw,'validation':audit, **({'raw_result':raw} if project and raw != clean else {}),
                           'elapsed_seconds':round(time.monotonic()-start,3),'usage':total_usage,
                           'failed_attempts':history})
        return 'partial'
    save_task(run,task,{'status':'failed',**({'validation':validation} if item_review and validation else {}),'fingerprint':fingerprint,'error':error,'attempt':attempt,
                       'elapsed_seconds':round(time.monotonic()-start,3),'usage':total_usage,
                       'failed_attempts':history,'unvalidated_result':result})
    return 'failed'


def stage_progress(label):
    bar=None
    def update(done,total):
        nonlocal bar
        if bar is None: bar=Progress(label,total)
        bar.update(done)
        if done==total: bar.close()
    return update


def rubric_version(config):
    if config.get('evaluation_area') == 'area_final':
        from area_final_schema import rubric_version_for
        return rubric_version_for(config)
    if config.get('evaluation_area') == 6:
        from area6_schema import RUBRIC_VERSION as version
        return version
    if config.get('evaluation_area') == 5:
        from area5_schema import RUBRIC_VERSION as version
        return version
    if config.get('evaluation_area')=='scope_strict':
        from scope_analysis import STRICT_VERSION as version
        return version
    if config.get('evaluation_area')=='scope':
        from scope_analysis import RUBRIC_VERSION as version
        return version
    if config.get('evaluation_area')=='real_strict':
        from real_schema import STRICT_VERSION as version
        return version
    if config.get('evaluation_area')=='real':
        from real_schema import RUBRIC_VERSION as version
        return version
    if config.get('evaluation_area',1)==4:
        from core_schema import RUBRIC_VERSION as version
        return version
    if config.get('evaluation_area',1)==3:
        from area3_schema import RUBRIC_VERSION as version
        return version
    if config.get('evaluation_area',1)==2:
        from area2_schema import RUBRIC_VERSION as version
        return version
    return RUBRIC_VERSION


def rubric_prompts(config):
    area=config.get('evaluation_area',1)
    if area in ('real_strict','scope_strict'):
        base = area.removesuffix('_strict')
        prompts = rubric_prompts({'evaluation_area':base})
        supplement = (HERE/'prompts'/area/'dialogue.md').read_text(encoding='utf-8')
        return {'common':prompts['common'], area:prompts[base]+'\n\n'+supplement}
    if area in ('real','scope'):
        return {key:(HERE/f'prompts/{area}/{name}.md').read_text(encoding='utf-8') for key,name in [('common','common'),(area,'dialogue')]}
    if area=='area_final':
        from area_final_schema import normalize_mode
        if normalize_mode(config)=='pairwise':
            return {key:(HERE/'prompts/area_final'/f'{name}.md').read_text(encoding='utf-8')
                    for key,name in [('common','common_pair'),('area_final_public_pair','public_pair'),('area_final_private_pair','private_pair')]}
        return {key:(HERE/'prompts/area_final'/f'{name}.md').read_text(encoding='utf-8')
                for key,name in [('common','common_single'),('area_final_private','private'),('area_final_public_anchors','anchors'),
                                 ('area_final_public_client','public_client'),('area_final_public_counselor','public_counselor'),
                                 ('area_final_public_dialogue','public_dialogue')]}
    if area==6:
        return {key:(HERE/'prompts/area6'/f'{name}.md').read_text(encoding='utf-8')
                for key,name in [('common','common'),('area6_public_pair','public'),('area6_private_pair','private')]}
    if area==5:
        return {key:(HERE/'prompts/area5'/f'{name}.md').read_text(encoding='utf-8')
                for key,name in [('common','common'),('area5_private','private'),('area5_public','public'),('area5_public_anchors','anchors')]}
    if area==4:
        return {('core_'+n if n!='common' else n):(HERE/f'prompts/core/{n}.md').read_text(encoding='utf-8') for n in ('common','anchors','trajectory')}
    names=('common','public','private') if area==1 else ('common','anchors','trajectory') if area==2 else ('common','seeds','process','counselor','traits')
    return {('a3_'+n if area==3 and n!='common' else n):(HERE/f'prompts/area{area}/{n}.md').read_text(encoding='utf-8') for n in names}


def prepare(config,args):
    batch_ids=args.batch or config.get('batches',[])
    if not isinstance(batch_ids,list) or any(not isinstance(b,str) or not b for b in batch_ids):
        raise ValueError('batches must be a list of nonempty batch IDs')
    partial=config.get('allow_partial',False)
    selected,excluded=discover(ROOT,config['counselors'],config['clients'],batch_ids,getattr(args,'storage_root',None),allow_partial=partial,progress=stage_progress('평가 대상 배치 조회'))
    area = config.get('evaluation_area')
    is_final_pair = area == 'area_final' and config.get('final_mode', 'single') == 'pairwise'
    docs,batches=extract(ROOT,selected,args.max_profiles,allow_partial=partial,progress=stage_progress('원본 대화·내면 읽기'), whole_dialogue=area in (5,6,'area_final'), skip_unpaired=(area == 6 or is_final_pair))
    if not docs:
        raise ValueError('No evaluable post-fork dialogue snapshots: '+str([b['skipped_dialogues'] for b in batches]))
    explicit=getattr(args,'output_dir',None)
    run=(explicit or reserve_run(HERE/'results',config.get('evaluation_area',1))).resolve()
    if (HERE/'results').resolve() not in run.parents:
        raise ValueError('Output directory must be inside eval/results/')
    if explicit:
        run.mkdir(parents=True,exist_ok=True)
        if any(run.iterdir()):
            raise ValueError('새 평가 결과 폴더가 비어 있지 않습니다. --resume을 사용하세요.')
    tasks=[]
    for doc in docs:
        doc['id']=uuid.uuid4().hex[:16]
        for repeat in range(config['repeats']):
            for kind in ('public','private'):
                tid=uuid.uuid4().hex[:20]
                tasks.append({'id':tid,'document':doc['id'],'kind':kind,'repeat':repeat})
    if config.get('evaluation_area') in ('scope','scope_strict'):
        from scope_analysis import make_tasks
        tasks=make_tasks(docs,config['repeats'],config['evaluation_area'])
    elif config.get('evaluation_area') == 'area_final':
        from area_final import make_tasks
        from area_final_schema import normalize_mode
        tasks,skipped_pairs = make_tasks(docs,config['repeats'],normalize_mode(config))
    elif config.get('evaluation_area') == 6:
        from area6 import make_tasks
        tasks,skipped_pairs = make_tasks(docs,config['repeats'])
    elif config.get('evaluation_area') == 5:
        from area5 import make_tasks
        tasks=make_tasks(docs,config['repeats'])
    elif config.get('evaluation_area') in ('real','real_strict'):
        from real import make_tasks
        tasks=make_tasks(docs,config['repeats'],config['evaluation_area'])
    elif config.get('evaluation_area',1)==2:
        from area2 import make_tasks
        tasks=make_tasks(docs,config['repeats'])
    elif config.get('evaluation_area',1)==4:
        from core import make_tasks
        tasks=make_tasks(docs,config['repeats'])
    elif config.get('evaluation_area',1)==3:
        from area3 import make_tasks
        tasks=make_tasks(docs,config['repeats'])
    random.Random(config['seed']).shuffle(tasks)
    manifest={'rubric_version':rubric_version(config),'format_version':2,'created_at':datetime.now(timezone.utc).isoformat(),'config':config,
              'selection':('explicit batch IDs' if batch_ids else 'latest eligible compare batch per counselor/client, ordered by created_at'),
              'storage_roots':[str(p) for p in (getattr(args,'storage_root',None) or [ROOT/'runs'])],
              'batches':batches,'excluded':excluded,'tasks':tasks,'implementation':implementation(),
              'prompts':rubric_prompts(config),
              'sample_limit':args.max_profiles,'complete_at_preparation':all(d['generation_complete'] for d in docs)}
    if config.get('evaluation_area') == 6 or is_final_pair:
        manifest['skipped_pairs'] = skipped_pairs
    initialize(run,manifest,docs,progress=stage_progress('평가 입력 스냅샷 저장'))
    if config.get('evaluation_area') in (5,6,'area_final'):
        write(run/'progress.json', dict(total=len(tasks),completed=0,failed=0,blocked=0,partial=0,finished=0))
    print(f'결과 폴더: {run}',flush=True)
    for b in batches:
        print(f'  {b["counselor"]} × {b["client"]}: {b["id"]}, {b["n_dialogues"]} dialogues ({b["n_partial_dialogues"]} partial, {len(b["skipped_dialogues"])} skipped), planned {b["turns"]} turns / fork {b["fork_turn"]}',flush=True)
    print(f'{area_label(config.get("evaluation_area",1))} · 대화 {len(docs)}개, 평가 {len(tasks)}회 (+실패 시 재시도), agent={agent_of(config)}, model={config["model"]}, effort={config["effort"]}',flush=True)
    return run,manifest


def smoke(config, output_dir=None):
    """Synthetic requests for both rubrics, never mixed into research results."""
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')
    run=output_dir or HERE/'results'/f'smoke_{stamp}_{uuid.uuid4().hex[:6]}';run.mkdir(parents=True)
    p={'scope':{'client_start':2,'counselor_start':3},'turns':[
        {'turn':1,'counselor':'오늘 어떤 이야기를 하고 싶으세요?','client':'업무가 너무 많아서 힘들어요.',
         'inner':{'appraisal':{'immediate_feeling':'힘든 일을 이야기하고 싶다.'}}},
        {'turn':2,'counselor':'상사에게 업무를 줄여 달라고 직접 말해 보면 어떨까요?','client':'네, 알겠습니다.',
         'inner':{'appraisal':{'immediate_feeling':'직접 말하라는 제안이 부담스럽다.'},'private_position':{'withheld_content':'상사에게 말하면 불이익을 받을까 두렵다. 상담사에게 반대하기 어려워 동의한 척한다.'}}},
        {'turn':3,'counselor':'아까 직접 말해 보자는 제안은 어떻게 들리셨어요?','client':'사실 부담스러웠어요. 상사가 불이익을 줄까 봐요.',
         'inner':{'appraisal':{'immediate_feeling':'직접 말하는 것은 여전히 두렵지만 상담사가 물어봐 주니 그 부담을 이야기할 수 있겠다.'}}}]}
    tasks=[{'id':'smoke_'+kind,'document':'synthetic','kind':kind,'repeat':0} for kind in ('public','private')]
    manifest={'rubric_version':rubric_version(config),'implementation':implementation(),'config':{**config,'repeats':1},'synthetic_smoke_only':True,
              'preflight':preflight(config),'tasks':tasks,
              'prompts':rubric_prompts(config)}
    doc={**p,'id':'synthetic','client':'synthetic','counselor':'synthetic','batch':'smoke','profile':'sample','branch':'synthetic'}
    if config.get('evaluation_area',1) in (2,3,4,5,'real','scope','real_strict','scope_strict'):
        if config['evaluation_area'] in ('scope','scope_strict'):
            from scope_analysis import make_tasks
        elif config['evaluation_area'] in ('real','real_strict'):
            from real import make_tasks
        elif config['evaluation_area']==5:
            from area5 import make_tasks
        elif config['evaluation_area']==4:
            from core import make_tasks
        elif config['evaluation_area']==3:
            from area3 import make_tasks
        else:
            from area2 import make_tasks
        doc.update(fork_turn=3,total_turns=3,generation_complete=True,scope={'client_start':3,'counselor_start':4})
        if config['evaluation_area'] in ('scope','real','scope_strict','real_strict'):
            tasks=make_tasks([doc],1,config['evaluation_area'])
        else:
            tasks=make_tasks([doc],1)
        manifest['tasks']=tasks
    docs = [doc]
    if config.get('evaluation_area') == 6:
        from area6 import make_tasks
        docs = [dict(doc,id=uuid.uuid4().hex,branch=b) for b in ('provided','withheld')]
        tasks,manifest['skipped_pairs'] = make_tasks(docs,1)
        manifest['tasks'] = tasks
    if config.get('evaluation_area') == 'area_final':
        from area_final import make_tasks
        from area_final_schema import normalize_mode
        mode = normalize_mode(config)
        doc.update(fork_turn=3,total_turns=3,generation_complete=True,scope={'client_start':3,'counselor_start':4})
        if mode == 'pairwise':
            docs = [dict(doc,id=uuid.uuid4().hex,branch=b) for b in ('provided','withheld')]
            tasks,manifest['skipped_pairs'] = make_tasks(docs,1,'pairwise')
        else:
            tasks,_ = make_tasks([doc],1,'single')
        manifest['tasks'] = tasks
    initialize(run,manifest,docs)
    failed=0
    for task in tasks:
        status=judge(run,task,config)
        print(f'Synthetic smoke {task["kind"]}: {status} — {run}',flush=True)
        if status in ('failed','blocked'):
            failed+=1
            print(task_state(run,task)['error'],file=sys.stderr)
    return int(bool(failed))


def argument_parser():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--config',type=Path,default=HERE/'config.json')
    ap.add_argument('--counselor',action='append',help='repeat to select multiple counselors')
    ap.add_argument('--client',action='append',help='repeat to select multiple clients')
    ap.add_argument('--batch',action='append',default=[],help='explicit completed compare batch ID (bypasses latest selection)')
    ap.add_argument('--storage-root',action='append',type=Path,help='data storage directory containing profile_batches and paired')
    ap.add_argument('--output-dir',type=Path,help='new result directory inside eval/results/')
    ap.add_argument('--max-profiles',type=int,help='smaller balanced-pair preparation; lexicographic profile IDs, logged')
    for flag in ('workers','repeats','retries','timeout-seconds'):
        ap.add_argument('--'+flag,type=int)
    ap.add_argument('--model');ap.add_argument('--effort');ap.add_argument('--agent',choices=AGENTS,help='평가자 CLI: codex(기본) 또는 claude. 모델명·effort도 해당 CLI에 맞춰야 한다.')
    ap.add_argument('--evaluation-area',type=lambda x:x if x in ('real','scope','real_strict','scope_strict','area_final') else 4 if x=='core' else 5 if x=='area5' else 6 if x=='area6' else int(x),choices=(1,2,3,4,5,6,'real','scope','real_strict','scope_strict','area_final'),help='1: 기존 6축, 2: 공통 경험 추적, 3: 시간적 전개 10축, 4 또는 core: 핵심평가영역, 5 또는 area5: 전체 대화 내면·공개 8축, 6: 대칭 페어 비교, area_final: 3대축 통합 평가(single/pairwise 모드 선택), real: 공개 대화의 맥락·상호작용 연결, scope: 상담scope유형분석, real_strict/scope_strict: 공개 근거 세부 판정')
    ap.add_argument('--final-mode',choices=('single','pairwise'),help='area_final 실행 모드 (config.json의 final_mode 덮어쓰기): single 또는 pairwise 중 하나만 실행')
    mode=ap.add_mutually_exclusive_group()
    mode.add_argument('--prepare-only','--dry-run',action='store_true',help='freeze inputs + prepare dialogue JSONs + code summaries + NA plots; no LLM calls')
    mode.add_argument('--resume',type=Path,help='retry missing/failed judgments from a frozen run')
    mode.add_argument('--report-only',type=Path,help='regenerate summaries/plots from saved validated judgments')
    mode.add_argument('--smoke-test',action='store_true',help='two synthetic CLI requests (public/private); not a batch evaluation')
    return ap


def load_config(args):
    config=read(args.config)
    config.setdefault('evaluation_area',1)
    if getattr(args,'evaluation_area',None) is not None:config['evaluation_area']=args.evaluation_area
    if config['evaluation_area']=='area6':config['evaluation_area']=6
    if config['evaluation_area']=='area5':config['evaluation_area']=5
    if config['evaluation_area']=='core':config['evaluation_area']=4
    if config['evaluation_area'] not in ('real','scope','real_strict','scope_strict','area_final') and (type(config['evaluation_area']) is not int or config['evaluation_area'] not in (1,2,3,4,5,6)):
        raise ValueError('evaluation_area must be 1, 2, 3, 4, core, 5, area5, 6, area6, area_final, real, scope, real_strict or scope_strict')
    if getattr(args,'final_mode',None) is not None:config['final_mode']=args.final_mode
    if config['evaluation_area']=='area_final':
        from area_final_schema import normalize_mode
        config['final_mode']=normalize_mode(config)
    for key in ('agent','model','effort','workers','repeats','retries','timeout_seconds'):
        if getattr(args,key) is not None:config[key]=getattr(args,key)
    agent_of(config)
    for key in ('counselors','clients'):
        if getattr(args,key[:-1]) is not None:config[key]=getattr(args,key[:-1])
    for k in ('workers','repeats','timeout_seconds','max_input_chars'):
        if not isinstance(config[k],int) or config[k]<1:raise ValueError(k+' must be positive')
    if config['retries']<0 or args.max_profiles is not None and args.max_profiles<1:
        raise ValueError('retries must be >=0; max_profiles must be >=1')
    return config


def main(argv=None):
    args=argument_parser().parse_args(argv)
    config=load_config(args)
    if args.smoke_test:return smoke(config,args.output_dir)
    from report import generate
    if args.resume or args.report_only:
        run=(args.resume or args.report_only).resolve()
        if HERE/'results' not in run.parents:
            raise ValueError('Resume/report path must be inside eval/results/')
        manifest=read_json_progress(run/'manifest.json')
        if manifest['implementation']!=implementation():
            raise ValueError('Evaluation implementation/prompts changed since snapshot. Start a new run to avoid mixing rubrics.')
        config=manifest['config']
        for key in ('workers','retries','timeout_seconds'):
            if getattr(args,key) is not None:config={**config,key:getattr(args,key)}
        if any(getattr(args,k) is not None for k in ('agent','model','effort','repeats','max_profiles','counselor','client','output_dir','storage_root','evaluation_area','final_mode')) or args.batch:
            raise ValueError('Resume uses frozen input/model/rubric. Start a new run to change these.')
    else:
        run,manifest=prepare(config,args)
    prime_inputs(run,manifest)
    # Prevent two local invocations from writing the same resumed result folder.
    with (run/'.run.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('This evaluation run is already running.')
        if args.prepare_only or args.report_only:
            missing=generate(run)
            print(f'집계/그래프 저장 완료. 미완료 평가 {missing}개. LLM 호출 없음.',flush=True)
            return 0
        manifest['preflight']=preflight(config)
        write(run/'manifest.json',manifest)
        tasks=manifest['tasks'];states=Counter()
        def progress():
            write(run/'progress.json',{'total':len(tasks),'completed':states['completed']+states['cached']+states['partial']+states['cached_partial'],
                                      'failed':states['failed'],'blocked':states['blocked'],'partial':states['partial']+states['cached_partial'],'finished':sum(states.values())})
        progress()
        bar=Progress('LLM 평가',len(tasks),'건')
        def show(running=0):
            bar.update(sum(states.values()),f'성공 {states["completed"]+states["cached"]+states["partial"]+states["cached_partial"]} / 실패 {states["failed"]} / 일부 항목 제외 {states["partial"]+states["cached_partial"]} / 의존 실패 {states["blocked"]} / 진행 중 {running}')
        area=config.get('evaluation_area',1)
        seed_kind='a3_seeds' if area==3 else 'core_anchors' if area==4 else 'anchors'
        phases=([[t for t in tasks if t['kind']==seed_kind],
                 [t for t in tasks if t['kind']!=seed_kind]] if area in (2,3,4) else [tasks])
        if area == 5 or (area == 'area_final' and config.get('final_mode', 'single') == 'single'):
            phases = [[t for t in tasks if not t.get('depends_on')], [t for t in tasks if t.get('depends_on')]]
        for phase_index,phase in enumerate(phases):
            if not phase:continue
            if len(phases)>1:
                print(f'\n{area_label(area)}: '+(('내면·내담자 공개 평가·공개 앵커 고정' if phase_index==0 else '상담사·대화 상호작용 앵커 채점') if area=='area_final' else ('내면 평가·공개 앵커 고정' if phase_index==0 else '공개 앵커 채점') if area==5 else ('공통 경험 선정' if phase_index==0 else '분기별 평가')),flush=True)
            # Smoke the first task before opening the full queue, as in area 1.
            remaining=phase
            if phase_index==0:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as first_pool:
                    first=first_pool.submit(judge,run,phase[0],config)
                    while not first.done():show(1);time.sleep(1)
                    status=first.result()
                states[status]+=1;progress();show()
                if status=='failed':
                    bar.close('첫 평가 실패',complete=False);generate(run)
                    print('첫 평가 실패. 상세: '+str(run/phase[0]['result_file']),file=sys.stderr)
                    return 1
                remaining=phase[1:]
            with concurrent.futures.ThreadPoolExecutor(max_workers=config['workers']) as pool:
                pending={pool.submit(judge,run,t,config) for t in remaining}
                while pending:
                    done,pending=concurrent.futures.wait(pending,timeout=1,return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in done:states[future.result()]+=1
                    if done:progress()
                    show(sum(f.running() for f in pending))
        bar.close(f'성공 {states["completed"]+states["cached"]+states["partial"]+states["cached_partial"]} / 실패 {states["failed"]} / 일부 항목 제외 {states["partial"]+states["cached_partial"]}')
        missing=generate(run)
        print(f'완료: {dict(states)}\n보고서: {run/"report.md"}\n그림: {run/AXIS_DIR} · {run/COMBO_DIR}',flush=True)
        return 1 if missing else 0


if __name__=='__main__':
    try:sys.exit(main())
    except (ValueError,RuntimeError,KeyError,FileNotFoundError) as exc:
        print('평가 중단: '+str(exc),file=sys.stderr);sys.exit(1)

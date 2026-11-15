"""Compact batch documents: atomic public/private commits, no durable stream chunks.

Only batch sessions use this layout. Runtime scratch files live on node-local /tmp.
A branch references immutable common-prefix lists; readers reconstruct normal sessions.
"""
import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = 'counsel_batch_dialogue_v1'
PREFIXES = ('session.public_dialogue', 'session.steps', 'session.counselor_checkpoint.records',
            'client_state.records', 'client_state.public_dialogue')


def atomic(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name('.'+path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('w', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, separators=(',', ':'))
            f.flush(); os.fsync(f.fileno())
        os.replace(temp, path)
        fd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:temp.unlink(missing_ok=True)


def job_paths(roots):
    for root in roots:
        root=Path(root)
        yield from (root/'batches').glob('*/*/job.json')
        yield from (root/'profile_batches').glob('*/job.json')


def group_paths(roots):
    for root in roots:
        root=Path(root)
        yield from (root/'batches').glob('*/batch.json')
        yield from (root/'batch_groups').glob('*/job.json')


def at(value, dotted):
    for key in dotted.split('.'):
        if not isinstance(value,dict):return None
        value=value.get(key)
    return value


def put(value,dotted,data):
    keys=dotted.split('.')
    for key in keys[:-1]:value=value.setdefault(key,{})
    value[keys[-1]]=data


def read_document(path):
    path=Path(path);doc=json.loads(path.read_text(encoding='utf-8'))
    if doc.get('schema')!=SCHEMA:raise ValueError('지원하지 않는 대화 저장 형식')
    texts=doc.pop('text_catalog',{})
    def restore_text(value):
        if isinstance(value,dict):
            if set(value)=={'$text'}:return texts[value['$text']]
            return {k:restore_text(v) for k,v in value.items()}
        if isinstance(value,list):return [restore_text(v) for v in value]
        return value
    doc=restore_text(doc)
    catalog=doc.pop('request_catalog',{})
    def restore(value):
        if isinstance(value,dict):
            if set(value)=={'$request'}:return copy.deepcopy(catalog[value['$request']])
            return {k:restore(v) for k,v in value.items()}
        if isinstance(value,list):return [restore(v) for v in value]
        return value
    doc=restore(doc)
    shared=doc.get('common_prefix')
    if shared:
        name=shared['file']
        if Path(name).name!=name or name==path.name:raise ValueError('공통 대화 참조 경로 오류')
        parent=path.parent/name
        raw=json.loads(parent.read_text(encoding='utf-8'))
        if raw.get('common_prefix'):raise ValueError('공통 대화에 재귀 참조가 있습니다.')
        base=read_document(parent)
        for key,n in shared['lengths'].items():
            prior=at(base,key);tail=at(doc,key)
            if key not in PREFIXES or not isinstance(n,int) or n<0 or not isinstance(prior,list) or len(prior)<n or not isinstance(tail,list):
                raise ValueError('공통 구간 복원 오류')
            put(doc,key,copy.deepcopy(prior[:n])+tail)
    return doc


def write_document(path,doc,parent=None):
    doc=copy.deepcopy(doc);doc.pop('common_prefix',None)
    if parent:
        base=read_document(parent);lengths={}
        for key in PREFIXES:
            prior=at(base,key);value=at(doc,key)
            if isinstance(prior,list) and prior and isinstance(value,list) and value[:len(prior)]==prior:
                lengths[key]=len(prior);put(doc,key,value[len(prior):])
        if lengths:doc['common_prefix']={'file':Path(parent).name,'lengths':lengths}
    catalog={}
    def intern(value):
        if isinstance(value,dict):
            out={}
            for key,item in value.items():
                if key in ('request','payload') and isinstance(item,dict) and isinstance(item.get('messages'),list):
                    identity=hashlib.sha256(json.dumps(item,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:24]
                    catalog[identity]=item;out[key]={'$request':identity}
                else:out[key]=intern(item)
            return out
        if isinstance(value,list):return [intern(v) for v in value]
        return value
    doc=intern(doc);doc['request_catalog']=catalog
    texts={}
    def intern_text(value):
        if isinstance(value,str) and len(value)>=512:
            key=hashlib.sha256(value.encode()).hexdigest()[:24]
            texts[key]=value;return {'$text':key}
        if isinstance(value,dict):return {k:intern_text(v) for k,v in value.items()}
        if isinstance(value,list):return [intern_text(v) for v in value]
        return value
    doc=intern_text(doc);doc['text_catalog']=texts
    atomic(path,doc)


def init(server):
    if hasattr(server,'compact_sessions'):return
    server.compact_sessions={};server.compact_mutex=threading.RLock();server.compact_locks={}
    server.compact_temp=tempfile.TemporaryDirectory(prefix='counsel-batches-')
    server.compact_scratch=Path(server.compact_temp.name)
    server.compact_active={}
    # Register only IDs/paths; dialogue payloads are loaded lazily.
    for job_path in job_paths(server.storage_roots):
        try:job=json.loads(job_path.read_text(encoding='utf-8'))
        except (OSError,ValueError):continue
        if job.get('storage_format')!=SCHEMA:continue
        for row in job['rows']:
            if row.get('session_id') and row.get('dialogue_file'):
                server.compact_sessions[row['session_id']]=job_path.parent/row['dialogue_file']


def locate(server,sid):
    init(server)
    return server.compact_sessions.get(sid)


def mutex(server,sid):
    init(server)
    with server.compact_mutex:return server.compact_locks.setdefault(sid,threading.RLock())


def workspace(server,sid):
    init(server);path=server.compact_scratch/sid;path.mkdir(parents=True,exist_ok=True);return path


def register(server,sid,path):
    init(server)
    with server.compact_mutex:server.compact_sessions[sid]=Path(path)


def private_path(server,session):
    return workspace(server,session['session_id'])/'client_state'/session['client_version']/session['session_id']/'memory_state.json'


def load_session(server,sid):
    with mutex(server,sid):
        doc=read_document(locate(server,sid));session=doc['session']
        target=private_path(server,session)
        if doc.get('client_state') is not None:
            cached=json.loads(target.read_text()) if target.exists() else None
            if cached!=doc['client_state']:atomic(target,doc['client_state'])
        session['client_storage_dir']=str(target.parents[2]) if doc.get('client_state') is not None else None
        atomic(workspace(server,sid)/'session.json',session)
        return session


def save_session(server,session):
    sid=session['session_id'];path=locate(server,sid)
    with mutex(server,sid):
        old=read_document(path) if path.exists() else {'schema':SCHEMA,'model_attempts':[]}
        state=old.get('client_state');source=session.get('client_storage_dir')
        if source:
            p=Path(source)/session['client_version']/sid/'memory_state.json'
            if p.exists():state=json.loads(p.read_text(encoding='utf-8'))
        stored=copy.deepcopy(session);stored['client_storage_dir']=None
        stored['storage_format']=SCHEMA
        # Paths are transient; stable attempt IDs point into model_attempts.
        for entry in stored.get('attempts',[])+stored.get('steps',[]):entry.pop('saved_path',None)
        stored.pop('retry_manual',None)
        old.update(session=stored,client_state=state)
        active=server.compact_active.get(sid)
        if active:
            rows=old.setdefault('model_attempts',[])
            rows[:]=[r for r in rows if r['turn_id']!=active['turn_id']]
            rows.append(copy.deepcopy(active))
        parent=locate(server,session.get('compare',{}).get('parent_session'))
        write_document(path,old,parent)
        if state is not None:
            target=private_path(server,session);atomic(target,state)
            session['client_storage_dir']=str(target.parents[2])
            if source and Path(source).parent==workspace(server,sid)/'.client_pending':shutil.rmtree(source,ignore_errors=True)
        atomic(workspace(server,sid)/'session.json',session)


def prepare(server,session,attempt):
    work=workspace(server,session['session_id'])/'.client_pending'/attempt
    if work.parent.exists():shutil.rmtree(work.parent)
    if session.get('client_storage_dir'):shutil.copytree(session['client_storage_dir'],work)
    else:work.mkdir(parents=True)
    return work


def append_attempt(server,sid,attempt):
    path=locate(server,sid)
    with mutex(server,sid):
        doc=read_document(path)
        rows=doc.setdefault('model_attempts',[])
        rows[:]=[r for r in rows if r['turn_id']!=attempt['turn_id']]
        rows.append(copy.deepcopy(attempt))
        parent=locate(server,doc['session'].get('compare',{}).get('parent_session'))
        write_document(path,doc,parent)


class CompactTurnLog:
    """Accumulate deltas in memory and save complete calls once per turn boundary."""
    def __init__(self,server,body):
        self.server=server;self.sid=body['session_id'];self.path=locate(server,self.sid)
        self.state={'turn_id':uuid.uuid4().hex,'actor':body['actor'],'step':body['step'],
                    'status':'running','model_calls':[],'tool_events':[]}
        self.active={};self.terminal=False;self.closed=False
        server.compact_active[self.sid]=self.state

    def append(self,event):
        item=event.get('event',{}) if event['type']=='agent_event' else event
        agent=event.get('agent_id','main') if event['type']=='agent_event' else 'main'
        kind=item.get('type')
        if kind=='request':
            call={'agent':agent,'request':copy.deepcopy(item['payload']),'response':'','reasoning':'','tool_calls':[]}
            self.state['model_calls'].append(call);self.active[agent]=call
        elif kind=='chunk' and agent in self.active:
            call=self.active[agent];chunk=item.get('data',{})
            for choice in chunk.get('choices',[]):
                if choice.get('index',0)!=0:continue
                delta=choice.get('delta',{});call['response']+=delta.get('content') or ''
                call['reasoning']+=delta.get('reasoning_content') or delta.get('reasoning') or ''
                for part in delta.get('tool_calls',[]):
                    i=part.get('index',0)
                    while len(call['tool_calls'])<=i:call['tool_calls'].append({'function':{'name':'','arguments':''}})
                    target=call['tool_calls'][i]
                    for key in ('id','type'):
                        if key in part:target[key]=part[key]
                    for key in ('name','arguments'):target['function'][key]+=part.get('function',{}).get(key) or ''
                if choice.get('finish_reason'):call['finish_reason']=choice['finish_reason']
            if chunk.get('usage'):call['usage']=chunk['usage']
        elif kind in ('tool_start','tool_result'):
            self.state['tool_events'].append({'agent':agent,**copy.deepcopy(item)})
        elif kind=='done' and agent in self.active:
            call=self.active[agent]
            for key in ('response','reasoning','usage','finish_reason'):
                if key in item:call[key]=copy.deepcopy(item[key])
        if event['type'] in ('retry_feedback_added','retry_feedback_applied'):
            self.state.setdefault('retry_feedback',[]).append(copy.deepcopy(event))
        if event['type'] in ('model_server_request','model_server_retry','model_server_success'):
            self.state.setdefault('transport',[]).append(copy.deepcopy(event))
        if event['type'] in ('done','error','cancelled','disconnected'):
            self.state['status']={'done':'completed','error':'failed','cancelled':'cancelled','disconnected':'interrupted'}[event['type']]
            if event.get('error'):self.state['error']=event['error']
            self.terminal=True;self.close()
        return event

    def close(self):
        if not self.closed:
            self.state['finished_at']=datetime.now(timezone.utc).isoformat()
            append_attempt(self.server,self.sid,self.state);self.closed=True
            self.server.compact_active.pop(self.sid,None)


def events(server,sid,attempt):
    doc=read_document(locate(server,sid))
    row=next((r for r in doc.get('model_attempts',[]) if r['turn_id']==attempt),None)
    if row is None:return []
    output=[]
    for call in row['model_calls']:
        agent=call['agent']
        items=[{'type':'request','payload':call['request']},
               {'type':'done',**{k:call[k] for k in ('response','reasoning','usage','finish_reason','tool_calls') if k in call}}]
        for item in items:
            output.append({'type':'agent_event','agent_id':agent,'agent_name':agent,'event':item} if agent!='main' else item)
    output.extend(row.get('tool_events',[]))
    return output

"""One-second bounded resource trial; local sampling files, shared control only."""
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import psutil

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
ROLE=sys.argv[1]
LOCAL=Path('/tmp')/('counsel-load30-20261112-'+ROLE)
LOCAL.mkdir(exist_ok=True)

def save(name,data):
    tmp=HERE/(name+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2))
    tmp.replace(HERE/name)

def read(path,default=None):
    try: return json.loads(path.read_text())
    except (OSError,ValueError): return default

def rpc():
    out={}
    for kind in ('nfs','nfsd'):
        try:
            lines=Path('/proc/net/rpc/'+kind).read_text().splitlines()
            out[kind]={s[0]:[int(v) for v in s[1:]] for l in lines if (s:=l.split()) and s[0] in ('rpc','io','net','proc3','proc4','proc4ops')}
        except (OSError,ValueError): pass
    return out

def cgroup_path():
    try:
        v=next(x.split(':',2)[2] for x in Path('/proc/self/cgroup').read_text().splitlines() if x.startswith('0::'))
        return Path('/sys/fs/cgroup')/v.lstrip('/')
    except (OSError,StopIteration): return None

def cgstats(path):
    out={}
    if not path:return out
    for name in ('cpu.stat','memory.current','memory.events','io.stat'):
        try: out[name]=(path/name).read_text().strip()
        except OSError:pass
    return out

def stop_owned(owned,child):
    def send(sig):
        for pid,born in list(owned.items()):
            try:
                p=psutil.Process(pid)
                if p.create_time()==born and p.status()!=psutil.STATUS_ZOMBIE:p.send_signal(sig)
            except psutil.Error:pass
    send(signal.SIGSTOP)
    try:os.killpg(child.pid,signal.SIGTERM)
    except ProcessLookupError:pass
    send(signal.SIGTERM);send(signal.SIGCONT)
    return send

def main():
    host=socket.gethostname()
    if ROLE=='node' and (host.split('.')[0]!='n30' or os.environ.get('SLURM_JOB_ID')!='1395227'):
        raise RuntimeError('Wrong node/allocation: refusing evaluation')
    if ROLE=='login' and not host.startswith('gsai-login-1'):
        raise RuntimeError('Wrong login host')
    cg=cgroup_path()
    meta={'host':host,'role':ROLE,'started':time.time(),'cpu_count':psutil.cpu_count(),
          'affinity':psutil.Process().cpu_affinity(),'job':os.environ.get('SLURM_JOB_ID'),
          'cuda_visible_devices':os.environ.get('CUDA_VISIBLE_DEVICES'),'cgroup':str(cg),
          'local_output':str(LOCAL),'memory_total':psutil.virtual_memory().total,'limits':{}}
    if cg:
        for parent in [cg,*list(cg.parents)]:
            if str(parent).startswith('/sys/fs/cgroup'):
                limits={}
                for f in ('memory.max','memory.high','cpu.max','cpuset.cpus.effective','pids.max'):
                    try:limits[f]=(parent/f).read_text().strip()
                    except OSError:pass
                meta['limits'][str(parent)]=limits
    save(ROLE+'_meta.json',meta)
    child=None;child_log=None;gpu_proc=None;latest_gpu={};owned={};known={};plan=None
    began=time.monotonic();deadline=began+1200;last_refresh=0;last_sample=None;steady=None;stop=None;reason=None;sender=None
    login_iowait_baseline=[];high_io=0;high_sys=0;high_eval=0
    try:
        if ROLE=='node':
            gpu_proc=subprocess.Popen(['nvidia-smi','--query-gpu=index,uuid,utilization.gpu,memory.used,memory.total','--format=csv,noheader,nounits','-l','1'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            def gpu_reader():
                for line in gpu_proc.stdout:
                    fields=[x.strip() for x in line.split(',')]
                    if len(fields)==5:latest_gpu[fields[0]]={'time':time.time(),'fields':fields}
            threading.Thread(target=gpu_reader,daemon=True).start()
        psutil.cpu_times_percent(percpu=True)
        next_tick=time.monotonic()
        with (LOCAL/'samples.jsonl').open('w',buffering=1) as out:
            while time.monotonic()<deadline:
                now=time.monotonic();stamp=time.time()
                if plan is None:
                    if ROLE=='node' and (HERE/'login_meta.json').exists() and not (HERE/'plan.json').exists():
                        save('plan.json',{'start_at':stamp+60,'workers':30,'baseline_seconds':60,'parallel_seconds':180,'post_seconds':60,'runtime_limit_seconds':900})
                    plan=read(HERE/'plan.json')
                if ROLE=='login' and stop is None:
                    stopped=read(HERE/'stopped.json')
                    if stopped:stop=stopped['time'];reason=stopped['reason']
                phase='waiting' if plan is None else ('after_stop' if stop else ('baseline' if stamp<plan['start_at'] else 'evaluation'))
                if now-last_refresh>=2:
                    allprocs=[]
                    for p in psutil.process_iter(['pid','ppid','name','username','create_time','status']):
                        try:allprocs.append(p.info)
                        except psutil.Error:pass
                    mine={p['pid']:p for p in allprocs if p['username']=='sjyang114'}
                    if ROLE=='node' and child:
                        ids={child.pid}|{pid for pid,born in owned.items() if pid in mine and mine[pid]['create_time']==born}
                        for _ in range(8):
                            new=ids|{p['pid'] for p in mine.values() if p['ppid'] in ids}
                            if new==ids:break
                            ids=new
                        for pid in ids:
                            if pid in mine:owned[pid]=mine[pid]['create_time']
                        known=owned.copy()
                    elif ROLE=='login':known={p['pid']:p['create_time'] for p in mine.values() if 'codex' in p['name'].lower()}
                    blocked={}
                    for p in allprocs:
                        if p['status']==psutil.STATUS_DISK_SLEEP:blocked[p['name']]=blocked.get(p['name'],0)+1
                    last_refresh=now
                rows=[]
                for pid,born in list(known.items()):
                    try:
                        p=psutil.Process(pid)
                        if p.create_time()!=born:continue
                        with p.oneshot():
                            c=p.cpu_times();m=p.memory_info()
                            row={'pid':pid,'ppid':p.ppid(),'start':born,'name':p.name(),'status':p.status(),
                                 'cpu':c.user+c.system,'rss':m.rss,'threads':p.num_threads()}
                            try:row['io']=p.io_counters()._asdict()
                            except psutil.Error:pass
                            rows.append(row)
                    except psutil.Error:pass
                cpus=psutil.cpu_times_percent(percpu=True)
                cpu={k:sum(getattr(c,k) for c in cpus)/len(cpus) for k in cpus[0]._fields}
                mem=psutil.virtual_memory()
                sample={'time':stamp,'phase':phase,'cpu':cpu,'cpu_percore':[c._asdict() for c in cpus],
                        'memory':mem._asdict(),'swap':psutil.swap_memory()._asdict(), 'load':os.getloadavg(),
                        'disks':{k:v._asdict() for k,v in psutil.disk_io_counters(perdisk=True).items()},
                        'network':psutil.net_io_counters()._asdict(),'rpc':rpc(),'cgroup':cgstats(cg),
                        'processes':rows,'blocked':blocked,'gpu':dict(latest_gpu)}
                cpu_cores=0
                if last_sample:
                    before={(p['pid'],p['start']):p['cpu'] for p in last_sample['processes']}
                    cpu_cores=sum(max(0,p['cpu']-before.get((p['pid'],p['start']),0 if p['start']>=last_sample['time']-2 else p['cpu'])) for p in rows)/max(stamp-last_sample['time'],0.01)
                sample['tracked_cpu_cores']=cpu_cores
                out.write(json.dumps(sample)+'\n');last_sample=sample
                count=sum('codex' in p['name'].lower() and p['status']!='zombie' for p in rows)
                if int(stamp)%5==0:
                    save(ROLE+'_live.json',{'time':stamp,'phase':phase,'cpu':cpu,'available_gib':mem.available/1024**3,
                         'tracked_cpu_cores':cpu_cores,'rss_gib':sum(p['rss'] for p in rows)/1024**3,'codex':count,'blocked':blocked,'gpu':dict(latest_gpu)})
                if phase=='baseline' and ROLE=='login':login_iowait_baseline.append(cpu.get('iowait',0))
                if ROLE=='login' and phase=='evaluation':
                    high_sys=high_sys+1 if cpu['system']>60 else 0
                    baseline=sum(login_iowait_baseline)/max(1,len(login_iowait_baseline))
                    high_io=high_io+1 if cpu.get('iowait',0)>max(50,baseline+25) else 0
                    if high_sys>=10 or high_io>=15:save('stop_requested.json',{'reason':'login_guard','cpu':cpu,'baseline_iowait':baseline})
                if ROLE=='node' and plan and stamp>=plan['start_at'] and child is None:
                    child_log=(HERE/'evaluation.log').open('w')
                    child=subprocess.Popen(['bash','eval/run.sh','--workers','30'],cwd=ROOT,stdout=child_log,stderr=subprocess.STDOUT,start_new_session=True)
                    owned[child.pid]=psutil.Process(child.pid).create_time()
                    save('launch.json',{'time':time.time(),'pid':child.pid,'host':host,'job':os.environ.get('SLURM_JOB_ID')})
                if ROLE=='node' and child and stop is None:
                    if count>=30 and steady is None:steady=stamp;save('parallel_started.json',{'time':stamp,'count':count})
                    high_eval=high_eval+1 if cpu_cores>7.6 else 0
                    request=read(HERE/'stop_requested.json')
                    if request:reason=request.get('reason','requested_stop')
                    elif child.poll() is not None:reason='evaluation_exited'
                    elif steady and stamp-steady>=180:reason='observed_180s_with_30_workers'
                    elif stamp-plan['start_at']>=900:reason='runtime_limit'
                    elif mem.available<8*1024**3 or sum(p['rss'] for p in rows)>12*1024**3 or high_eval>=15:reason='node_resource_guard'
                    if reason:
                        sender=stop_owned(owned,child);stop=stamp
                        save('stopped.json',{'time':stamp,'reason':reason})
                if ROLE=='node' and stop and stamp-stop>=10 and sender:sender(signal.SIGKILL)
                if stop and stamp-stop>=60:break
                next_tick+=1
                time.sleep(max(0,next_tick-time.monotonic()))
                if time.monotonic()-next_tick>1:next_tick=time.monotonic()
    finally:
        if child:
            if sender is None:sender=stop_owned(owned,child)
            sender(signal.SIGKILL)
            try:os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            child.wait(timeout=10);child_log.close()
        if gpu_proc:
            gpu_proc.terminate()
            try:gpu_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:gpu_proc.kill();gpu_proc.wait()
        survivors=[]
        for pid,born in owned.items():
            try:
                p=psutil.Process(pid)
                if p.create_time()==born and p.status()!=psutil.STATUS_ZOMBIE:survivors.append(pid)
            except psutil.Error:pass
        shutil.copyfile(LOCAL/'samples.jsonl',HERE/(ROLE+'.jsonl'))
        save(ROLE+'_done.json',{'time':time.time(),'reason':reason,'survivors':survivors,'owned_pids':list(owned)})

if __name__=='__main__':main()

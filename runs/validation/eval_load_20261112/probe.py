"""Bounded, read-only resource sampling around an authorized evaluation trial."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import psutil

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ROLE = sys.argv[1]
HOST = socket.gethostname()
HZ = os.sysconf('SC_CLK_TCK')

def write(name, obj):
    (HERE / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2))

def gpu():
    try:
        r = subprocess.run(['nvidia-smi', '--query-gpu=index,uuid,utilization.gpu,memory.used,memory.total', '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=5)
        return r.stdout.strip().splitlines()
    except Exception as e:
        return [type(e).__name__]

def proc_rows():
    rows = []
    for p in psutil.process_iter(['pid','ppid','name','username','create_time','cpu_times','memory_info','num_threads','status']):
        try:
            d=p.info
            if d['username'] != 'sjyang114':
                continue
            rows.append({'pid':d['pid'],'ppid':d['ppid'],'name':d['name'], 'start':d['create_time'],
                         'cpu':d['cpu_times'].user+d['cpu_times'].system,
                         'rss':d['memory_info'].rss,'threads':d['num_threads'],'status':d['status']})
        except (psutil.Error, AttributeError):
            pass
    return rows

def signal_owned(owned, sig):
    for pid, born in list(owned.items()):
        try:
            p=psutil.Process(pid)
            if p.create_time()==born and p.status()!=psutil.STATUS_ZOMBIE:
                p.send_signal(sig)
        except psutil.Error:
            pass

def main():
    if ROLE=='node' and HOST.split('.')[0]!='n30':
        raise RuntimeError('Refusing to run evaluation outside n30')
    meta={'host':HOST,'role':ROLE,'start':time.time(),'affinity':psutil.Process().cpu_affinity(),
          'slurm_job_id':os.environ.get('SLURM_JOB_ID'),'cuda_visible_devices':os.environ.get('CUDA_VISIBLE_DEVICES'),
          'cgroup':Path('/proc/self/cgroup').read_text(),'workers':10}
    write(ROLE+'_meta.json',meta)
    psutil.cpu_times_percent()
    owned={}; previous={}; child=None; child_log=None; active_since=None
    began=time.monotonic(); last=began; stopped=None; reason=None; phase='baseline'
    try:
        with (HERE/(ROLE+'.jsonl')).open('w',buffering=1) as out:
            while True:
                now=time.monotonic(); elapsed=now-began
                rows=proc_rows(); bypid={r['pid']:r for r in rows}
                if child:
                    ids={child.pid}|{pid for pid,b in owned.items() if pid in bypid and bypid[pid]['start']==b}
                    for _ in range(8):
                        new=ids|{r['pid'] for r in rows if r['ppid'] in ids}
                        if new==ids: break
                        ids=new
                    for pid in ids:
                        if pid in bypid: owned[pid]=bypid[pid]['start']
                selected=[r for r in rows if owned.get(r['pid'])==r['start']] if ROLE=='node' else [r for r in rows if 'codex' in r['name'].lower()]
                cores=sum(max(0,r['cpu']-previous.get((r['pid'],r['start']),r['cpu'])) for r in selected)/max(now-last,0.001)
                previous={(r['pid'],r['start']):r['cpu'] for r in selected};last=now
                mem=psutil.virtual_memory();cpu=psutil.cpu_times_percent()
                record={'time':time.time(),'elapsed':round(elapsed,1),'phase':phase,'host':HOST,
                        'cpu':cpu._asdict(),'load':os.getloadavg(),'ram_available':mem.available,'ram_used':mem.used,
                        'owned_cores':cores,'owned_rss':sum(r['rss'] for r in selected),'processes':selected,
                        'codex_count':sum('codex' in r['name'].lower() and r['status']!='zombie' for r in selected)}
                if ROLE=='node': record['gpu']=gpu()
                out.write(json.dumps(record)+'\n')
                if ROLE=='node' and child is None and elapsed>=30:
                    child_log=(HERE/'evaluation.log').open('w')
                    child=subprocess.Popen(['bash','eval/run.sh','--workers','10'],cwd=ROOT,stdout=child_log,stderr=subprocess.STDOUT,start_new_session=True)
                    owned[child.pid]=psutil.Process(child.pid).create_time()
                    write('launch.json',{'pid':child.pid,'host':HOST,'time':time.time(),'command':['bash','eval/run.sh','--workers','10']})
                    phase='evaluation'
                if child and stopped is None:
                    if record['codex_count']>=10 and active_since is None: active_since=now
                    if child.poll() is not None: reason='evaluation_exited'
                    elif active_since and now-active_since>=120: reason='observed_120s_with_ten_workers'
                    elif elapsed>=900: reason='time_limit_900s'
                    elif mem.available<4*1024**3 or record['owned_rss']>16*1024**3: reason='memory_guard'
                    elif (HERE/'stop_requested').exists(): reason='requested_stop'
                    if reason:
                        signal_owned(owned,signal.SIGSTOP)
                        # The evaluation's own session only; never the tmux/Slurm shell.
                        try: os.killpg(child.pid,signal.SIGTERM)
                        except ProcessLookupError: pass
                        signal_owned(owned,signal.SIGTERM);signal_owned(owned,signal.SIGCONT)
                        stopped=now;phase='after_stop'
                if stopped and now-stopped>=10: signal_owned(owned,signal.SIGKILL)
                if stopped and now-stopped>=35: break
                if ROLE=='login' and ((HERE/'node_done.json').exists() or elapsed>=1020): break
                time.sleep(5)
    finally:
        if child:
            signal_owned(owned,signal.SIGKILL)
            try: os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            child.wait(timeout=10)
            child_log.close()
        survivors=[]
        for pid,born in owned.items():
            try:
                p=psutil.Process(pid)
                if p.create_time()==born and p.status()!=psutil.STATUS_ZOMBIE: survivors.append(pid)
            except psutil.Error: pass
        write(ROLE+'_done.json',{'reason':reason,'time':time.time(),'survivors':survivors,'owned_pids':list(owned)})

if __name__=='__main__': main()

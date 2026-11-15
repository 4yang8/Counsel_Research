import csv
import json
from pathlib import Path
import statistics
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

P=Path(__file__).resolve().parent
plan=json.loads((P/'plan.json').read_text())
launch=json.loads((P/'launch.json').read_text())['time']
parallel=json.loads((P/'parallel_started.json').read_text())['time'] if (P/'parallel_started.json').exists() else float('inf')
stop=json.loads((P/'stopped.json').read_text())['time']

def counter(raw,key):
    try:return int(dict(line.split() for line in raw.splitlines())[key])
    except (ValueError,KeyError):return None

def diff(a,b,key,dt):
    return max(0,b.get(key,0)-a.get(key,0))/dt

def stage(t):
    if t<launch:return 'baseline'
    if t<parallel:return 'startup_and_first_judge'
    if t<stop:return 'parallel30'
    if t<stop+10:return 'stopping'
    return 'after_stop'

result={}; series={}
for role in ('node','login'):
    rows=[json.loads(x) for x in (P/(role+'.jsonl')).read_text().splitlines()]
    data=[]
    for i,(prev,r) in enumerate(zip(rows,rows[1:]),start=1):
        if r['phase']=='waiting':continue
        dt=r['time']-prev['time']
        d={'time':r['time'],'seconds':r['time']-launch,'stage':stage(r['time']), 'interval':dt,
           'cpu_user':r['cpu']['user'],'cpu_system':r['cpu']['system'],'cpu_idle':r['cpu']['idle'],
           'iowait':r['cpu'].get('iowait',0),'available_gib':r['memory']['available']/1024**3,
           'tracked_cpu_cores':r['tracked_cpu_cores'],'rss_gib':sum(q['rss'] for q in r['processes'])/1024**3,
           'threads':sum(q['threads'] for q in r['processes']),
           'codex':sum('codex' in q['name'].lower() and q['status']!='zombie' for q in r['processes']),
           'blocked_nfsd':r['blocked'].get('nfsd',0)}
        for key in ('read_bytes','write_bytes','read_count','write_count','read_time','write_time','busy_time'):
            a=prev['disks'].get('sdb',{});b=r['disks'].get('sdb',{})
            d['sdb_'+key+'_per_s']=diff(a,b,key,dt)
        n=d['sdb_read_count_per_s']+d['sdb_write_count_per_s']
        d['sdb_await_ms']=(d['sdb_read_time_per_s']+d['sdb_write_time_per_s'])/n if n else 0
        kind='nfsd' if role=='login' else 'nfs'
        a=prev['rpc'].get(kind,{});b=r['rpc'].get(kind,{})
        d['nfs_calls_per_s']=max(0,b.get('rpc',[0])[0]-a.get('rpc',[0])[0])/dt
        for rpc_index,name in enumerate(('read','write')):
            d['nfs_'+name+'_mib_s']=max(0,b.get('io',[0,0])[rpc_index]-a.get('io',[0,0])[rpc_index])/dt/1024**2
        for name in ('bytes_sent','bytes_recv'):d['net_'+name+'_mib_s']=diff(prev['network'],r['network'],name,dt)/1024**2
        ca=counter(prev['cgroup'].get('cpu.stat',''),'usage_usec');cb=counter(r['cgroup'].get('cpu.stat',''),'usage_usec')
        d['cgroup_cores']=(cb-ca)/1e6/dt if ca is not None and cb is not None else 0
        earlier=rows[max(0,i-5)]
        old=counter(earlier['cgroup'].get('cpu.stat',''),'usage_usec')
        d['cgroup_cores_5s']=(cb-old)/1e6/(r['time']-earlier['time']) if cb is not None and old is not None else 0
        d['cgroup_memory_gib']=int(r['cgroup'].get('memory.current','0'))/1024**3
        if r['gpu']:
            g=next(iter(r['gpu'].values()))['fields']
            d['gpu_util']=float(g[2]);d['gpu_memory_mib']=float(g[3])
        data.append(d)
    series[role]=data; result[role]={}
    for phase in ['baseline','startup_and_first_judge','parallel30','after_stop']:
        selected=[x for x in data if x['stage']==phase]
        if not selected:continue
        result[role][phase]={'samples':len(selected)}
        for k in selected[0]:
            if k in ('time','seconds','stage'):continue
            v=[x[k] for x in selected]
            result[role][phase][k]={'mean':statistics.mean(v),'max':max(v),'p95':float(np.percentile(v,95)),'min':min(v)}
        result[role][phase]['cgroup_cores_weighted_mean']=sum(x['cgroup_cores']*x['interval'] for x in selected)/sum(x['interval'] for x in selected)
    with (P/(role+'_metrics.csv')).open('w') as f:
        w=csv.DictWriter(f,fieldnames=data[0].keys());w.writeheader();w.writerows(data)
(P/'summary.json').write_text(json.dumps(result,indent=2))

fig,axes=plt.subplots(3,2,figsize=(14,11),sharex=True)
def draw(ax,role,key,label,scale=1):
    a=series[role];ax.plot([x['seconds'] for x in a],[x[key]*scale for x in a],label=label,linewidth=1)
draw(axes[0,0],'node','cgroup_cores_5s','Slurm task incl. monitor (5s CPU window)')
axes[0,0].axhline(8,color='red',linestyle=':',label='8 allocated CPUs');axes[0,0].set_title('n30: CPU cores used')
draw(axes[0,1],'node','rss_gib','Evaluation RSS sum')
draw(axes[0,1],'node','cgroup_memory_gib','Slurm task cgroup memory')
axes[0,1].set_title('n30: memory (GiB)')
for role in ('login','node'):
    draw(axes[1,0],role,'cpu_system',role)
    draw(axes[1,1],role,'iowait',role)
axes[1,0].set_title('Host-wide kernel CPU (%)');axes[1,1].set_title('Host-wide I/O wait (%)')
draw(axes[2,0],'login','sdb_read_bytes_per_s','Read',1/1024**2)
draw(axes[2,0],'login','sdb_write_bytes_per_s','Write',1/1024**2)
axes[2,0].set_title('Login /home2 disk throughput (MiB/s)')
for role in ('login','node'):draw(axes[2,1],role,'nfs_calls_per_s',role)
axes[2,1].set_title('NFS RPC calls/s (all workloads, not just evaluation)')
for ax in axes.flat:
    ax.axvline(0,color='black',linestyle='--',alpha=.5)
    if parallel!=float('inf'):ax.axvline(parallel-launch,color='green',linestyle='--',alpha=.5)
    ax.axvline(stop-launch,color='red',linestyle='--',alpha=.5)
    ax.grid(alpha=.2);ax.legend(fontsize=8);ax.set_xlabel('Seconds since evaluation launch')
fig.suptitle('30-worker evaluation on n30: 1-second samples\nBlack: launch | Green: 30 judges observed | Red: stop',fontsize=14)
fig.tight_layout(rect=(0,0,1,.95));fig.savefig(P/'resource_timeline.png',dpi=150);plt.close(fig)
for role,phases in result.items():
    for phase,d in phases.items():
        keys=['tracked_cpu_cores','rss_gib','cpu_system','iowait','nfs_calls_per_s','nfs_read_mib_s','nfs_write_mib_s','sdb_await_ms','sdb_busy_time_per_s','cgroup_cores']
        print(role,phase,d['samples'],{k:tuple(round(d[k][s],3) for s in ('mean','max')) for k in keys})

# workers=10 evaluation resource trial — 2026-11-12

## Purpose and execution

Run the configured evaluation on allocated compute node n30, compare its resource use with the login host, then stop only this trial. No generation jobs or existing Codex sessions were stopped.

- Slurm job: 1395227; GPU: RTX3090 x1; allocated CPU: 8.
- Verified affinity: 20,21,22,23,24,25,27,28. Shell belongs to the job's Slurm cgroup.
- Changed eval/config.json workers from 250 to 10. Other settings/25 selected batches unchanged.
- Invoked bash eval/run.sh --workers 10 in the user's allocated tmux codex shell.
- Node baseline: 30 seconds; evaluation: about 237 seconds; ten-process phase: about two minutes; post-stop sampling: about 35 seconds.
- Samples approximately every 5 seconds. The initial judge runs alone before the ten-worker pool starts.
- Result directory: eval/results/20261112_103528_0bcb0a. Five judgments completed, zero recorded failures, remaining evaluation intentionally interrupted. This is not a completed research evaluation.

## Observations

Ten-Codex-process samples (24 samples):

| Metric | Mean | Maximum observed |
|---|---:|---:|
| Evaluation process-tree CPU, including observed startup CPU | 0.158 cores | 0.996 cores |
| Fraction of eight allocated CPUs | 1.98% | 12.45% |
| Sum of evaluation process-tree RSS | 1.919 GiB | 2.487 GiB |
| Process-tree threads | — | 582 |

Assigned GPU utilization stayed at 0%, with 1 MiB reported allocated throughout baseline, evaluation, and after stopping. The node's overall CPU user utilization was about 15% both before and during the trial, largely outside this evaluation. Its system CPU averaged 0.50% before, 0.98% during the ten-worker samples, and 0.84% after. Available node RAM stayed around 395–396 GiB.

The login-host Codex processes were existing interactive/app-server processes; a new interactive Codex also appeared during observation. Inspection found no trial judge command/schema path there. These processes were left intact. Login system CPU averaged 3.28% during evaluation and 2.99% after, unlike the prior screenshot's 96.8% system CPU saturation.

However, login I/O wait increased: during-evaluation average 14.02%, post-stop average 32.20%. A one-time disk-sleep inspection included 24 nfsd workers, three claude processes, one find and one python. These observations establish storage waiting, not its cause. They do not exclude an indirect effect from evaluation's shared-home reads/writes. The independent login sampler started around evaluation launch; it does not provide a clean 30-second pre-evaluation baseline. Other jobs and users remained active.

## Interpretation and limits

At ten workers this short test did not saturate the allocated CPU, memory or GPU, and did not reproduce the earlier login CPU failure. It does not establish zero impact on shared infrastructure, long-run safety, or safety at 250 workers. Large thread counts remain possible even when average CPU use is low.

CPU figures use per-process cumulative user+system time deltas divided by sample elapsed time. cpu_corrected.json additionally counts startup CPU for newly observed processes born in the preceding sample interval. This corrects the initial live monitor's omission of first-observation CPU. Very short-lived processes between samples and sub-five-second peaks may be missed. RSS sums can double-count shared pages and are not cgroup physical-memory totals. Node-wide CPU/iowait includes other workloads.

## Shutdown and evidence

The wrapper stopped the evaluation's process group and tracked descendants, preserving other sessions and the Slurm allocation. node_done.json reports no surviving tracked processes. tmux returned to the n30 shell and Slurm job 1395227 remained RUNNING.

- probe.py: monitoring/launch/termination procedure.
- node.jsonl, login.jsonl: raw CPU, memory and process samples.
- node_meta.json, login_meta.json, launch.json: host/affinity/cgroup and launch identity.
- cpu_corrected.json, summary.json: resource aggregates.
- evaluation.log: execution and completed-judgment progress.
- login_iowait.json, login_codex_identity.json: limited diagnostic snapshots.
- node_done.json, login_done.json: monitor completion and cleanup records.

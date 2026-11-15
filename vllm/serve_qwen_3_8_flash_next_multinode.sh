#!/usr/bin/env bash
# Reuse the single-node Qwen recipe inside an existing uniform Slurm allocation.
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
script_path="$script_dir/$(basename -- "${BASH_SOURCE[0]}")"
base_script="$script_dir/serve_qwen_3_8_flash_next_singlenode.sh"

die() { printf 'Error: %s\n' "$*" >&2; exit 1; }
usage() {
  cat <<'EOF'
Usage: bash vllm/serve_qwen_3_8_flash_next_multinode.sh [additional vLLM options]

First allocate equal GPU counts on every node, for example: dpro 1 8 2
Run this script from either the login host or the first allocated GPU node.
It uses every allocated GPU with TP = GPUs per node * node count, PP = 1,
and the existing Qwen FP8 script's expert parallelism and CPU embedding offload.
Model-specific TP constraints still apply to the total GPU count.

Defaults: PORT=8002, MAX_MODEL_LEN=32768, MAX_NUM_SEQS=64,
MAX_NUM_BATCHED_TOKENS=8192, GPU_MEMORY_UTILIZATION=0.95, MOE_BACKEND=marlin.
OMP_NUM_THREADS=1 and OPENBLAS_NUM_THREADS=1 for serving CPU work.
Set these environment variables before launching to change the defaults.
Normal execution with CUDA Graphs is enabled by default (VLLM_ENFORCE_EAGER=0).
Set VLLM_ENFORCE_EAGER=1 to disable them for debugging.
VLLM_HF_HOME defaults to ~/.cache/huggingface; HF_HUB_OFFLINE defaults to 1.
VLLM_MASTER_PORT overrides the job-derived rendezvous port.
VLLM_NETWORK_PREFIX defaults to 192.168.10. (the cluster 100 GbE network).
Each node must have exactly one matching IPv4 address. NCCL/Gloo interfaces
are selected from that address on each node, even when interface names differ.
VLLM_NODE_CACHE_DIR overrides the node-local cache root (default: /tmp/.../job-ID).
VLLM_MULTINODE_LOG_DIR overrides the run's shared log directory.

Next experiment: allocate with dpro 1 8 2, then set VLLM_NUMA_BIND=1.
GPU-local CPU and memory bindings are derived within the Slurm CPU allocation.
VLLM_MIN_LOCAL_CPUS=4 is the minimum allocated local CPU count per GPU.
VLLM_USE_RDMA=1 explicitly requests NCCL_NET=IB (no TCP data fallback).
VLLM_RDMA_DEVICE=mlx5_0 and VLLM_RDMA_PORT=1 select the active HCA/port.
NUMA binding and explicit RDMA are opt-in; defaults remain 0.
Check NCCL startup logs for NET/IB; RDMA functionality is not yet benchmarked.

Ctrl-C stops the server. Exit the allocation shell to return the GPUs.
EOF
}

discover_network() {
  local node entry address interface
  local -a candidates=()
  node="$(hostname -s)"
  mapfile -t candidates < <(ip -o -4 addr show | awk -v prefix="$VLLM_NETWORK_PREFIX"     '{split($4, addr, "/"); if (index(addr[1], prefix) == 1) print addr[1], $2}')
  (( ${#candidates[@]} == 1 )) || die "Expected one IPv4 address with prefix $VLLM_NETWORK_PREFIX on $node; found ${#candidates[@]}"
  read -r address interface <<< "${candidates[0]}"
  printf '%s %s %s\n' "$node" "$address" "$interface"
}

run_worker() {
  local rank="${SLURM_PROCID:?Missing Slurm worker rank}"
  local node node_ip interface cache_root
  [[ "$rank" =~ ^[0-9]+$ && "$rank" -lt "$VLLM_SLURM_NNODES" ]] || die "Invalid worker rank: $rank"
  node="$(hostname -s)"
  read -r node_ip interface < <(awk -v node="$node" '$1 == node {print $2, $3}' <<< "$VLLM_SLURM_NETWORK_MAP")
  [[ -n "$node_ip" && -n "$interface" ]] || die "No selected network address for $node"
  export VLLM_HOST_IP="$node_ip"
  # Use the same selected transport address for both NCCL and Gloo.
  # Do not retain a stale interface inherited from an earlier allocation.
  export NCCL_SOCKET_IFNAME="=$interface"
  export GLOO_SOCKET_IFNAME="$interface"
  export NCCL_IB_DISABLE="${NCCL_IB_DISABLE:-1}"
  if [[ ${VLLM_USE_RDMA:-0} == 1 ]]; then
    # An explicit IB transport prevents a failed RDMA setup silently using TCP.
    export NCCL_IB_DISABLE=0
    export NCCL_NET=IB
    export NCCL_IB_HCA="=${VLLM_RDMA_DEVICE}:${VLLM_RDMA_PORT}"
    export NCCL_DEBUG="${NCCL_DEBUG:-INFO}"
    export NCCL_DEBUG_SUBSYS="${NCCL_DEBUG_SUBSYS:-INIT,NET,GRAPH}"
    printf 'RDMA requested: NCCL_NET=%s NCCL_IB_HCA=%s (initialization must succeed)\n' \
      "$NCCL_NET" "$NCCL_IB_HCA"
  fi
  printf 'Network: node=%s address=%s interface=%s NCCL_IB_DISABLE=%s\n' \
    "$node" "$node_ip" "$interface" "$NCCL_IB_DISABLE"
  export VLLM_WORKER_MULTIPROC_METHOD=spawn
  export VLLM_USE_RUST_FRONTEND=0
  # CPU embedding work and TCP progress share the allocated CPUs. Extra Torch
  # intra-op threads can spin-wait on the same core and delay GPU dispatch.
  export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
  export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
  printf 'Serving config: OMP_NUM_THREADS=%s OPENBLAS_NUM_THREADS=%s MOE_BACKEND=%s\n' \
    "$OMP_NUM_THREADS" "$OPENBLAS_NUM_THREADS" "${MOE_BACKEND:-marlin}"

  # Keep JIT products off NFS; both nodes compiling the same shared cache failed.
  cache_root="${VLLM_NODE_CACHE_DIR:-/tmp/vllm-$(id -un)/next-job-$SLURM_JOB_ID}"
  [[ "$cache_root" == /* ]] || die 'VLLM_NODE_CACHE_DIR must be an absolute node-local path'
  export TRITON_CACHE_DIR="$cache_root/triton"
  export VLLM_CACHE_ROOT="$cache_root/vllm"
  export DG_JIT_CACHE_DIR="$cache_root/deep_gemm"
  export TORCH_EXTENSIONS_DIR="$cache_root/torch_extensions"
  export FLASHINFER_WORKSPACE_BASE="$cache_root/flashinfer"
  mkdir -p -- "$TRITON_CACHE_DIR" "$VLLM_CACHE_ROOT" "$DG_JIT_CACHE_DIR" \
    "$TORCH_EXTENSIONS_DIR" "$FLASHINFER_WORKSPACE_BASE"
  export LOG_DIR="$VLLM_SLURM_LOG_DIR/node-$rank"

  local -a visible_devices=() extra_args=()
  [[ -n "${CUDA_VISIBLE_DEVICES:-}" && "$CUDA_VISIBLE_DEVICES" != -1 ]] || die "No assigned GPUs on $node"
  IFS=',' read -r -a visible_devices <<< "$CUDA_VISIBLE_DEVICES"
  [[ ${#visible_devices[@]} -eq "$VLLM_SLURM_GPUS_PER_NODE" ]] || die "Unexpected GPU count on $node: $CUDA_VISIBLE_DEVICES"
  if [[ ${VLLM_NUMA_BIND:-0} == 1 ]]; then
    local binding_output
    local -a binding_lines=()
    command -v numactl >/dev/null || die 'VLLM_NUMA_BIND=1 requires numactl'
    binding_output="$(python3 "$script_dir/_gpu_numa_binding.py" \
      --min-local-cpus "$VLLM_MIN_LOCAL_CPUS")" || die "Cannot construct GPU-local CPU bindings on $node"
    mapfile -t binding_lines <<< "$binding_output"
    [[ ${#binding_lines[@]} == 3 ]] || die 'Invalid NUMA binding plan'
    printf 'NUMA plan: node=%s %s\n' "$node" "${binding_lines[2]}"
    extra_args+=(--numa-bind --numa-bind-nodes "${binding_lines[0]}"
      --numa-bind-cpus "${binding_lines[1]}")
  fi
  if (( rank != 0 )); then extra_args+=(--headless); fi
  if [[ ${VLLM_ENFORCE_EAGER:-0} == 1 ]]; then extra_args+=(--enforce-eager); fi
  printf 'Job=%s node=%s rank=%s/%s GPUs=%s TP=%s cache=%s\n' \
    "$SLURM_JOB_ID" "$node" "$rank" "$VLLM_SLURM_NNODES" \
    "$CUDA_VISIBLE_DEVICES" "$TENSOR_PARALLEL_SIZE" "$cache_root"
  exec bash "$base_script" \
    --distributed-executor-backend mp --nnodes "$VLLM_SLURM_NNODES" \
    --node-rank "$rank" --master-addr "$VLLM_SLURM_MASTER_ADDR" \
    --master-port "$VLLM_SLURM_MASTER_PORT" --pipeline-parallel-size 1 \
    --max-num-batched-tokens "$MAX_NUM_BATCHED_TOKENS" "${extra_args[@]}" "$@"
}

if [[ ${1:-} == --slurm-network ]]; then
  discover_network
  exit 0
fi
if [[ ${1:-} == --slurm-worker ]]; then
  shift
  run_worker "$@"
fi
if [[ ${1:-} == --help || ${1:-} == -h ]]; then usage; exit 0; fi
[[ -n ${SLURM_JOB_ID:-} ]] || die 'First allocate GPU nodes with a d command, for example: dpro 1 8 2'
[[ "$SLURM_JOB_ID" =~ ^[1-9][0-9]*$ ]] || die 'Invalid SLURM_JOB_ID'
[[ -r "$base_script" ]] || die "Base Qwen script not found: $base_script"

# Topology belongs to this launcher, rather than user-supplied vLLM arguments.
for argument in "$@"; do
  case "$argument" in
    --tensor-parallel-size|--tensor-parallel-size=*|-tp|--pipeline-parallel-size|--pipeline-parallel-size=*|-pp|\
    --nnodes|--nnodes=*|-n|--node-rank|--node-rank=*|-r|--headless|\
    --master-addr|--master-addr=*|--master-port|--master-port=*|\
    --distributed-executor-backend|--distributed-executor-backend=*|\
    --data-parallel-size|--data-parallel-size=*|-dp)
      die "Topology is derived from the Slurm allocation; do not pass $argument" ;;
  esac
done

job_info="$(scontrol show job -o "$SLURM_JOB_ID")" || die 'Cannot read the Slurm allocation'
[[ "$job_info" =~ (^|[[:space:]])JobState=RUNNING([[:space:]]|$) ]] || die 'The Slurm allocation must be RUNNING'
[[ "$job_info" =~ (^|[[:space:]])NodeList=([^[:space:]]+) ]] || die 'Missing allocation node list'
node_list="${BASH_REMATCH[2]}"
node_names="$(scontrol show hostnames "$node_list")" || die 'Cannot expand the allocation node list'
[[ -n "$node_names" ]] || die 'The allocation contains no nodes'
mapfile -t nodes <<< "$node_names"
[[ "$job_info" =~ (^|[[:space:]])CPUs/Task=([1-9][0-9]*) ]] || die 'Missing CPUs per task; allocate with a d command'
cpus_per_node="${BASH_REMATCH[2]}"
[[ "$job_info" =~ (^|[[:space:]])TresPerNode=([^[:space:]]+) ]] || die 'Uniform GPUs per node are required; allocate with a d command'
tres_per_node="${BASH_REMATCH[2]}"
gpus_per_node=0
IFS=',' read -r -a resources <<< "$tres_per_node"
for resource in "${resources[@]}"; do
  [[ "$resource" == gres/gpu:* ]] || continue
  count="${resource##*:}"
  [[ "$count" =~ ^[1-9][0-9]*$ ]] || die "Invalid GPU resource: $resource"
  gpus_per_node=$((gpus_per_node + count))
done
(( gpus_per_node > 0 )) || die 'Uniform GPUs per node are required; allocate with a d command'
total_gpus=$((gpus_per_node * ${#nodes[@]}))
[[ ${TENSOR_PARALLEL_SIZE:-$total_gpus} == "$total_gpus" ]] || die "TENSOR_PARALLEL_SIZE must equal the allocated GPU count ($total_gpus)"
export TENSOR_PARALLEL_SIZE="$total_gpus"
export VLLM_SLURM_NNODES="${#nodes[@]}"
export VLLM_SLURM_GPUS_PER_NODE="$gpus_per_node"
export VLLM_SLURM_CPUS="$cpus_per_node"
export VLLM_NUMA_BIND="${VLLM_NUMA_BIND:-0}"
export VLLM_USE_RDMA="${VLLM_USE_RDMA:-0}"
export VLLM_MIN_LOCAL_CPUS="${VLLM_MIN_LOCAL_CPUS:-4}"
export VLLM_RDMA_DEVICE="${VLLM_RDMA_DEVICE:-mlx5_0}"
export VLLM_RDMA_PORT="${VLLM_RDMA_PORT:-1}"
for flag in "$VLLM_NUMA_BIND" "$VLLM_USE_RDMA"; do
  [[ "$flag" == 0 || "$flag" == 1 ]] || die 'VLLM_NUMA_BIND and VLLM_USE_RDMA must be 0 or 1'
done
[[ "$VLLM_MIN_LOCAL_CPUS" =~ ^[1-9][0-9]*$ ]] || die 'VLLM_MIN_LOCAL_CPUS must be positive'
[[ "$VLLM_RDMA_DEVICE" =~ ^[a-zA-Z0-9_.-]+$ && "$VLLM_RDMA_PORT" =~ ^[1-9][0-9]*$ ]] || die 'Invalid RDMA device or port'

export VLLM_SLURM_MASTER_PORT="${VLLM_MASTER_PORT:-$((20000 + SLURM_JOB_ID % 20000))}"
export PORT="${PORT:-8002}"
for port in "$PORT" "$VLLM_SLURM_MASTER_PORT"; do
  [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] && (( port <= 65535 )) || die "Invalid port: $port"
done
[[ "$PORT" != "$VLLM_SLURM_MASTER_PORT" ]] || die 'API and rendezvous ports must be different'
# Discover transport addresses on the allocated nodes, rather than using the
# login-network addresses returned by DNS. This also handles different NIC names.
export VLLM_NETWORK_PREFIX="${VLLM_NETWORK_PREFIX:-192.168.10.}"
[[ "$VLLM_NETWORK_PREFIX" =~ ^([0-9]{1,3}\.){1,3}[0-9]{0,3}$ ]] || die 'VLLM_NETWORK_PREFIX must be an IPv4 address prefix'
slurm_args=(--jobid="$SLURM_JOB_ID" --nodes="${#nodes[@]}" --ntasks="${#nodes[@]}"
  --ntasks-per-node=1 --cpus-per-task="$cpus_per_node" --gres="gpu:$gpus_per_node"
  --exact --overlap --cpu-bind=none --kill-on-bad-exit=1 --export=ALL)
network_map="$(srun "${slurm_args[@]}" bash "$script_path" --slurm-network)" || die 'Network discovery failed on an allocated node'
for node in "${nodes[@]}"; do
  matches="$(awk -v node="$node" '$1 == node && NF == 3 {n++} END {print n+0}' <<< "$network_map")"
  [[ "$matches" == 1 ]] || die "Expected exactly one network mapping for $node"
done
export VLLM_SLURM_NETWORK_MAP="$network_map"
export VLLM_SLURM_MASTER_ADDR="$(awk -v node="${nodes[0]}" '$1 == node {print $2}' <<< "$network_map")"
export HF_HOME="${VLLM_HF_HOME:-$HOME/.cache/huggingface}"
export HF_TOKEN_PATH="${HF_TOKEN_PATH:-$HOME/.huggingface/token}"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
export MAX_MODEL_LEN="${MAX_MODEL_LEN:-32768}"
export MAX_NUM_SEQS="${MAX_NUM_SEQS:-64}"
export MAX_NUM_BATCHED_TOKENS="${MAX_NUM_BATCHED_TOKENS:-8192}"
export GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.95}"
export MOE_BACKEND="${MOE_BACKEND:-marlin}"
project_dir="$(cd -- "$script_dir/.." && pwd)"
export VLLM_SLURM_LOG_DIR="${VLLM_MULTINODE_LOG_DIR:-$project_dir/logs/qwen3_8_flash_next_multinode/$(date +%Y%m%d_%H%M%S)_job${SLURM_JOB_ID}_$$}"
mkdir -p -- "$VLLM_SLURM_LOG_DIR"
printf '%s\n' "$network_map" | tee "$VLLM_SLURM_LOG_DIR/network.txt"
printf 'Allocation: %s\nNodes: %s\nGPUs per node: %s\nTotal GPUs / TP: %s\nAPI: http://%s:%s/v1\nLogs: %s\n' \
  "$SLURM_JOB_ID" "$node_list" "$gpus_per_node" "$total_gpus" \
  "${nodes[0]}" "$PORT" "$VLLM_SLURM_LOG_DIR"

# --overlap also works when called from the first-node shell opened by DGPU.
srun "${slurm_args[@]}" --unbuffered --label \
  bash "$script_path" --slurm-worker "$@" 2>&1 | tee "$VLLM_SLURM_LOG_DIR/launcher.log"

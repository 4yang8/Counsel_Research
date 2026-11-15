#!/usr/bin/env python3
"""Plan vLLM NUMA bindings using NVML and only CPUs allowed by Slurm."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import sys


def expand_ids(text):
    result = set()
    for part in text.strip().split(','):
        if not part:
            continue
        if '-' in part:
            first, last = map(int, part.split('-', 1))
            result.update(range(first, last + 1))
        else:
            result.add(int(part))
    return result


def choose_binding(allowed, gpu_cpus, node_cpus, minimum):
    candidates = {node: sorted(set(cpus) & set(allowed) & set(gpu_cpus))
                  for node, cpus in node_cpus.items()}
    candidates = {node: cpus for node, cpus in candidates.items() if cpus}
    if not candidates:
        raise ValueError('No allocated CPUs are local to this GPU; request a new allocation with GPU-local CPUs')
    node = min(candidates, key=lambda value: (-len(candidates[value]), value))
    cpus = candidates[node]
    if len(cpus) < minimum:
        raise ValueError(
            f'Only {len(cpus)} allocated CPU(s) are local to this GPU on NUMA node {node}; '
            f'at least {minimum} required. Reallocate with more CPUs, for example dpro 1 8 2')
    return node, ','.join(map(str, cpus))


def nvml_affinities(devices, cpu_count):
    lib = ctypes.CDLL('libnvidia-ml.so.1')
    lib.nvmlInit_v2.restype = ctypes.c_int
    lib.nvmlShutdown.restype = ctypes.c_int
    lib.nvmlDeviceGetHandleByIndex_v2.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
    lib.nvmlDeviceGetHandleByIndex_v2.restype = ctypes.c_int
    lib.nvmlDeviceGetHandleByUUID.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.nvmlDeviceGetHandleByUUID.restype = ctypes.c_int
    lib.nvmlDeviceGetCpuAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_ulong)]
    lib.nvmlDeviceGetCpuAffinity.restype = ctypes.c_int
    def check(code, operation):
        if code:
            raise ValueError(f'NVML {operation} failed with status {code}')
    check(lib.nvmlInit_v2(), 'initialization')
    word_bits = ctypes.sizeof(ctypes.c_ulong) * 8
    words = (cpu_count + word_bits - 1) // word_bits
    try:
        result = []
        for device in devices:
            handle = ctypes.c_void_p()
            if device.isdecimal():
                code = lib.nvmlDeviceGetHandleByIndex_v2(int(device), ctypes.byref(handle))
            elif device.startswith('GPU-'):
                code = lib.nvmlDeviceGetHandleByUUID(device.encode(), ctypes.byref(handle))
            else:
                raise ValueError(f'Unsupported CUDA_VISIBLE_DEVICES entry for NUMA binding: {device}')
            check(code, f'device {device}')
            mask = (ctypes.c_ulong * words)()
            check(lib.nvmlDeviceGetCpuAffinity(handle, words, mask), f'CPU affinity for {device}')
            result.append({cpu for cpu in range(cpu_count)
                           if mask[cpu // word_bits] & (1 << (cpu % word_bits))})
        return result
    finally:
        lib.nvmlShutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--min-local-cpus', type=int, default=4)
    args = parser.parse_args()
    if args.min_local_cpus < 1:
        parser.error('--min-local-cpus must be positive')
    devices = [s.strip() for s in os.environ.get('CUDA_VISIBLE_DEVICES', '').split(',') if s.strip()]
    if not devices:
        raise ValueError('CUDA_VISIBLE_DEVICES must identify the allocated GPUs')
    allowed = set(os.sched_getaffinity(0))
    nodes = {}
    for path in Path('/sys/devices/system/node').glob('node[0-9]*'):
        cpus = expand_ids((path / 'cpulist').read_text())
        if cpus:
            nodes[int(path.name[4:])] = cpus
    present = expand_ids(Path('/sys/devices/system/cpu/present').read_text())
    affinity = nvml_affinities(devices, max(present) + 1)
    choices = [choose_binding(allowed, cpus, nodes, args.min_local_cpus) for cpus in affinity]
    # Compact JSON on separate lines can be forwarded as exact vLLM CLI arguments.
    print(json.dumps([node for node, _ in choices], separators=(',', ':')))
    print(json.dumps([cpus for _, cpus in choices], separators=(',', ':')))
    print(json.dumps({'allocated_cpus': sorted(allowed), 'gpu_bindings': [
        {'gpu': gpu, 'numa_node': node, 'cpus': cpus}
        for gpu, (node, cpus) in zip(devices, choices)]}, separators=(',', ':')))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f'NUMA binding error: {exc}', file=sys.stderr)
        raise SystemExit(1)

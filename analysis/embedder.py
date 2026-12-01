"""Embedding client with local SentenceTransformer / OpenAI-compatible server + SQLite cache."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any
from urllib.request import Request, urlopen

import numpy as np


def resolve_local_model_dir(path_str: str) -> Path:
    """Resolve a HuggingFace cache root (models--...) or direct model directory."""
    path = Path(path_str).expanduser()
    if (path / "config.json").is_file():
        return path
    ref = path / "refs" / "main"
    if ref.is_file():
        candidate = path / "snapshots" / ref.read_text(encoding="utf-8").strip()
        if (candidate / "config.json").is_file():
            return candidate
    snapshots = sorted((path / "snapshots").glob("*/config.json"))
    if len(snapshots) == 1:
        return snapshots[0].parent
    raise FileNotFoundError(
        f"Could not find config.json or a unique snapshot under: {path}"
    )


def _normalize_rows(arr: np.ndarray) -> np.ndarray:
    arr = np.asarray(arr, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    if np.any(norms == 0) or not np.all(np.isfinite(arr)):
        raise ValueError("Invalid embedding vector (zero norm or non-finite value).")
    return arr / norms


class EmbeddingCache:
    """Persistent SQLite cache keyed by (model_fingerprint, sha256(text))."""

    def __init__(self, cache_path: Path, model_fingerprint: str):
        self.cache_path = cache_path
        self.model_fingerprint = model_fingerprint
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(cache_path))
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS embeddings (
                model_fp TEXT NOT NULL,
                text_hash TEXT NOT NULL,
                dim INTEGER NOT NULL,
                vec BLOB NOT NULL,
                PRIMARY KEY (model_fp, text_hash)
            )
            """
        )
        self.conn.commit()

    @staticmethod
    def text_hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get_many(self, hashes: list[str]) -> dict[str, np.ndarray]:
        if not hashes:
            return {}
        found: dict[str, np.ndarray] = {}
        chunk_size = 500
        for i in range(0, len(hashes), chunk_size):
            chunk = hashes[i : i + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT text_hash, dim, vec FROM embeddings "
                f"WHERE model_fp = ? AND text_hash IN ({placeholders})",
                [self.model_fingerprint, *chunk],
            ).fetchall()
            for h, dim, blob in rows:
                found[h] = np.frombuffer(blob, dtype=np.float32).reshape(dim).copy()
        return found

    def put_many(self, items: list[tuple[str, np.ndarray]]) -> None:
        if not items:
            return
        rows = [
            (self.model_fingerprint, h, int(vec.shape[0]), vec.astype(np.float32).tobytes())
            for h, vec in items
        ]
        self.conn.executemany(
            "INSERT OR REPLACE INTO embeddings (model_fp, text_hash, dim, vec) VALUES (?, ?, ?, ?)",
            rows,
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


class TrajectoryEmbedder:
    """Embed texts using either local SentenceTransformer or an OpenAI-compatible endpoint."""

    def __init__(self, emb_config: dict[str, Any], cache_dir: Path):
        self.config = dict(emb_config)
        self.backend = self.config.get("backend", "local")
        self.model_name = self.config.get("model_name", "Qwen/Qwen3-Embedding-4B")
        self.batch_size = int(self.config.get("batch_size", 8))
        self.timeout = int(self.config.get("timeout", 120))
        self.device_pref = self.config.get("device", "auto")
        self.resolved_path: Path | None = None
        self._st_model = None
        self.resolved_device = "remote"

        identity: dict[str, Any] = {
            "backend": self.backend,
            "model_name": self.model_name,
        }
        if self.backend == "local":
            model_path = self.config.get("model_path", "")
            if not model_path:
                raise ValueError("embedding.model_path is required when backend='local'")
            self.resolved_path = resolve_local_model_dir(model_path)
            identity["resolved_path"] = str(self.resolved_path)
        elif self.backend in ("openai", "vllm"):
            raw_url = str(
                self.config.get("vllm_url") or self.config.get("openai_base_url") or ""
            ).strip().rstrip("/")
            if not raw_url:
                raise ValueError(
                    "embedding.vllm_url (또는 openai_base_url)을 analysis/config.json에 입력하세요. "
                    "예: http://192.168.0.79:18002/v1"
                )
            if raw_url.endswith("/embeddings"):
                self.base_url = raw_url
            elif raw_url.endswith("/v1"):
                self.base_url = raw_url + "/embeddings"
            else:
                self.base_url = raw_url + "/v1/embeddings"
            self.backend = "openai"
            identity["base_url"] = self.base_url
        else:
            raise ValueError(f"Unsupported embedding backend: {self.backend}")

        fp = hashlib.sha256(
            json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        self.model_fingerprint = fp
        self.cache = EmbeddingCache(cache_dir / "embeddings.sqlite", fp)
        self.stats = {"cache_hits": 0, "embedded_new": 0, "elapsed_sec": 0.0}

    def _load_local_model(self):
        if self._st_model is not None:
            return self._st_model
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
        import torch
        from sentence_transformers import SentenceTransformer

        device = self.device_pref
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.resolved_device = device

        if device.startswith("cuda"):
            dtype = torch.float16
        else:
            # bfloat16 is substantially faster and halves RAM on modern x86_64 CPUs
            dtype = torch.bfloat16 if hasattr(torch, "bfloat16") else torch.float32
            cpu_threads = int(self.config.get("cpu_threads", 0))
            if cpu_threads > 0:
                torch.set_num_threads(cpu_threads)

        print(f"[embedder] Loading local model on {device} ({dtype}): {self.resolved_path}", flush=True)
        self._st_model = SentenceTransformer(
            str(self.resolved_path),
            device=device,
            local_files_only=True,
            tokenizer_kwargs={"padding_side": "left"},
            model_kwargs={"torch_dtype": dtype},
        )
        return self._st_model

    def _embed_uncached_local(self, hashes: list[str], texts: list[str]) -> dict[str, np.ndarray]:
        import torch

        model = self._load_local_model()
        # Sort by character length so short utterances/indices aren't padded to long inner records
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        total = len(order)
        results: dict[str, np.ndarray] = {}
        t0 = time.monotonic()
        bs = max(1, self.batch_size)
        for start in range(0, total, bs):
            idxs = order[start : start + bs]
            sub_texts = [texts[i] for i in idxs]
            sub_hashes = [hashes[i] for i in idxs]
            with torch.no_grad():
                vecs = model.encode(
                    sub_texts,
                    prompt="",
                    batch_size=bs,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                )
            normed = _normalize_rows(np.asarray(vecs, dtype=np.float32))
            batch_pairs = list(zip(sub_hashes, normed))
            self.cache.put_many(batch_pairs)
            for h, v in batch_pairs:
                results[h] = v
            done = min(start + bs, total)
            if done == total or (start // bs) % 5 == 0:
                elapsed = time.monotonic() - t0
                rate = done / max(elapsed, 1e-6)
                eta = (total - done) / max(rate, 1e-6)
                print(
                    f"[embedder] local {done}/{total} ({rate:.2f} texts/s, ETA {eta:.0f}s)",
                    flush=True,
                )
        return results

    def _embed_uncached_openai(self, hashes: list[str], texts: list[str]) -> dict[str, np.ndarray]:
        endpoint = self.base_url
        if not endpoint.endswith("/embeddings"):
            endpoint = endpoint + "/embeddings"
        api_key_env = self.config.get("api_key_env", "")
        headers = {"Content-Type": "application/json"}
        if api_key_env:
            key = os.environ.get(api_key_env, "")
            if key:
                headers["Authorization"] = f"Bearer {key}"

        total = len(texts)
        results: dict[str, np.ndarray] = {}
        bs = max(1, self.batch_size)
        t0 = time.monotonic()
        for start in range(0, total, bs):
            sub_texts = texts[start : start + bs]
            sub_hashes = hashes[start : start + bs]
            payload = json.dumps(
                {
                    "model": self.model_name,
                    "input": sub_texts,
                    "encoding_format": "float",
                },
                ensure_ascii=False,
            ).encode("utf-8")
            req = Request(endpoint, data=payload, headers=headers, method="POST")
            with urlopen(req, timeout=self.timeout) as resp:
                body = json.load(resp)
            rows = sorted(body.get("data", []), key=lambda r: r["index"])
            if [r.get("index") for r in rows] != list(range(len(sub_texts))):
                raise ValueError("Embedding server returned mismatched count/index.")
            normed = _normalize_rows(np.asarray([r["embedding"] for r in rows], dtype=np.float32))
            batch_pairs = list(zip(sub_hashes, normed))
            self.cache.put_many(batch_pairs)
            for h, v in batch_pairs:
                results[h] = v
            done = min(start + bs, total)
            if done == total or (start // bs) % 5 == 0:
                elapsed = time.monotonic() - t0
                print(f"[embedder] openai {done}/{total} ({elapsed:.1f}s)", flush=True)
        return results

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        t0 = time.monotonic()
        hashes = [self.cache.text_hash(t) for t in texts]
        cached = self.cache.get_many(list(set(hashes)))

        missing_map: dict[str, str] = {}
        for h, t in zip(hashes, texts):
            if h not in cached and h not in missing_map:
                missing_map[h] = t

        self.stats["cache_hits"] += sum(1 for h in hashes if h in cached)
        if missing_map:
            missing_hashes = list(missing_map.keys())
            missing_texts = [missing_map[h] for h in missing_hashes]
            if self.backend == "local":
                new_map = self._embed_uncached_local(missing_hashes, missing_texts)
            else:
                new_map = self._embed_uncached_openai(missing_hashes, missing_texts)
            cached.update(new_map)
            self.stats["embedded_new"] += len(missing_hashes)

        self.stats["elapsed_sec"] += time.monotonic() - t0
        return np.vstack([cached[h] for h in hashes]).astype(np.float32)

    def close(self) -> None:
        self.cache.close()

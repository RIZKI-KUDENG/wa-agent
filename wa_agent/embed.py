"""Embedding statis (tanpa jaringan saraf): token -> baris tabel int8 -> rata-rata.

Model: hotchpotch/bekko-static-embedding-v1 (INT8, 256 dimensi). Tabelnya
diekspor sekali dari ONNX ke .npy (lihat README) dan dibuka dengan mmap,
jadi hanya baris token yang dipakai yang masuk RAM. Isi folder:
  tokenizer.json, emb_int8.npy [vocab, 256] int8, emb_scale.npy [vocab] float32

Butuh paket numpy dan tokenizers (opsional; tanpa folder model, pencarian
tetap memakai BM25 saja).
"""
from __future__ import annotations

import os
import threading

DIM = 256
_cache: dict[str, "StaticEmbedder"] = {}
_lock = threading.Lock()


class StaticEmbedder:
    def __init__(self, model_dir: str):
        import numpy as np
        from tokenizers import Tokenizer

        self.np = np
        self.tok = Tokenizer.from_file(os.path.join(model_dir, "tokenizer.json"))
        self.table = np.load(os.path.join(model_dir, "emb_int8.npy"), mmap_mode="r")
        self.scale = np.load(os.path.join(model_dir, "emb_scale.npy"), mmap_mode="r")

    def encode(self, texts: list[str]):
        """Vektor ternormalisasi, bentuk [n, 256] float32."""
        np = self.np
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, enc in enumerate(self.tok.encode_batch(list(texts))):
            ids = [j for j in enc.ids if j < len(self.table)]
            if not ids:
                continue
            v = (self.table[ids].astype(np.float32) * self.scale[ids, None]).sum(0)
            n = float(np.linalg.norm(v))
            if n > 0:
                out[i] = v / n
        return out


def get(model_dir: str | None) -> StaticEmbedder | None:
    """Embedder yang di-cache per proses; None kalau tidak dikonfigurasi."""
    if not model_dir:
        return None
    with _lock:
        if model_dir not in _cache:
            _cache[model_dir] = StaticEmbedder(model_dir)
        return _cache[model_dir]

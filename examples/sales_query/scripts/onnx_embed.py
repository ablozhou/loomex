"""Minimal ONNX embedding download and inference script (zero PyTorch required).

Usage:
  pip install onnxruntime tokenizers numpy
  python examples/sales_query/scripts/onnx_embed.py download
"""

import asyncio
import os
from pathlib import Path
import sys
from urllib.request import urlretrieve

DEFAULT_REPO = os.getenv("LOOMEX_ONNX_REPO", "Xenova/bge-small-zh-v1.5")
DEFAULT_DIR = Path(__file__).resolve().parent.parent / "models" / "bge-small-zh-v1.5"
HF_ENDPOINT = os.getenv("HF_ENDPOINT", "https://huggingface.co").rstrip("/")

_SESSION = None
_TOKENIZER = None


def download_model(repo_id=DEFAULT_REPO, target_dir=DEFAULT_DIR):
    """Download ONNX model and tokenizer.json directly via HTTPS."""
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    files = {
        "onnx/model_quantized.onnx": target / "model.onnx",
        "tokenizer.json": target / "tokenizer.json",
    }
    for remote, local in files.items():
        if not local.exists():
            url = f"{HF_ENDPOINT}/{repo_id}/resolve/main/{remote}"
            urlretrieve(url, local)
    return target


def _load(model_dir=DEFAULT_DIR):
    global _SESSION, _TOKENIZER
    if _SESSION is None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model_dir = Path(model_dir)
        if not (model_dir / "model.onnx").is_file():
            download_model(target_dir=model_dir)
        _TOKENIZER = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        _SESSION = ort.InferenceSession(str(model_dir / "model.onnx"), providers=["CPUExecutionProvider"])
    return _SESSION, _TOKENIZER


def embed(texts):
    """Encode texts into L2-normalized dense vectors for SQLiteRetrievalProvider."""
    import numpy as np

    sess, tok = _load()
    vectors = []
    input_names = {inp.name for inp in sess.get_inputs()}
    for text in texts:
        enc = tok.encode(text)
        feed = {
            "input_ids": np.array([enc.ids], dtype=np.int64),
            "attention_mask": np.array([enc.attention_mask], dtype=np.int64),
        }
        if "token_type_ids" in input_names:
            feed["token_type_ids"] = np.array([enc.type_ids], dtype=np.int64)
        cls_vec = sess.run(None, feed)[0][:, 0, :]
        norm = np.linalg.norm(cls_vec, axis=1, keepdims=True)
        vectors.append((cls_vec / np.maximum(norm, 1e-12))[0].tolist())
    return vectors


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "download":
        out = download_model()
        print(f"Downloaded ONNX model to {out}")
    else:
        print(asyncio.run(asyncio.to_thread(embed, ["October 2026 revenue"]))[0][:8])

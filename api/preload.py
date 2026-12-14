"""Fetch the public model and tokenizer before serving candidates."""
import base64
import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

import httpx
from huggingface_hub import hf_hub_download, snapshot_download
from huggingface_hub.errors import LocalEntryNotFoundError

from .intelligence import MODEL, tokenizer, tokenizer_directory
from .laya_worker import model_reference, REVISION


def preload_vocab():
    path = tokenizer_directory() / "o200k_base.tiktoken"
    checksum = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == checksum:
        return
    model, revision = "openai/gpt-oss-20b", "6cee5e81ee83917806bbde320786a8fb61efebee"
    try:
        source = hf_hub_download(model, "tokenizer.json", revision=revision, local_files_only=True)
    except LocalEntryNotFoundError:
        source = hf_hub_download(model, "tokenizer.json", revision=revision)
    vocab = json.loads(Path(source).read_text())["model"]["vocab"]
    # Hugging Face uses GPT-2's byte-to-Unicode mapping for the same merge table.
    direct = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
    extra = [value for value in range(256) if value not in direct]
    alphabet = {value: value for value in direct} | {index + 256: value for index, value in enumerate(extra)}
    content = b"".join(base64.b64encode(word.translate(alphabet).encode("latin-1")) + f" {rank}\n".encode()
                       for word, rank in sorted(vocab.items(), key=lambda pair: pair[1]))
    if hashlib.sha256(content).hexdigest() != checksum:
        raise ValueError("GPT-OSS vocabulary checksum mismatch")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary.write(content)
    Path(temporary.name).replace(path)


if os.getenv("PROOFLOOP_PRELOAD") != "model" and MODEL.startswith("openai/gpt-oss"):
    try:
        preload_vocab()
    except (httpx.HTTPError, OSError, ValueError, KeyError) as error:
        logging.getLogger(__name__).warning("GPT-OSS vocabulary could not be prepared (%s)", type(error).__name__)
    tokenizer()
if os.getenv("PROOFLOOP_PRELOAD") != "vocab" and not Path(model_reference()).exists():
    # Warming the disk cache should not allocate model tensors during API startup.
    snapshot = snapshot_download(model_reference(), revision=REVISION if model_reference() == "convaiinnovations/laya" else None, allow_patterns=[
        "rl_agent_config.json", "model.safetensors", "tokenizer/*", "encoder/*",
    ])
    # Offline snapshot lookup can succeed after only part of a download.
    if model_reference() == "convaiinnovations/laya":
        for name in ("rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json",
                     "tokenizer/tokenizer_config.json", "encoder/config.json"):
            path = Path(snapshot) / name
            if not path.is_file() or not path.stat().st_size:
                raise OSError(f"Incomplete Laya checkpoint, missing {name}")

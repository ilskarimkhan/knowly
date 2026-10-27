"""Ollama and llama.cpp HTTP runtimes. Models are installed explicitly by the operator."""

import asyncio
import base64
import json
import math
import os

import httpx
from fastapi import HTTPException

from app.ai import check_pre_wire_guards
from app.blocking import run
from app.runtime import loopback_url

_slots = asyncio.Semaphore(1)


def config(provider, embedding=False):
    if provider == "ollama":
        selected = os.getenv("OLLAMA_EMBED_MODEL" if embedding else "OLLAMA_MODEL", "")
        if "cloud" in selected.casefold():
            raise HTTPException(
                503, "Cloud-backed Ollama models are disabled; install a local model"
            )
        return (
            loopback_url(os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")),
            selected,
        )
    return (
        loopback_url(
            os.getenv(
                "LLAMACPP_EMBED_URL" if embedding else "LLAMACPP_URL",
                os.getenv("LLAMACPP_URL", "http://127.0.0.1:8080"),
            )
        ),
        os.getenv("LLAMACPP_EMBED_MODEL" if embedding else "LLAMACPP_MODEL", "local"),
    )


async def call(provider, path, body, transport=None):
    url, _ = config(provider, embedding=path in ("/api/embed", "/v1/embeddings"))
    try:
        async with (
            _slots,
            httpx.AsyncClient(
                timeout=httpx.Timeout(120, connect=3),
                transport=transport,
                trust_env=False,
                follow_redirects=False,
            ) as client,
        ):
            await run(check_pre_wire_guards)
            async with client.stream("POST", url + path, json=body) as response:
                if response.status_code != 200:
                    raise HTTPException(
                        503, {"code": "LOCAL_MODEL_UNAVAILABLE", "provider": provider}
                    )
                chunks, size = [], 0
                async for part in response.aiter_bytes():
                    size += len(part)
                    if size > 1024 * 1024:
                        raise ValueError("Oversized local model output")
                    chunks.append(part)
                return json.loads(b"".join(chunks))
    except httpx.TimeoutException:
        raise HTTPException(504, "Local model timed out; no cloud fallback was attempted") from None
    except httpx.HTTPError:
        raise HTTPException(
            503, {"code": "LOCAL_MODEL_UNAVAILABLE", "provider": provider}
        ) from None
    except ValueError:
        raise HTTPException(502, "Invalid local model output") from None


async def generate(provider, schema, system, payload, image=None, transport=None):
    _, model = config(provider)
    if not model:
        raise HTTPException(503, "Install and configure a local model first")
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) > 80000:
        raise HTTPException(413, "AI context exceeds limit")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": text}]
    if provider == "ollama":
        if image:
            messages[1]["images"] = [base64.b64encode(image[1]).decode()]
        options = {
            "temperature": 0.1,
            "num_predict": 6000,
            "num_thread": max(1, int(os.getenv("KNOWLY_CPU_THREADS", "4"))),
        }
        if os.getenv("KNOWLY_GPU_LAYERS"):
            options["num_gpu"] = int(os.environ["KNOWLY_GPU_LAYERS"])
        data = await call(
            provider,
            "/api/chat",
            {
                "model": model,
                "messages": messages,
                "format": schema.model_json_schema(),
                "stream": False,
                "options": options,
                "keep_alive": "5m",
            },
            transport,
        )
        try:
            content = data["message"]["content"]
        except (KeyError, TypeError):
            raise HTTPException(502, "Invalid Ollama response") from None
    else:
        if image:
            raise HTTPException(422, "Use local OCR for images with llama.cpp")
        data = await call(
            provider,
            "/v1/chat/completions",
            {
                "model": model,
                "messages": messages,
                "temperature": 0.1,
                "max_tokens": 6000,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
                },
            },
            transport,
        )
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise HTTPException(502, "Invalid llama.cpp response") from None
    try:
        return schema.model_validate_json(content)
    except (ValueError, TypeError):
        raise HTTPException(502, "Local model returned invalid structured output") from None


async def embed(provider, text, transport=None):
    _, model = config(provider, embedding=True)
    if not model:
        raise HTTPException(503, "Local embedding model is not configured")
    body = {"model": model, "input": text[:12000]}
    if provider == "ollama":
        body["options"] = {"num_thread": max(1, int(os.getenv("KNOWLY_CPU_THREADS", "4")))}
        if os.getenv("KNOWLY_GPU_LAYERS"):
            body["options"]["num_gpu"] = int(os.environ["KNOWLY_GPU_LAYERS"])
    data = await call(
        provider,
        "/api/embed" if provider == "ollama" else "/v1/embeddings",
        body,
        transport,
    )
    try:
        values = data["embeddings"][0] if provider == "ollama" else data["data"][0]["embedding"]
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= 4096
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
        ):
            raise ValueError("Invalid vector")
        return values
    except (KeyError, IndexError, TypeError, ValueError):
        raise HTTPException(502, "Invalid local embedding vector") from None


async def status(provider, transport=None):
    url, model = config(provider)
    try:
        async with httpx.AsyncClient(timeout=3, trust_env=False, transport=transport) as client:
            result = await client.get(url + ("/api/ps" if provider == "ollama" else "/health"))
        data = result.json() if result.status_code == 200 else {}
        loaded = (
            [
                {"name": m.get("name"), "size_vram": m.get("size_vram", 0)}
                for m in data.get("models", [])
            ]
            if provider == "ollama"
            else []
        )
        return {
            "reachable": result.status_code == 200,
            "configured_model": model,
            "loaded_models": loaded,
        }
    except (httpx.HTTPError, ValueError, TypeError):
        return {"reachable": False, "configured_model": model, "loaded_models": []}

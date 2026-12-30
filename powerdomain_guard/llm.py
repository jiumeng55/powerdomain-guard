"""模型接入适配层（支持 OpenAI 兼容云端 API、本地 Ollama HTTP API 与 Agent 宿主回放）。

设计原则：
- 纯标准库 urllib 实现，无第三方依赖；代理对本地 Ollama 必须绕过（ProxyHandler({})）。
- 每次调用记录：厂商、模型名称、接口返回的版本/指纹（如有）、耗时、token 用量、原始输入与原始输出文本。
- 模型负责输出结构化任务参数与中文解释；安全判定不交给模型自由发挥。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, Optional


class LLMError(RuntimeError):
    pass


@dataclass
class LLMCallRecord:
    vendor: str
    model: str
    base_url: str
    prompt_system: str
    prompt_user: str
    raw_response: str
    parsed_json: Optional[dict]
    latency_ms: float
    usage: Dict[str, Any] = field(default_factory=dict)
    model_version_fingerprint: str = ""
    error: str = ""

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    # 本地 Ollama 与直连 API 均使用干净直连 opener（避免系统残留代理指向失效端口）
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def extract_json_from_text(text: str) -> Optional[dict]:
    """从模型回复中提取第一个完整 JSON 对象（兼容 ```json 围栏或前后解释文字）。"""
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        lines = [ln for ln in lines if not ln.strip().startswith("```")]
        s = "\n".join(lines).strip()
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else None
    except Exception:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(s):
        if ch == "{":
            try:
                v, _ = dec.raw_decode(s, i)
                if isinstance(v, dict):
                    return v
            except Exception:
                continue
    return None


class OpenAICompatibleClient:
    """适用于 DeepSeek、Moonshot、OpenAI、阿里云百炼、Ollama (/v1) 的 OpenAI 兼容客户端。"""

    def __init__(self, base_url: str, model: str, vendor: str, api_key: str = "ollama", timeout_s: float = 90.0, use_v1_chat: bool = True) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.vendor = vendor
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.use_v1_chat = use_v1_chat

    @classmethod
    def from_env(cls, vendor: str, model: str, base_url: Optional[str] = None, api_key_env: str = "LLM_API_KEY", use_v1_chat: bool = True) -> "OpenAICompatibleClient":
        url = base_url or os.environ.get("LLM_BASE_URL") or "https://api.deepseek.com/v1"
        key = os.environ.get(api_key_env) or os.environ.get("OPENAI_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("MOONSHOT_API_KEY") or ""
        if not key and "11434" not in url and "localhost" not in url and "127.0.0.1" not in url:
            raise LLMError(f"使用云端 API 需要环境变量 {api_key_env}（未设置，拒绝伪造模型调用记录）")
        return cls(url, model, vendor, api_key=key or "ollama", use_v1_chat=use_v1_chat)

    def chat_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> LLMCallRecord:
        t0 = time.time()
        url = self.base_url
        if self.use_v1_chat:
            if not url.endswith("/chat/completions"):
                url = url + ("/chat/completions" if url.endswith("/v1") or url.endswith("/v4") or url.endswith("/compatible-mode/v1") else "/v1/chat/completions")
            payload = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "stream": False,
            }
            headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"}
        else:
            # Ollama 原生 /api/chat（支持 format=json 强约束）
            url = self.base_url.rstrip("/") + "/api/chat"
            payload = {
                "model": self.model, "stream": False, "format": "json",
                "options": {"temperature": temperature},
                "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            }
            headers = {"Content-Type": "application/json"}

        rec = LLMCallRecord(
            vendor=self.vendor, model=self.model, base_url=self.base_url,
            prompt_system=system_prompt, prompt_user=user_prompt,
            raw_response="", parsed_json=None, latency_ms=0.0,
        )
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
            with _no_proxy_opener().open(req, timeout=self.timeout_s) as resp:
                body = resp.read().decode("utf-8")
            data = json.loads(body)
            rec.model_version_fingerprint = str(data.get("system_fingerprint") or data.get("model") or "")
            if self.use_v1_chat:
                rec.raw_response = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
                rec.usage = data.get("usage") or {}
            else:
                rec.raw_response = str((data.get("message") or {}).get("content") or "")
                rec.usage = {"prompt_eval_count": data.get("prompt_eval_count"), "eval_count": data.get("eval_count")}
            rec.parsed_json = extract_json_from_text(rec.raw_response)
        except urllib.error.HTTPError as e:
            rec.error = f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:400]}"
            rec.latency_ms = round((time.time() - t0) * 1000, 1)
            raise LLMError(rec.error)
        except Exception as e:
            rec.error = str(e)
            rec.latency_ms = round((time.time() - t0) * 1000, 1)
            raise
        rec.latency_ms = round((time.time() - t0) * 1000, 1)
        return rec

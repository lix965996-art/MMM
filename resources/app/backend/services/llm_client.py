"""直接调用 OpenAI 兼容 LLM API — 使用原生 http.client（参考用户代码）"""
from __future__ import annotations

import http.client as http
import json
import logging
import socket
import ssl
from typing import Dict
from urllib.parse import urlparse

from services.state_store import get_all_settings

log = logging.getLogger(__name__)

# Agent 对应的 settings key 映射
AGENT_KEYS = {
    "executor": {
        "base_url": "executor_base_url",
        "api_key": "executor_api_key",
        "model_id": "executor_model_id",
    },
    "reviewer": {
        "base_url": "reviewer_base_url",
        "api_key": "reviewer_api_key",
        "model_id": "reviewer_model_id",
    },
    "editor_ai": {
        "base_url": "editor_ai_base_url",
        "api_key": "editor_ai_api_key",
        "model_id": "editor_ai_model_id",
    },
}

# 环境变量映射（用于子进程）
ENV_MAPPING = {
    "executor_api_key": "ANTHROPIC_API_KEY",
    "executor_base_url": "ANTHROPIC_BASE_URL",
    "reviewer_api_key": "OPENAI_API_KEY",
    "reviewer_base_url": "OPENAI_BASE_URL",
    "reviewer_model_id": "REVIEWER_MODEL_ID",
    "editor_ai_api_key": "EDITOR_AI_API_KEY",
    "editor_ai_base_url": "EDITOR_AI_BASE_URL",
    "editor_ai_model_id": "EDITOR_AI_MODEL_ID",
    "minimax_api_key": "MINIMAX_API_KEY",
    "minimax_group_id": "MINIMAX_GROUP_ID",
    "gemini_api_key": "GEMINI_API_KEY",
    "claude_bin": "CLAUDE_BIN",
    "executor_model_id": "EXECUTOR_MODEL_ID",
    "gpt_image_api_key": "GPT_IMAGE_API_KEY",
    "gpt_image_base_url": "GPT_IMAGE_BASE_URL",
}


def _call_llm_sync(
    base_url: str,
    api_key: str,
    model_id: str,
    prompt: str,
    timeout: int = 300,
) -> str:
    """
    同步调用 LLM — 使用原生 http.client，避免用户依赖。
    支持 http/https，支持自定义端口，支持代理转发地址。
    """
    conn = None
    try:
        parsed = urlparse(base_url)
        scheme = parsed.scheme or "http"
        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)

        if not host:
            raise Exception(f"无法解析 Base URL: {base_url}")

        path = (parsed.path or "").rstrip("/")
        if "/v1/chat/completions" not in path:
            path = path + "/v1/chat/completions"

        payload = json.dumps({
            "model": model_id or "gpt-4",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 65536,
            "stream": False,
        })

        headers = {
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Content-Length": str(len(payload)),
        }

        log.info("[LLM] %s://%s:%s%s model=%s prompt_len=%d",
                 scheme, host, port, path, model_id, len(prompt))

        # 创建连接
        if scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            conn = http.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.HTTPConnection(host, port, timeout=timeout)

        # 发送请求
        conn.request("POST", path, payload, headers)
        res = conn.getresponse()
        data = res.read()

        # 检查状态码
        if res.status != 200:
            error_text = data.decode("utf-8", errors="replace")[:500]
            raise Exception("HTTP %d: %s" % (res.status, error_text))

        # 解析响应
        result = json.loads(data.decode("utf-8"))

        # 提取内容
        if "choices" in result and len(result["choices"]) > 0:
            content = result["choices"][0]["message"]["content"]
            log.info("[LLM] 返回 %d 字符", len(content))
            return content
        else:
            raise Exception("响应格式异常: %s" % json.dumps(result)[:500])

    except socket.timeout:
        raise Exception("请求超时（%d秒），请检查网络连接后重试" % timeout)
    except socket.gaierror:
        raise Exception("无法解析域名，请检查 Base URL 是否正确")
    except ConnectionRefusedError:
        raise Exception("连接被拒绝，请检查 Base URL 和端口是否正确")
    finally:
        if conn:
            conn.close()


async def call_llm(agent: str, prompt: str, timeout: int = 300) -> str:
    """调用 LLM API，从 settings 获取配置。"""
    import asyncio

    settings = await get_all_settings()
    keys = AGENT_KEYS.get(agent)
    if not keys:
        raise Exception("未知 agent: %s" % agent)

    api_key = settings.get(keys["api_key"], "")
    base_url = settings.get(keys["base_url"], "")
    model_id = settings.get(keys["model_id"], "")

    if not api_key:
        raise Exception("未配置 %s 的 API Key，请在设置页面配置" % agent)
    if not base_url:
        raise Exception("未配置 %s 的 Base URL，请在设置页面配置" % agent)

    # 在线程池中运行同步函数
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, _call_llm_sync, base_url, api_key, model_id, prompt, timeout
    )


async def test_connection(agent: str) -> Dict:
    """测试 API 连通性"""
    try:
        reply = await call_llm(agent, "Say hello in one word.", timeout=30)
        return {"ok": True, "message": reply, "agent": agent}
    except Exception as e:
        return {"ok": False, "message": str(e), "agent": agent}


def _call_llm_vision_sync(
    base_url: str,
    api_key: str,
    model_id: str,
    prompt: str,
    image_b64: str,
    mime_type: str = "image/png",
    timeout: int = 120,
) -> str:
    """同步调用支持图片的 LLM — OpenAI 兼容的 vision API"""
    conn = None
    try:
        parsed = urlparse(base_url)
        scheme = parsed.scheme or "http"
        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)

        if not host:
            raise Exception(f"无法解析 Base URL: {base_url}")

        path = (parsed.path or "").rstrip("/")
        if "/v1/chat/completions" not in path:
            path = path + "/v1/chat/completions"

        payload = json.dumps({
            "model": model_id or "gpt-4o",
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {
                        "url": f"data:{mime_type};base64,{image_b64}"
                    }},
                ],
            }],
            "max_tokens": 16000,
            "stream": False,
        })

        headers = {
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Content-Length": str(len(payload)),
        }

        if scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            conn = http.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.HTTPConnection(host, port, timeout=timeout)

        conn.request("POST", path, payload, headers)
        res = conn.getresponse()
        data = res.read()

        if res.status != 200:
            raise Exception("HTTP %d: %s" % (res.status, data.decode("utf-8", errors="replace")[:500]))

        result = json.loads(data.decode("utf-8"))
        if "choices" in result and len(result["choices"]) > 0:
            return result["choices"][0]["message"]["content"]
        else:
            raise Exception("响应格式异常")
    finally:
        if conn:
            conn.close()


async def describe_image(image_path: str, context: str = "") -> str:
    """用 vision LLM 描述图片内容。支持图片识别。"""
    import asyncio
    import base64
    from pathlib import Path

    img = Path(image_path)
    if not img.exists():
        return ""

    img_data = img.read_bytes()
    img_b64 = base64.b64encode(img_data).decode("ascii")

    ext = img.suffix.lower()
    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }
    mime_type = mime_map.get(ext, "image/png")

    prompt = "请详细描述这张图片的内容。包括：图中的示意图、流程图、数据图、表格等。提取其中的关键信息，用于论文写作。"
    if context:
        prompt += "\n\n额外信息：" + context

    settings = await get_all_settings()

    # 尝试 editor_ai，然后 fallback 到 reviewer
    for agent in ("editor_ai", "reviewer"):
        keys = AGENT_KEYS.get(agent)
        if not keys:
            continue
        api_key = settings.get(keys["api_key"], "")
        base_url = settings.get(keys["base_url"], "")
        model_id = settings.get(keys["model_id"], "")
        if not api_key or not base_url:
            continue
        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None, _call_llm_vision_sync,
                base_url, api_key, model_id, prompt, img_b64, mime_type, 120
            )
            log.info("[Vision] Described %s (%d chars) via %s", img.name, len(result), agent)
            return result
        except Exception as e:
            log.warning("[Vision] %s failed for %s: %s", agent, img.name, e)
            continue

    log.warning("[Vision] No vision-capable LLM available for %s", img.name)
    return ""


async def get_env_for_subprocess() -> Dict[str, str]:
    """从 settings 构建子进程环境变量"""
    settings = await get_all_settings()
    env = {}
    for settings_key, env_var in ENV_MAPPING.items():
        val = settings.get(settings_key)
        if val:
            env[env_var] = val
    return env

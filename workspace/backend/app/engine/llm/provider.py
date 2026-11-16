"""LLM Provider 层（architecture §6）：Pydantic AI Agent 工厂 + 统一调用入口。

- OpenAIChatModel(base_url, api_key) 接 GLM 的 OpenAI 兼容端点；模型/端点/key 走 config；
- get_agent(output_type)：按输出类型缓存的 Agent 工厂（同一 output_type 复用同一 Agent）；
- call_llm(...)：统一入口——run_sync 调用 + LlmCall 留痕（请求/响应摘要、耗时、token）；
- 连接失败/超时/HTTP 错误 → AppError("llm_unreachable")，不外泄底层异常细节。

依赖版本坑（requirements.txt 有注）：
- openai 必须锁 2.x（3.x 改用 httpx2 分叉包，respx 拦不到 → 测试会真发外网请求）；
- opentelemetry 必须锁 1.43.0（1.44+ 移除了 pydantic-ai import 的 _events 模块）。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any, TypeVar

from openai import AsyncOpenAI, OpenAIError
from pydantic_ai import Agent, BinaryContent
from pydantic_ai.exceptions import ModelHTTPError, UnexpectedModelBehavior
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from app.config import get_settings
from app.db import SessionLocal
from app.errors import AppError
from app.models import LlmCall

logger = logging.getLogger("grading.llm")

# HTTP 层硬超时（决策 D-19）：coding 模型思考链过长时由网络层兜底掐断，防拖死批改管线
LLM_HTTP_TIMEOUT_SECONDS = 180.0

OutputT = TypeVar("OutputT")

# Agent 缓存：key = output_type（同一输出类型的 Agent 全进程复用，避免重复构建 schema）
_AGENTS: dict[type, Agent] = {}


def _build_model() -> OpenAIChatModel:
    """按 settings 构建 OpenAIChatModel（GLM OpenAI 兼容端点，换供应商=改配置）。"""
    s = get_settings()
    return OpenAIChatModel(
        s.llm_model,
        provider=OpenAIProvider(
            openai_client=AsyncOpenAI(
                base_url=s.llm_base_url,
                api_key=s.llm_api_key,
                timeout=LLM_HTTP_TIMEOUT_SECONDS,
            ),
        ),
    )


def get_agent(output_type: type[OutputT]) -> Agent[None, OutputT]:
    """Agent 缓存工厂：同一 output_type 返回同一实例（defer_model_check 免首查模型可用性）。"""
    cached = _AGENTS.get(output_type)
    if cached is None:
        cached = Agent(
            model=_build_model(),
            output_type=output_type,
            defer_model_check=True,  # 不在构造期校验模型，测试环境无真模型也能建 Agent
        )
        _AGENTS[output_type] = cached
    return cached


def reset_agents() -> None:
    """清空 Agent 缓存（测试换配置后调用；进程内仅测试用）。"""
    _AGENTS.clear()


def _digest(text: str | None, limit: int = 500) -> str | None:
    """摘要：prompt/response 只留前 limit 字符入库（llm_calls 表 Text 摘要字段）。"""
    if text is None:
        return None
    return text[:limit]


def _record_llm_call(
    function_name: str,
    request_digest: str | None,
    response_digest: str | None,
    latency_ms: int,
    usage: Any | None,
    batch_id: int | None,
) -> None:
    """写 LlmCall 留痕：独立短会话，失败只打日志不抛（留痕不影响主流程）。"""
    try:
        db = SessionLocal()
        try:
            db.add(
                LlmCall(
                    batch_id=batch_id,
                    function_name=function_name,
                    request_digest=request_digest,
                    response_digest=response_digest,
                    latency_ms=latency_ms,
                    prompt_tokens=getattr(usage, "input_tokens", None) if usage else None,
                    completion_tokens=getattr(usage, "output_tokens", None) if usage else None,
                    created_at=datetime.now(),
                )
            )
            db.commit()
        finally:
            db.close()
    except Exception:  # noqa: BLE001  留痕失败不阻断批改
        logger.exception("LlmCall 留痕写入失败（function=%s）", function_name)


def call_llm(
    function_name: str,
    prompt: str | list[Any],
    output_type: type[OutputT],
    images: list[tuple[bytes, str]] | None = None,
    batch_id: int | None = None,
    max_tokens: int = 1024,
) -> OutputT:
    """统一 LLM 调用入口。

    - prompt：字符串，或「文本 + BinaryContent 混合列表」（vision 场景）；
    - images：可选 [(png_bytes, media_type), ...]，附加为多模态内容；
    - max_tokens：输出上限（决策 D-19：压住 coding 模型思考链，防结构化调用动辄几分钟），
      经 model_settings=ModelSettings(max_tokens=...) 下发到请求体 max_completion_tokens；
    - 返回结构化输出 result.output；
    - 网络失败/超时/HTTP 错误/输出校验失败 → AppError("llm_unreachable" / "llm_bad_output")。

    留痕：request_digest=prompt 前 500 字、response_digest、latency_ms、token 用量。
    """
    # 组装 user content：纯文本走字符串；有图片则「文本 + 图片」混合列表
    content: str | list[Any]
    if images:
        parts: list[Any] = [prompt if isinstance(prompt, str) else str(prompt)]
        parts.extend(BinaryContent(data=data, media_type=mt) for data, mt in images)
        content = parts
    else:
        content = prompt if isinstance(prompt, str) else str(prompt)

    agent = get_agent(output_type)
    # 模型设置（决策 D-19）：max_tokens 上限经 ModelSettings 下发 → 请求体 max_completion_tokens；
    # llm_disable_thinking=True 时经 extra_body 关思考链（Ark coding 模型的思考 token
    # 计入 max_completion_tokens 预算，不关会把结构化输出 JSON 截断 ⇒ 校验重试耗尽）。
    settings = get_settings()
    model_settings: dict[str, Any] = {"max_tokens": max_tokens}
    if getattr(settings, "llm_disable_thinking", False):
        model_settings["extra_body"] = {"thinking": {"type": "disabled"}}
    started = time.perf_counter()
    try:
        result = agent.run_sync(
            content,
            model_settings=ModelSettings(**model_settings),
        )
    except (ModelHTTPError, UnexpectedModelBehavior) as exc:
        # 模型端 HTTP 错误 / 输出校验重试耗尽
        latency = int((time.perf_counter() - started) * 1000)
        _record_llm_call(function_name, _digest(str(content)), None, latency, None, batch_id)
        code = "llm_bad_output" if isinstance(exc, UnexpectedModelBehavior) else "llm_unreachable"
        raise AppError(code, f"LLM 调用失败（{function_name}）: {code}", status_code=502) from exc
    except (OpenAIError, ConnectionError, TimeoutError, OSError) as exc:
        # 连接失败/超时（openai SDK 网络层异常不含于 httpx 异常链，单独归到这里）
        latency = int((time.perf_counter() - started) * 1000)
        _record_llm_call(function_name, _digest(str(content)), None, latency, None, batch_id)
        raise AppError("llm_unreachable", f"LLM 端点不可达（{function_name}）", status_code=502) from exc

    latency = int((time.perf_counter() - started) * 1000)
    usage = result.usage()
    response_text = str(result.output)
    _record_llm_call(
        function_name,
        _digest(str(content)),
        _digest(response_text),
        latency,
        usage,
        batch_id,
    )
    return result.output

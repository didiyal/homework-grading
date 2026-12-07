"""LLM Provider 层（v0.3.0 加壳架构，D-35）：Pi Agent 子进程 + 统一调用入口。

- call_llm(...)：唯一入口，签名与 v0.2.0 完全一致（四个调用点/PlanServices/模式 B 测试零改动）；
- 实现下沉到 pi_client.py：每步一次性 `pi --mode json --no-session --no-tools` 子进程，
  Pi 只做「读给定材料 → 按 system prompt 输出 JSON」的单步判断器；
- JSON 契约 = 四个业务 pydantic 模型（MergedContract/ImageUnderstanding/ScoreResult/list[str]），
  system prompt 锁 schema + TypeAdapter 校验（兼容 BaseModel 与 list[str]）+ 有限次重发
  （对冲 Pi 无 response schema）；
- 超时/进程失败 → AppError("llm_unreachable")；JSON/校验失败 → AppError("llm_bad_output")，
  错误码字面不变（planner 单生隔离与既有断言依赖）；
- 留痕：LlmCall 照常写（Pi usage 提供 token，取不到留 NULL）。

旧实现（pydantic-ai Agent 工厂 + OpenAI SDK 直连）已移除；依赖 openai/pydantic-ai
在 requirements.txt 的锁版注释保留至阶段 4 测试迁移完成后一并清理。
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from typing import Any, TypeVar

from app.config import get_settings
from app.db import SessionLocal
from app.engine.llm.pi_client import call_pi, extract_json_output
from app.errors import AppError
from app.models import LlmCall

logger = logging.getLogger("grading.llm")

OutputT = TypeVar("OutputT")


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
                    # usage 由 call_llm 传入 = _usage_to_tokens 的 (input, output) tuple（或 None）
                    prompt_tokens=usage[0] if usage else None,
                    completion_tokens=usage[1] if usage else None,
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
    """统一 LLM 调用入口（v0.3.0 起实现 = Pi 子进程，D-35 加壳架构）。

    签名与调用语义不变（四个调用点、PlanServices、模式 B 测试零改动）：
    - prompt：字符串，或「文本 + (bytes, media_type) 混合列表」（vision 场景，兼容旧签名）；
    - output_type：pydantic 模型 = JSON 契约，Pi 输出经本模型校验后返回；
    - max_tokens：作为 Pi system prompt 中的输出预算提示（Pi 无请求级 max_tokens 参数）；
    - 返回结构化实例；超时/进程失败 → AppError("llm_unreachable", 502)；
      JSON 解析/pydantic 校验失败 → 有限次重发后 AppError("llm_bad_output", 502)。

    留痕：request_digest=prompt 前 500 字、response_digest、latency_ms、token 用量
    （Pi JSON 事件 usage 提供不了时两列 NULL，表本就 nullable）。
    """
    # —— 组装 user prompt：兼容旧签名（images 为 bytes 元组时落临时文件给 Pi @file）——
    text_part = prompt if isinstance(prompt, str) else str(prompt)
    # JSON 骨架尾注（近因效应强化）：system prompt 之外的第二道锁——实测 Pi+Ark
    # 对 system 约束的遵守不稳定（时守时破），user 消息末尾重复骨架 + 填空模板
    # 能把合规率显著拉高（few-shot 空位让模型「续写」而非自由发挥）。
    skeleton = _json_skeleton_for(output_type)
    text_part = f"{text_part}\n\n【输出格式强制提醒】直接输出符合 schema 的 JSON（字段名英文原样），第一个字符必须是 {{ 或 [。参考骨架（用实际值填充，不要照抄占位符）：\n{skeleton}"
    image_paths: list[str] = []
    temp_files: list[str] = []
    try:
        if images:
            import tempfile

            for data, mt in images:
                suffix = {
                    "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
                    "image/gif": ".gif", "image/bmp": ".bmp",
                }.get(mt, ".png")
                fd, tmp = tempfile.mkstemp(suffix=suffix, prefix="pi_img_")
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                temp_files.append(tmp)
                image_paths.append(tmp)

        started = time.perf_counter()
        system_prompt = _system_prompt_for(function_name, output_type, max_tokens)
        settings = get_settings()
        timeout = settings.pi_timeout_vision if image_paths else settings.pi_timeout
        # 多图分批（Pi 文档：部分模型每消息图片上限 4；>4 张逐批调用，**逐批校验**
        # 而非拼接后校验——拼接两个 JSON 对象会产生 trailing characters）。
        batches = _chunk_image_paths(image_paths, batch_size=4) or [[]]
        last_err: AppError | None = None
        batch_results: list[OutputT] = []
        payload_texts: list[str] = []  # 各批提取出的 JSON payload（留痕 response_digest 用）
        usage_total: dict | None = None
        for batch in batches:
            try:
                text, usage = call_pi(
                    system_prompt=system_prompt,
                    user_prompt=text_part,
                    image_paths=batch,
                    timeout_seconds=timeout,
                )
                # 每批独立走「提取 → pydantic 校验 → 单批重发」
                batch_result, payload_text = _validate_with_retry(
                    output_type, text, system_prompt, text_part, batch, timeout, logger,
                )
                batch_results.append(batch_result)
                payload_texts.append(payload_text)
                if usage:
                    usage_total = usage
            except AppError as exc:
                last_err = exc
                break
        if last_err is not None:
            _record_llm_call(function_name, _digest(text_part), None,
                             int((time.perf_counter() - started) * 1000), None, batch_id)
            raise last_err

        # 多批结果合并：vision 场景（ImageUnderstanding）合并 description 与 urls；
        # 单批/纯文本场景直接用唯一结果。非 vision 输出类型不走多批，无需通用合并。
        result: OutputT | None = None
        if len(batch_results) == 1:
            result = batch_results[0]
        elif hasattr(batch_results[0], "description"):
            merged_desc = "\n".join(getattr(r, "description", "") for r in batch_results)
            merged_urls: list[str] = []
            for r in batch_results:
                for u in getattr(r, "urls", []) or []:
                    if u not in merged_urls:
                        merged_urls.append(u)
            result = batch_results[0].__class__(description=merged_desc, urls=merged_urls)
        else:
            result = batch_results[0]

        raw_text = "\n".join(payload_texts)
        latency = int((time.perf_counter() - started) * 1000)
        _record_llm_call(
            function_name, _digest(text_part), _digest(raw_text),
            latency, _usage_to_tokens(usage_total), batch_id,
        )
        return result
    finally:
        for tmp in temp_files:
            try:
                os.remove(tmp)
            except OSError:
                pass


def _chunk_image_paths(paths: list[str], batch_size: int) -> list[list[str]]:
    """图片路径按批切分（Pi 部分模型每消息上限 4 张；空列表 → 单个空批）。"""
    if not paths:
        return []
    return [paths[i : i + batch_size] for i in range(0, len(paths), batch_size)]


def _usage_to_tokens(usage: dict | None) -> tuple[int | None, int | None]:
    """Pi usage → (prompt_tokens, completion_tokens)；取不到返回 (None, None)。"""
    if not usage:
        return None, None
    try:
        return int(usage.get("input") or 0) or None, int(usage.get("output") or 0) or None
    except (TypeError, ValueError):
        return None, None


def _json_skeleton_for(output_type: type) -> str:
    """生成输出 JSON 的填空骨架（类型→占位值），供 user prompt 尾注强化遵循。"""
    try:
        schema = output_type.model_json_schema()
    except Exception:  # noqa: BLE001
        return '{"response": "..."}'

    def _fill(prop_schema: dict) -> object:
        t = prop_schema.get("type")
        if "enum" in prop_schema:
            return prop_schema["enum"][0]
        if t == "integer":
            return 0
        if t == "boolean":
            return False
        if t == "number":
            return 0.0
        if t == "array":
            item = prop_schema.get("items") or {}
            return [_fill(item)] if item else ["..."]
        if t == "object":
            props = prop_schema.get("properties") or {}
            return {k: _fill(v) for k, v in props.items()}
        return "..."

    props = schema.get("properties") or {}
    if not props:
        return '["..."]'
    return json.dumps({k: _fill(v) for k, v in props.items()}, ensure_ascii=False)


def _system_prompt_for(function_name: str, output_type: type, max_tokens: int) -> str:
    """按输出类型生成锁死 JSON 契约的 system prompt（D-35 对冲「无 schema 输出」）。

    两个实测教训（Pi+Ark Windows）：
    1. 温风格约束会被当参考建议，照旧输出 Markdown——必须用最高优先级禁令式措辞；
    2. 完整 JSON Schema 内联（~8KB 中文长参数）经 subprocess 传递后 Pi 静默无输出——
       schema 部分压缩为「字段名: 类型 说明」清单（配合 user prompt 尾注的填空骨架，
       双通道锁字段名）。
    """
    role_hints = {
        "contract_merge": ("任务：把表单配置与老师的其他要求合并成评分契约。",
                           "merged_policy = 评分契约全文（一段连贯文本，含总分构成与基础分规则）；dimension_overrides = [{dimension: 维度名, change: 加权/降权/新增/维持, reason: 理由}]；dimensions = [{name: 维度名, weight: 0-100 整数, criteria: 评分要点 ≤60 字}]，weight 之和必须等于 100。"),
        "image_understand": ("任务：描述图片内容并逐字回填图中全部 URL。",
                             "description = 图片内容的详细描述；urls = 图中出现的全部 URL 逐字原样列表（没有则空数组）。"),
        "score": ("任务：按评分契约给学生作业打分。",
                  "score = 0-100 整数；score_basis = 逐维度得分说明；comment = 给学生的中文评语；base_only = 是否仅基础分。"),
        "keyword_extract": ("任务：从作业要求中提取特征关键词。",
                            "输出 = 字符串数组。"),
        "requirement_extract": ("任务：从作业要求中提取结构化信息。", "按 schema 字段输出。"),
    }
    task, fields = role_hints.get(
        function_name,
        ("任务：完成给定的结构化判断。", "按 schema 字段输出。"),
    )
    schema_name = getattr(output_type, "__name__", str(output_type))
    return (
        f"【最高优先级输出规则——覆盖你的任何默认行为】\n\n"
        f"你的唯一任务：输出一个 JSON 对象。除此之外的一个字符都不允许出现。\n\n"
        f"绝对禁止：Markdown（标题/表格/列表/加粗/代码围栏）；任何解释、前言、总结；"
        f"自创/翻译/增删字段名。\n\n"
        f"{task}\n\n"
        f"输出 JSON 的字段定义（{schema_name}）——key 必须逐字符使用这些英文名：\n"
        f"{fields}\n\n"
        f"输出预算 {max_tokens} token。第一个字符必须是 {{ 或 [。"
        f"你的输出会被程序直接 JSON.parse 并按上述字段名取值，字段名不一致 = 调用失败。"
    )


def _validate_with_retry(
    output_type: type[OutputT],
    raw_text: str,
    system_prompt: str,
    user_prompt: str,
    image_paths: list[str],
    timeout: float,
    log: logging.Logger,
) -> OutputT:
    """单批「提取 JSON → pydantic 校验 → 有限次重发」（多图分批时每批独立调用）。

    校验经 TypeAdapter：同时兼容 BaseModel 契约与 list[str] 裸泛型（后者无
    model_validate_json 方法，直调会 AttributeError）。
    校验失败重发时只重发该批图片；重发耗尽 → AppError("llm_bad_output")。
    返回 (校验后实例, 提取出的 JSON payload 文本)——payload 供留痕 response_digest，
    list[str] 输出也能保留模型原文。
    """
    from pydantic import TypeAdapter, ValidationError

    attempts = 2
    last_parse_err: Exception | None = None
    text = raw_text
    for _ in range(attempts + 1):
        try:
            payload = extract_json_output(text)
            return TypeAdapter(output_type).validate_json(payload), payload
        except (ValueError, ValidationError) as exc:
            last_parse_err = exc
            log.warning(
                "Pi 输出不符合 %s 契约（单批重发中…）err=%s",
                getattr(output_type, "__name__", output_type), str(exc)[:120],
            )
            try:
                text, _ = call_pi(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt
                    + "\n\n（上一次输出不符合 JSON 契约，请严格只输出符合 schema 的 JSON，"
                    "字段名英文原样，不要任何解释文字。）",
                    image_paths=image_paths,
                    timeout_seconds=timeout,
                )
            except AppError as exc2:
                raise AppError(
                    "llm_bad_output",
                    f"Pi 输出不符合 {getattr(output_type, '__name__', output_type)} 契约"
                    f"（重发时调用失败）: {str(exc2.message)[:80]}",
                    status_code=502,
                ) from exc2
    raise AppError(
        "llm_bad_output",
        f"Pi 输出不符合 {getattr(output_type, '__name__', output_type)} 契约: "
        f"{str(last_parse_err)[:120]}",
        status_code=502,
    )

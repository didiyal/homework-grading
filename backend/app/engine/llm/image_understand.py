"""图片理解（FR-16）：vision 模型读学生提交的图片，输出内容描述文本。

v0.1 管线位置：parse_zip 提取的图片（截图/流程图）→ understand_images → 描述文本
拼进评分 prompt（scoring.image_desc），让评分模型「看得见」图片内容。
"""
from __future__ import annotations

from pathlib import Path

from app.engine.llm.provider import call_llm

# 支持的图片类型（BinaryContent media_type）
_MEDIA_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

_PROMPT_TMPL = (
    "你是课程作业批改助手。请客观描述下面这些图片的内容（学生作业中的截图/流程图/图表），"
    "供评分模型参考。逐图描述，每张 2~4 句：图里画了什么、属于什么类型（界面截图/流程图/"
    "数据图表/手写照片等）、与「{context}」的关联度。不要打分，只描述。"
)


def understand_images(image_paths: list[str | Path], context_text: str) -> str:
    """读多张图片 → 一段内容描述文本。

    - image_paths：图片文件路径列表；
    - context_text：作业上下文（作业要求摘要/特征词），帮助模型对准主题；
    - 无图片/全部不支持 → 返回空串（不发起 LLM 调用）；
    - 读取失败或 LLM 不可达 → 抛 AppError（由上层按失败隔离处理）。
    """
    if not image_paths:
        return ""

    images: list[tuple[bytes, str]] = []
    for p in image_paths:
        path = Path(p)
        media_type = _MEDIA_TYPES.get(path.suffix.lower())
        if media_type is None:
            continue  # 不支持的类型跳过（如 .svg/.heic）
        data = path.read_bytes()
        if not data:
            continue
        images.append((data, media_type))

    if not images:
        return ""

    # 单次调用读全部图片（architecture §3.2：image_understand 单次调用）
    prompt = _PROMPT_TMPL.format(context=context_text or "本次作业")
    result: str = call_llm(
        "image_understand",
        prompt,
        str,
        images=images,
        max_tokens=600,
    )
    return (result or "").strip()

"""图片理解（FR-16）：vision 模型读学生提交的图片，输出内容描述文本。

v0.1 管线位置：parse_zip 提取的图片（截图/流程图）→ understand_images → 描述文本
拼进评分 prompt（scoring.image_desc），让评分模型「看得见」图片内容。

P-029（决策 D-2026-11-23-27「批改正确性优先于成本」）：
- 输出改为结构化 ImageUnderstanding（description + urls）：URL 必须逐字原样回填，
  不再依赖 vision 转述正文里「顺带提到链接」（转述截断曾丢掉截图里的 gitee 仓库地址）；
- max_tokens 600 → 1500（多图 + 链接清单的输出预算）；
- 返回值保持 str（调用方 planner 与既有测试桩依赖 str）：description 正文 +
  紧跟「图中链接: <url>」清单行，planner 既有 URL_RE 回灌逻辑零改动即可命中。
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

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
    "数据图表/手写照片等）、与「{context}」的关联度。不要打分，只描述。\n"
    "另外必须完整填写 urls 字段：把图中出现的全部链接/URL 逐字原样填入（包括截图中显示的"
    "仓库地址、浏览器地址栏里的链接、正文里贴的 URL，一字不改，https:// 前缀照抄）；"
    "一张图都没有任何链接时 urls 才返回空列表。"
)


class ImageUnderstanding(BaseModel):
    """vision 读图结构化输出（P-029）：描述 + 图中 URL 逐字清单。

    urls 单列成结构化字段的原因：纯文本转述里链接常被模型改写/截断
    （马林峰批次 10 张截图的 gitee 仓库地址在 600 token 转述截断时丢失），
    要求「逐字原样回填 + 独立字段」后 planner 才能可靠回灌仓库地址重判。
    """

    description: str = Field(description="逐图描述：每图 2~4 句，图里是什么、属于什么类型、与作业的关联")
    urls: list[str] = Field(default_factory=list, description="图中出现的全部 URL，逐字原样回填（包括截图中显示的链接文本）；一张图都没有链接时为空列表")


def understand_images(
    image_paths: list[str | Path], context_text: str, batch_id: int | None = None
) -> str:
    """读多张图片 → 一段内容描述文本（含「图中链接: <url>」清单行）。

    - image_paths：图片文件路径列表；
    - context_text：作业上下文（作业要求摘要/特征词），帮助模型对准主题；
    - batch_id：llm_calls 留痕归属批次（默认 None，既有调用不传行为不变）；
    - 无图片/全部不支持 → 返回空串（不发起 LLM 调用）；
    - 读取失败或 LLM 不可达 → 抛 AppError（由上层按失败隔离处理）；
    - 返回 str：description 正文 + 紧跟链接清单行（planner 的 URL_RE 回灌按文本正则
      命中，故必须保持 str 返回类型不变）。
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
    # 结构化输出 ImageUnderstanding（P-029）；max_tokens 1500 = 描述 + 链接清单预算
    prompt = _PROMPT_TMPL.format(context=context_text or "本次作业")
    result: ImageUnderstanding = call_llm(
        "image_understand",
        prompt,
        ImageUnderstanding,
        images=images,
        batch_id=batch_id,
        max_tokens=1500,
    )
    description = (result.description or "").strip()
    link_lines = ["图中链接: " + u for u in (result.urls or []) if str(u).strip()]
    if not link_lines:
        return description
    return "\n".join([description, *link_lines]).strip()

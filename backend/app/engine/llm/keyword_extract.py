"""特征词提取（FR-08：契约配置页的「自动提取候选」按钮数据源）。

作业要求文本 → LLM 结构化输出 list[str]：高频名词/技术词/专有名等作业特征词，
老师在前端增删后进入 contract.topic_keywords。
"""
from __future__ import annotations

from app.engine.llm.provider import call_llm

# 提示词：明确提取口径（高频名词/技术词/专有名），上限 max_n
_PROMPT_TMPL = (
    "你是课程作业批改助手。请从下面的作业要求文本中提取「特征词」——"
    "即用于判断学生作业内容是否切题的关键词：高频名词、技术术语、专有名（如实验/课程名称、"
    "方法名、设备名、软件名等）。要求：\n"
    "- 最多 {max_n} 个，按重要性排序；\n"
    "- 每个词 2~10 个汉字，不要短语式句子；\n"
    "- 只输出词列表，不要解释。\n\n"
    "作业要求文本：\n{assignment_text}"
)


def extract_keywords(assignment_text: str, max_n: int = 10) -> list[str]:
    """提取作业特征词候选（LLM 结构化输出 list[str]）。

    LLM 输出非法/不可达时抛 AppError（由调用方决定降级为手工填写）。
    """
    prompt = _PROMPT_TMPL.format(max_n=max_n, assignment_text=assignment_text[:3000])
    # LLM 可能多给，代码侧截断到 max_n（不信 LLM 自觉）
    keywords: list[str] = call_llm("keyword_extract", prompt, list[str], max_tokens=300)
    cleaned = [kw.strip() for kw in keywords if isinstance(kw, str) and kw.strip()]
    return cleaned[:max_n]

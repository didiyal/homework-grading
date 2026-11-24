"""契约合并（FR-08/09，architecture §3.4）：表单 + 其他要求 → merged_policy + dimension_overrides。

- 表单项：作业性质（报告类/编程类）、严厉度（宽松/适中/严格）、基础分、特征词；
- extra_requirements：老师自由文本「其他要求」（如「图表占 20%」「代码要能跑」）；
- LLM 产出完整契约文本 merged_policy + 每个维度的调整说明 DimensionChange，
  前端契约确认页整体展示，老师确认后开批（FR-09 确认门数据源）。
"""
from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.constants import BASE_SCORE_DEFAULT
from app.engine.llm.provider import call_llm

# 表单缺省值（任务口径：缺失时用默认 宽松/60/无特征词）。
# DEFAULT_BASE_SCORE 保留原名 re-export（routers/contracts.py 按此名导入），
# 数值单源 = app.constants.BASE_SCORE_DEFAULT。
DEFAULT_SEVERITY = "宽松"
DEFAULT_BASE_SCORE = BASE_SCORE_DEFAULT


class DimensionChange(BaseModel):
    """单个维度的调整说明（FR-09 确认页逐条展示）。"""

    dimension: str = Field(description="维度名，如：内容切题度/报告结构/代码质量/图表规范")
    change: str = Field(description="调整方向，如：加权/降权/新增/维持")
    reason: str = Field(description="调整理由（来自哪条要求）")


class DimensionSpec(BaseModel):
    """结构化评分维度（FR-09 确认页表格展示）。"""

    name: str = Field(description="维度名，如：内容切题度/代码质量/报告结构/图表规范")
    weight: int = Field(ge=0, le=100, description="该维度权重百分比")
    criteria: str = Field(default="", description="评分要点：怎么给分/扣分（≤60字）")


class MergedContract(BaseModel):
    """契约合并结果（入库 ScoringContract.merged_policy / dimension_overrides）。"""

    merged_policy: str = Field(description="合并后完整契约文本（评分 prompt 内嵌用）")
    dimension_overrides: list[DimensionChange] = Field(default_factory=list)
    dimensions: list[DimensionSpec] = Field(
        default_factory=list,
        description="结构化评分维度（确认页表格）；默认空列表兼容旧录制/桩输出",
    )


_PROMPT_TMPL = """你是课程作业批改系统的评分契约生成器。请把下面的表单配置与老师的「其他要求」\
合并成一份完整、可执行的评分契约文本（merged_policy），并明确列出每个评分维度的调整。

## 表单配置
- 作业性质：{assignment_type}（决定文档判定：编程类看仓库链接，报告类看报告结构）
- 严厉度：{severity}
- 基础分：{base_score}（0-100，出现异常情况时只给基础分）
- 特征词（内容切题判定）：{keywords}

## 老师的其他要求
{extra_requirements}

## 输出要求
1. merged_policy：一份结构完整的评分契约文本，包含——总分构成（各维度及权重，权重要体现严厉度）、\
基础分规则、异常封顶规则（仅图片/内容极少/内容不相关/格式未解析⇒只给基础分）、特征词切题判定标准。\
严厉度语义：宽松=有证据即给分；适中=按证据给满；严格=按规范度扣分。
2. dimension_overrides：列出每个评分维度的调整（dimension/change/reason），\
其中由「其他要求」引发的调整必须逐条显式写出并注明理由；若无其他要求则各维度标「维持」。
3. dimensions：把上条 merged_policy 里的总分构成拆成结构化维度列表，逐维度输出 \
name（维度名）/weight（权重百分比整数）/criteria（评分要点，≤60 字）；\
各维度 weight 之和必须等于 100，criteria 必须体现严厉度语义（宽松/适中/严格）\
与「其他要求」的约束，且与 merged_policy 自洽（name 与权重口径不得互相矛盾）。
4. 契约文本控制在 200 字内：语义完整即可，不要展开示例与解释。"""


# ---------- 权重句式兜底解析（LLM 未给 dimensions 时从 merged_policy 反解） ----------
# 单个维度对：<维度名><权重>[%]。「分/字/个…」这类量词后视作非权重，避免「基础分60分」误判。
_DIM_PAIR_RE = re.compile(
    r"([A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff]{0,11})\s*[:：]?\s*"
    r"(\d{1,3})\s*[%％]?(?![分字个人条项日年月份])"
)
# 句式前缀（「总分=」「总分构成：」「权重：」）先抹掉，否则会被当成一个维度名吃掉权重。
_WEIGHT_LABEL_RE = re.compile(r"(?:总分构成|总分|各维度权重|维度权重|权重)\s*[=＝:：]\s*")
# 维度之间的分隔符：+ 、 ， , / ； ; | 及空白。
_DIM_SEP_RE = re.compile(r"[+＋、,，/／;；|\s]+")
# 非维度词的排除词根（基础分/总分/满分/封顶/门槛/基准/权重本身）。
_DIM_STOPWORDS = ("基础", "总分", "满分", "封顶", "门槛", "基准", "权重")


def _fallback_dimensions(policy: str) -> list[DimensionSpec]:
    """兜底：从 merged_policy 的权重句式反解 (name, weight)，criteria 置空。

    - 形如「内容切题40%+代码质量35%+报告结构15%+图表规范10%」；
    - 也兼容「内容40/结构30/深度20/规范10」无百分号写法；
    - 吃掉「总分=」前缀与 + 、 / ； 等分隔符；权重按字面 int 返回（累加≠100 也不归一）；
    - 解析不到返回 []。
    """
    text = _WEIGHT_LABEL_RE.sub(" ", policy or "")
    pairs: list[tuple[str, int, int, int]] = []
    for m in _DIM_PAIR_RE.finditer(text):
        name, weight = m.group(1).strip(), int(m.group(2))
        if not name or weight > 100:  # 超界权重不是维度权重（如年份/字数），丢弃
            continue
        if any(bad in name for bad in _DIM_STOPWORDS):
            continue
        pairs.append((name, weight, m.start(), m.end()))
    if not pairs:
        return []

    # 按「仅由分隔符相连」切段：取最长的一段，避开正文里零散的「xx20」噪声。
    groups: list[list[tuple[str, int, int, int]]] = [[pairs[0]]]
    for prev, cur in zip(pairs, pairs[1:]):
        if _DIM_SEP_RE.fullmatch(text[prev[3]:cur[2]]):
            groups[-1].append(cur)
        else:
            groups.append([cur])
    best = max(groups, key=len)
    return [DimensionSpec(name=name, weight=weight) for name, weight, _, _ in best]


def _form_view(form: dict) -> dict:
    """表单项归一化：缺失字段用默认值（宽松/60/无特征词），非法严厉度也回落默认。"""
    severity = form.get("severity") or DEFAULT_SEVERITY
    if severity not in ("宽松", "适中", "严格"):
        severity = DEFAULT_SEVERITY
    try:
        base_score = int(form.get("base_score", DEFAULT_BASE_SCORE))
    except (TypeError, ValueError):
        base_score = DEFAULT_BASE_SCORE
    base_score = max(0, min(100, base_score))
    keywords = [str(k) for k in (form.get("topic_keywords") or []) if str(k).strip()]
    return {
        "assignment_type": form.get("assignment_type") or "报告类",
        "severity": severity,
        "base_score": base_score,
        "keywords": keywords,
        "extra_requirements": (form.get("extra_requirements") or "").strip(),
    }


def merge_contract(form: dict, extra_requirements: str, batch_id: int | None = None) -> MergedContract:
    """表单 + 其他要求 → MergedContract（LLM 结构化输出）。

    - form：契约表单 dict（assignment_type/severity/base_score/topic_keywords/extra_requirements）；
    - extra_requirements：其他要求文本（与 form["extra_requirements"] 拼接，均无则「无」）；
    - batch_id：llm_calls 留痕归属批次（P-029③，默认 None ⇒ 既有调用行为不变）。
    """
    f = _form_view(form)
    extra = "；".join(x for x in [f["extra_requirements"], (extra_requirements or "").strip()] if x)
    prompt = _PROMPT_TMPL.format(
        assignment_type=f["assignment_type"],
        severity=f["severity"],
        base_score=f["base_score"],
        keywords="、".join(f["keywords"]) if f["keywords"] else "（无，由 LLM 按作业性质自拟切题标准）",
        extra_requirements=extra or "（无其他要求）",
    )
    merged: MergedContract = call_llm(
        "contract_merge", prompt, MergedContract, max_tokens=800, batch_id=batch_id
    )
    # 兜底：merged_policy 为空则视为无效输出
    if not (merged.merged_policy or "").strip():
        raise ValueError("contract_merge 返回空 merged_policy")
    # 兜底：LLM 未给 dimensions（旧录制/桩输出）→ 从 merged_policy 权重句式反解
    if not merged.dimensions:
        merged.dimensions = _fallback_dimensions(merged.merged_policy)
    return merged

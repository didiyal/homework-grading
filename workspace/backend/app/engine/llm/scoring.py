"""评分函数（FR-10/17）：LLM 结构化评分 + 代码侧封顶兜底。

封顶规则（architecture §3.3，代码侧强制、不信 LLM 自觉）：
- capped=True（判定异常且触发封顶：仅图片/内容极少/内容不相关/格式未解析/仅仓库URL/
  有报告·无仓库 等）⇒ score=base_score 且 base_only=True；
- capped=False ⇒ 尊重 LLM 输出（含「有报告·无仓库地址」档：判定异常进复核但不封顶，
  v0.1.1 FR-V011-02 的判定态/封顶态解耦）；
- score 超界（LLM 想给 120）⇒ clamp 到 0-100。

严厉度三档语义（skill 第 7 步规则固化，architecture §3.2 score 行）写进 prompt 模板。
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from app.constants import BASE_SCORE_DEFAULT
from app.engine.llm.provider import call_llm


class ScoreResult(BaseModel):
    """单生评分结果（Grade 表 machine_score/score_basis/comment/base_only 的数据源）。

    注意：score 不加 ge/le 约束——LLM 给 120 时要让结构化校验先通过，
    由代码侧 clamp 到 0-100（封顶兜底必须在代码里，不能靠 pydantic 拒绝）。
    """

    score: int = Field(description="机器分（LLM 原始值，代码侧 clamp 0-100）")
    score_basis: str = Field(description="评分依据（逐维度得分说明）")
    comment: str = Field(description="给学生的评语")
    base_only: bool = Field(default=False, description="是否仅基础分（异常封顶）")


# 严厉度三档 → 评分语义（写进 prompt，LLM 按档给分）
_SEVERITY_SEMANTICS = {
    "宽松": "有证据即给分：只要作业中出现了对应维度的内容（哪怕简略），就按该维度上限附近给分。",
    "适中": "按证据给满：各维度按学生实际完成度给分，做了什么给什么，不额外加也不额外扣。",
    "严格": "按规范度扣分：从满分起评，按每维度缺失/不规范之处逐项扣分，标准从严。",
}

_PROMPT_TMPL = """你是课程作业批改系统的评分模型。请按下面的评分契约给学生作业打分。

## 评分契约（merged_policy）
{merged_policy}

## 严厉度语义（按契约的严厉度档位执行）
{severity_semantics}

## 本生文档情况
- 判定状态：{status}（normal=正常文档；其余为异常判定）
- 文件类型：{ext}
- 正文长度：{text_len} 字
- 链接提取：{urls}
- 解析备注：{parse_note}

## 正文摘要（截取）
{record_text}

## 图片内容描述（vision 模型读图结果；空=无图片或未读）
{image_desc}

## 输出要求
按契约的维度逐项评判，输出：
- score：0-100 整数总分（{capped_hint}）；
- score_basis：逐维度得分说明（维度名+得分+依据）；
- comment：给学生的中文评语（2~4 句，具体到内容，不说空话）；
- base_only：是否仅给基础分。"""

# 封顶提示（v0.1.1：判定态与封顶态解耦后，prompt 必须按 capped 而非 status 给指示）
_CAPPED_HINT_CAPPED = "本次判定触发封顶：只需按契约给基础分口径，代码侧会强制封顶"
_CAPPED_HINT_UNCAPPED = "本次判定不封顶：请按报告实际质量正常给分（判定提示仅用于复核参考）"


def _summarize_run_signals(record: dict[str, Any], limit: int = 8000) -> str:
    """把解析记录压成 prompt 用的文本摘要（run_signals：正文/链接/备注）。

    正文取 text_full（全文，P-029：评分模型要看全貌，1200 摘要是批次 27 漏判根因），
    无 text_full 的旧调用方/旧记录回退 text（text_head 截断版），行为兼容。
    """
    text = str(record.get("text_full") or record.get("text") or "")
    urls = record.get("urls") or [u for u in (record.get("url"), record.get("repo"), record.get("homepage")) if u]
    parts = [
        text[:limit] if text else "（无正文）",
        "链接: " + ("; ".join(urls) if urls else "（无）"),
        "解析备注: " + str(record.get("parse_note") or "（无）"),
    ]
    return "\n".join(parts)


def _resolve_capped(capped: bool | None, status: str) -> bool:
    """封顶标志归一：显式入参保真；None 回退到旧口径 (status != 'normal')。

    默认值给 None 而非 True/False 的理由（v0.1.1 Step 10）：
    - 若默认 False，既有「非 normal ⇒ 封顶」用例会全红（调用方漏传即失去封顶）；
    - 若默认 True，正常态调用方漏传会被误封顶；
    - None 回退到旧语义 (status != "normal") ⇒ 漏改的调用方行为零变更，不崩。
    planner 必须显式传（判定态与封顶态已解耦，不能靠 status 字面推断）。
    """
    if capped is None:
        return str(status) != "normal"
    return bool(capped)


def score_one(
    contract_dict: dict[str, Any],
    record: dict[str, Any],
    status: str,
    image_desc: str = "",
    capped: bool | None = None,
    batch_id: int | None = None,
) -> ScoreResult:
    """单生评分：LLM 结构化输出 → 代码侧封顶兜底。

    - contract_dict：ScoringContract 行的 dict（含 merged_policy/base_score/severity）；
    - record：parse_zip 输出的提交记录 dict（text/text_full/ext/urls/parse_note 等）；
    - status：doc_status 判定原文字符串（**仅供 prompt 展示**，不再决定封顶）；
    - image_desc：image_understand 的描述文本（可空）；
    - capped：是否封顶基础分。planner 用 doc_status.is_capped() 显式传入；
      默认 None ⇒ 回退旧口径 (status != "normal")，保证漏改调用方行为不变；
    - batch_id：llm_calls 留痕归属批次（P-029：此前 447 条留痕 batch_id 全 NULL），
      默认 None ⇒ 不传的既有调用行为不变。

    兜底（FR-17，代码强制）：capped=True ⇒ score=base_score 且 base_only=True，
    与 LLM 输出无关；capped=False ⇒ 采用 LLM 输出；score 超界 clamp 0-100。
    """
    base_score = int(contract_dict.get("base_score", BASE_SCORE_DEFAULT) or BASE_SCORE_DEFAULT)
    severity = str(contract_dict.get("severity") or "适中")
    merged_policy = str(contract_dict.get("merged_policy") or "（契约缺失：按通用标准评分，基础分 %d）" % base_score)

    capped_flag = _resolve_capped(capped, status)

    prompt = _PROMPT_TMPL.format(
        merged_policy=merged_policy[:4000],
        severity_semantics=_SEVERITY_SEMANTICS.get(severity, _SEVERITY_SEMANTICS["适中"]),
        status=status,
        ext=str(record.get("ext") or ""),
        text_len=len(str(record.get("text") or "")),
        urls="; ".join(record.get("urls") or []) or "（无）",
        parse_note=str(record.get("parse_note") or "（无）"),
        record_text=_summarize_run_signals(record),
        image_desc=image_desc or "（无图片描述）",
        capped_hint=_CAPPED_HINT_CAPPED if capped_flag else _CAPPED_HINT_UNCAPPED,
    )

    # LLM 输出（允许其 JSON 越界，clamp 在代码侧做）；max_tokens=1024 压住思考链（D-19）
    raw: ScoreResult = call_llm("score", prompt, ScoreResult, max_tokens=1024, batch_id=batch_id)

    score = int(raw.score)
    if score < 0:
        score = 0
    elif score > 100:
        score = 100

    # —— 封顶兜底（代码侧强制，不信 LLM；v0.1.1 起读 capped 而非 status 字面）——
    if capped_flag:
        score = base_score
        base_only = True
    else:
        base_only = bool(raw.base_only)

    return ScoreResult(
        score=score,
        score_basis=raw.score_basis or "",
        comment=raw.comment or "",
        base_only=base_only,
    )


def contract_to_dict(contract) -> dict:
    """ScoringContract ORM 行 → score_one 用的 dict（merged_policy 等字段直取）。"""
    return {
        "assignment_type": contract.assignment_type,
        "severity": contract.severity,
        "base_score": contract.base_score,
        "topic_keywords": contract.topic_keywords or [],
        "merged_policy": contract.merged_policy,
        "dimension_overrides": contract.dimension_overrides or [],
    }


# 供 Step 5 planner 组装 record 时复用的 JSON 工具（避免各处重复 import json）
def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)

"""评分契约端点（FR-08/09/10，architecture §3.4/§3.5）。

- PUT  /api/contracts/{batch_id}：写/更新契约（表单 + 其他要求）→ 调 merge_contract
  生成 merged_policy + dimension_overrides 存库 → 返回完整契约供确认页展示（FR-09）；
- GET  /api/contracts/{batch_id}：读取契约（含 dimension_overrides 与确认门状态）；
- POST /api/contracts/{batch_id}/confirm：置 confirmed_by_teacher=true（FR-09 门；
  Step 5 的 POST /api/batches/{id}/start 将校验此门，未确认 403）。

注意：PUT 会调真 LLM（merge_contract）；前端确认页每次改配置重新 PUT 即可重算。
confirm 之后若再 PUT，视为契约变更 → confirmed 门重置为 False（防「确认后偷偷改契约」）。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.engine.llm.contract_merge import DEFAULT_BASE_SCORE, DEFAULT_SEVERITY, merge_contract
from app.errors import AppError
from app.models import ScoringContract
from app.repo import get_batch_or_404

router = APIRouter(prefix="/api/contracts", tags=["contracts"])

# 严厉度合法值（FR-08 三档）
_SEVERITIES = ("宽松", "适中", "严格")
# 作业性质合法值（FR-15 品类判定注册键）
_ASSIGNMENT_TYPES = ("报告类", "编程类")


class ContractFormIn(BaseModel):
    """契约表单入参：表单项 + 其他要求自由文本。"""

    assignment_type: str = Field(default="报告类", description="报告类/编程类")
    severity: str = Field(default=DEFAULT_SEVERITY, description="宽松/适中/严格")
    base_score: int = Field(default=DEFAULT_BASE_SCORE, ge=0, le=100, description="基础分 0-100")
    topic_keywords: list[str] = Field(default_factory=list, description="特征词（自动候选+人工增删）")
    extra_requirements: str = Field(default="", description="其他要求自由文本")


def _contract_to_dict(c: ScoringContract) -> dict:
    """契约行 → 响应 dict（确认页展示口径，FR-09）。"""
    return {
        "batch_id": c.batch_id,
        "assignment_type": c.assignment_type,
        "severity": c.severity,
        "base_score": c.base_score,
        "topic_keywords": c.topic_keywords or [],
        "extra_requirements": c.extra_requirements or "",
        "merged_policy": c.merged_policy or "",
        "dimension_overrides": c.dimension_overrides or [],
        "dimensions": c.dimensions or [],
        "confirmed_by_teacher": bool(c.confirmed_by_teacher),
    }


@router.put("/{batch_id}")
def put_contract(batch_id: int, form: ContractFormIn, db: Session = Depends(get_db)) -> dict:
    """编辑/更新契约：存表单 → LLM 合并 → 存 merged_policy/dimension_overrides。

    任何一次 PUT 都重置确认门（契约变更需重新确认，FR-09 门语义）。
    """
    get_batch_or_404(db, batch_id)

    # 参数校验：严厉度与作业性质枚举（base_score 由 pydantic ge/le 管）
    if form.severity not in _SEVERITIES:
        raise AppError("invalid_severity", f"严厉度仅支持 {'/'.join(_SEVERITIES)}", status_code=400)
    if form.assignment_type not in _ASSIGNMENT_TYPES:
        raise AppError("invalid_assignment_type", f"作业性质仅支持 {'/'.join(_ASSIGNMENT_TYPES)}", status_code=400)

    # 特征词清洗去重（保序）
    keywords = list(dict.fromkeys(kw.strip() for kw in form.topic_keywords if kw.strip()))

    # LLM 合并（可达性/输出异常向上抛 AppError，全局处理器统一序列化）
    merged = merge_contract(
        {
            "assignment_type": form.assignment_type,
            "severity": form.severity,
            "base_score": form.base_score,
            "topic_keywords": keywords,
            "extra_requirements": form.extra_requirements,
        },
        form.extra_requirements,
        batch_id=batch_id,  # P-029③：llm_calls 留痕归属批次
    )

    # 写/更新契约行（1 批次 1 契约，unique batch_id）
    contract = db.query(ScoringContract).filter(ScoringContract.batch_id == batch_id).first()
    if contract is None:
        contract = ScoringContract(batch_id=batch_id)
        db.add(contract)
    contract.assignment_type = form.assignment_type
    contract.severity = form.severity
    contract.base_score = form.base_score
    contract.topic_keywords = keywords
    contract.extra_requirements = form.extra_requirements or None
    contract.merged_policy = merged.merged_policy
    contract.dimension_overrides = [oc.model_dump() for oc in merged.dimension_overrides]
    contract.dimensions = [d.model_dump() for d in merged.dimensions]
    contract.confirmed_by_teacher = False  # 重置确认门
    db.commit()

    return {"ok": True, **_contract_to_dict(contract)}


@router.get("/{batch_id}")
def get_contract(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """读取契约（含 dimension_overrides）；从未配置过时返回未确认的默认契约。"""
    get_batch_or_404(db, batch_id)
    contract = db.query(ScoringContract).filter(ScoringContract.batch_id == batch_id).first()
    if contract is None:
        # 未配置：返回默认值占位（前端据此渲染表单初值），confirmed=false
        return {
            "ok": True,
            "batch_id": batch_id,
            "assignment_type": "报告类",
            "severity": DEFAULT_SEVERITY,
            "base_score": DEFAULT_BASE_SCORE,
            "topic_keywords": [],
            "extra_requirements": "",
            "merged_policy": "",
            "dimension_overrides": [],
            "dimensions": [],
            "confirmed_by_teacher": False,
        }
    return {"ok": True, **_contract_to_dict(contract)}


@router.post("/{batch_id}/confirm")
def confirm_contract(batch_id: int, db: Session = Depends(get_db)) -> dict:
    """二次确认门（FR-09）：置 confirmed_by_teacher=true。

    契约尚未配置（无 merged_policy）时不可确认——没有可确认的内容。
    """
    get_batch_or_404(db, batch_id)
    contract = db.query(ScoringContract).filter(ScoringContract.batch_id == batch_id).first()
    if contract is None or not (contract.merged_policy or "").strip():
        raise AppError("contract_not_ready", "契约尚未生成，请先保存契约配置", status_code=400)
    contract.confirmed_by_teacher = True
    db.commit()
    return {"ok": True, "batch_id": batch_id, "confirmed_by_teacher": True}

"""跨模块共享的状态与边界常量（architecture.md §5.2）。

纪律：
- 只放**跨模块共享**的枚举与边界值；单模块内自用的局部常量仍留原文件
  （防「常量垃圾场」）；
- 用 class 而非 Enum：项目大量 `== "running"` 直接比较、DB 里就是字符串，
  Enum 会引入 `.value` 转换噪声。类常量既提供单一名字（grep 可查），
  又与现有类型无缝。
"""
from __future__ import annotations


class BatchStatus:
    """批次状态机：pending → running → done / interrupted / failed（FR-13）。"""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    INTERRUPTED = "interrupted"
    FAILED = "failed"

    #: 合法状态全集（列表端点 ?status= 过滤的取值域）
    ALL = (PENDING, RUNNING, DONE, INTERRUPTED, FAILED)
    #: 可发起批改的状态（FR-13：interrupted 可重发；2026-11-19 用户拍板 done 加入
    #: ——重批语义：解析修复/契约调整后全量重跑，run_batch_plan 入口先清旧 Grade）；
    #: 失败批次与中断批次同语义：可重新发起，run_batch_plan 会重置进度与旧 Grade。
    STARTABLE = (PENDING, INTERRUPTED, DONE, FAILED)


class GradeStatus:
    """单生评分状态机（见 models.Grade 注释）。"""

    DONE = "done"
    FAILED = "failed"
    PENDING = "pending"

    ALL = (DONE, FAILED, PENDING)


#: 人工改分合法区间（FR-20 校验口径：0-100，越界 AppError 400）
SCORE_MIN, SCORE_MAX = 0, 100

#: 无显式基础分时的兜底分（评分引擎 base_score 默认值）
BASE_SCORE_DEFAULT = 60

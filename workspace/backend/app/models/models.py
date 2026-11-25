"""ORM 模型：十张表（SQLAlchemy 2.x DeclarativeBase，同步模式）。

要点（architecture §4）：
- 全表 utf8mb4；时间戳 server_default=func.now()（MySQL 5.7 兼容，不用函数默认值表达式）；
- Grade 唯一 = 批次×学生（通过 student_id UNIQUE 间接达成，Student 已挂 batch_id）；
- 人工改分不覆盖机器分：GradeRevision 只追加留痕；
- 文件路径入库、文件本体在磁盘 data/ 下。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """声明式基类。"""


class Batch(Base):
    """批改批次：一次作业批改的全生命周期。"""

    __tablename__ = "batches"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False, comment="批次名")
    # 状态机：pending → running → done / interrupted / failed
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending",
        comment="pending/running/done/interrupted/failed",
    )
    # 三材料路径（文件本体在 data/uploads/{batch_id}/ 下）
    assignment_file_path: Mapped[str | None] = mapped_column(String(255), comment="作业要求文件路径")
    submissions_zip_path: Mapped[str | None] = mapped_column(String(255), comment="提交包 zip 路径")
    roster_path: Mapped[str | None] = mapped_column(String(255), comment="花名册 xlsx 路径")

    # 雨课堂来源信息（v0.2.0 Step 1；manual 来源批次三列均为默认/空）
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="manual", server_default="manual",
        comment="批次来源：manual/yuketang",
    )
    yuketang_classroom_id: Mapped[int | None] = mapped_column(
        Integer, comment="雨课堂 classroom_id（yuketang 来源批次；防重复导入应用层判重）"
    )
    yuketang_exam_id: Mapped[int | None] = mapped_column(
        Integer, comment="雨课堂 exam_id（与 classroom_id 联合判重）"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), comment="创建时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), comment="更新时间"
    )


class Student(Base):
    """学生：从提交包解析出的名单（批次内唯一）。

    status 由对账服务（Step 2 reconcile）维护：
    - present  = 已交（提交 sid ∈ 花名册）；
    - missing  = 缺交（花名册 − 已交，FR-06 花名册为唯一基准）；
    - roster_only = 名单学生尚未参与对账（写入时的初始态）。
    """

    __tablename__ = "students"
    __table_args__ = (
        UniqueConstraint("batch_id", "sid", name="uq_student_batch_sid"),
        {"mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sid: Mapped[str] = mapped_column(String(32), nullable=False, comment="学号")
    name: Mapped[str] = mapped_column(String(64), nullable=False, comment="姓名")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="roster_only",
        server_default="roster_only",
        comment="roster_only/present/missing（对账状态，Step 2）",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # ORM 关系：Student ↔ Grade 1:1（grade.student_id 唯一约束）
    grade: Mapped["Grade | None"] = relationship(
        "Grade", back_populates="student", uselist=False
    )


class Submission(Base):
    """提交记录：每生解析出的作业文件（同生多份合并取正文最长，留痕 parse_note）。"""

    __tablename__ = "submissions"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_path: Mapped[str] = mapped_column(String(255), nullable=False, comment="落盘文件路径")
    ext: Mapped[str] = mapped_column(String(16), nullable=False, comment="扩展名 docx/pdf/md/txt")
    parse_note: Mapped[str | None] = mapped_column(String(255), comment="解析备注（编码修复/合并取舍等留痕）")
    text_len: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="正文长度")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Grade(Base):
    """评分：批次×学生唯一（student_id UNIQUE）；机器分与人工分并存。"""

    __tablename__ = "grades"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    student_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("students.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True,
    )
    machine_score: Mapped[int | None] = mapped_column(Integer, comment="机器分")
    final_score: Mapped[int | None] = mapped_column(Integer, comment="最终分（人工改分后取人工分）")
    score_basis: Mapped[str | None] = mapped_column(Text, comment="评分依据（LLM 输出）")
    comment: Mapped[str | None] = mapped_column(Text, comment="评语")
    base_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="是否仅给基础分（异常封顶）"
    )
    doc_status: Mapped[str | None] = mapped_column(String(32), comment="文档判定：正常/仅图片/内容极少…")
    abnormal_notes: Mapped[str | None] = mapped_column(Text, comment="异常标注列表（JSON 文本）")
    # 单生状态机：pending → running → done / failed（失败隔离，不阻断整批）
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending",
        comment="pending/running/done/failed",
    )
    error_message: Mapped[str | None] = mapped_column(Text, comment="失败原因（进复核清单）")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    # ORM 关系（仅对象图导航用，无库结构变化）：结果页/导出/统计都要经 Grade 取学生
    student: Mapped["Student"] = relationship(
        "Student", back_populates="grade", lazy="joined"
    )


class GradeRevision(Base):
    """改分留痕：追加式，不覆盖机器分（FR-20）。"""

    __tablename__ = "grade_revisions"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    grade_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("grades.id", ondelete="CASCADE"), nullable=False, index=True
    )
    old_machine_score: Mapped[int | None] = mapped_column(Integer, comment="原机器分")
    old_final: Mapped[int | None] = mapped_column(Integer, comment="改动前最终分")
    new_score: Mapped[int] = mapped_column(Integer, nullable=False, comment="人工新分")
    new_comment: Mapped[str | None] = mapped_column(Text, comment="人工新评语")
    revised_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    revised_by: Mapped[str] = mapped_column(String(64), nullable=False, default="teacher", comment="改动人")


class ScoringContract(Base):
    """评分契约：批前配置 + 二次确认门（FR-08~10）。"""

    __tablename__ = "scoring_contracts"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("batches.id", ondelete="CASCADE"),
        nullable=False, unique=True,  # 1 批次 1 契约
    )
    assignment_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="报告类", comment="报告类/编程类"
    )
    severity: Mapped[str] = mapped_column(
        String(8), nullable=False, default="适中", comment="宽松/适中/严格"
    )
    base_score: Mapped[int] = mapped_column(Integer, nullable=False, default=60, comment="基础分 0-100")
    topic_keywords: Mapped[list | None] = mapped_column(JSON, comment="特征词列表")
    extra_requirements: Mapped[str | None] = mapped_column(Text, comment="其他要求自由文本")
    merged_policy: Mapped[str | None] = mapped_column(Text, comment="合并后完整契约文本（LLM 可读）")
    dimension_overrides: Mapped[list | None] = mapped_column(JSON, comment="维度调整（FR-09 确认页）")
    dimensions: Mapped[list | None] = mapped_column(
        JSON, comment="结构化评分维度（名称/权重/要点，FR-09 确认页表格）"
    )
    confirmed_by_teacher: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, comment="二次确认门：未确认不可开批"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class Roster(Base):
    """花名册：一次上传一份，缺交对账唯一基准（FR-06）。"""

    __tablename__ = "rosters"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_path: Mapped[str] = mapped_column(String(255), nullable=False, comment="xlsx 落盘路径")
    total_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="名册人数")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RosterStudent(Base):
    """花名册学生行：名册内唯一。"""

    __tablename__ = "roster_students"
    __table_args__ = (
        UniqueConstraint("roster_id", "sid", name="uq_roster_student_sid"),
        {"mysql_charset": "utf8mb4"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    roster_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("rosters.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sid: Mapped[str] = mapped_column(String(32), nullable=False, comment="学号")
    name: Mapped[str] = mapped_column(String(64), nullable=False, comment="姓名")


class BatchStat(Base):
    """统计快照：批改完成后的学情指标 JSON（FR-23）。"""

    __tablename__ = "batch_stats"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("batches.id", ondelete="CASCADE"),
        nullable=False, unique=True,  # 1 批次 1 份最新快照
    )
    snapshot: Mapped[dict | None] = mapped_column(JSON, comment="指标快照 JSON")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class YuketangSession(Base):
    """雨课堂扫码会话：单行语义 = 当前连接（v0.2.0 Step 1）。

    凭证 bundle（v1：全量 cookie 含 httpOnly + Authorization 裸 JWT +
    user_id/auth_key/x_client）以 Fernet 密文落库（key=settings.ykt_cookie_key，
    空=每次启动临时密钥重启需重连）；明文只存在于扫码中转浏览器内存，
    接口响应与日志零回传（v0.2.0 architecture §2/§5/§7 真数据实测修正）。
    """

    __tablename__ = "yuketang_sessions"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cookie_encrypted: Mapped[str] = mapped_column(
        Text, nullable=False, comment="雨课堂凭证 bundle JSON（cookies+Authorization 等）的 Fernet 密文"
    )
    wx_user_id: Mapped[int | None] = mapped_column(
        Integer, comment="雨课堂 user_id（可空：扫码后未回查时为 None）"
    )
    connected_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), comment="最近一次扫码连接时间"
    )
    last_ok_at: Mapped[datetime | None] = mapped_column(
        DateTime, comment="最近一次业务接口成功时间（失效检测参考，60s 去抖刷新）"
    )


class LlmCall(Base):
    """LLM 调用留痕：请求摘要/耗时/token，供论文实验数据与复核。"""

    __tablename__ = "llm_calls"
    __table_args__ = {"mysql_charset": "utf8mb4"}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("batches.id", ondelete="SET NULL"), comment="所属批次（可空）"
    )
    function_name: Mapped[str] = mapped_column(String(64), nullable=False, comment="调用函数名")
    request_digest: Mapped[str | None] = mapped_column(Text, comment="请求摘要")
    response_digest: Mapped[str | None] = mapped_column(Text, comment="响应摘要")
    latency_ms: Mapped[int | None] = mapped_column(Integer, comment="耗时毫秒")
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

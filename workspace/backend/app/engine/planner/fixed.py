# -*- coding: utf-8 -*-
"""固定计划执行器（v0.1 planner.fixed，architecture §3.1 决策 D-13）。

管线（逐生串行，architecture §3.6）：
    parse_zip →（花名册对账独立于计划，由 services/reconciliation 承接）
    → 逐生：doc_status → repo_check → [有图: image_understand] → score_one → 写 Grade

职责边界：
- 纯函数式编排：工具与 LLM 函数经 PlanServices 注入（默认全真实现），测试可换 stub/trace；
- 文档判定用 doc_status 组合入口（assignment_type 从 ScoringContract 读，
  repo_check 模式显式枚举——报告类→'报告类'，编程类→'不联网'，坑 #20）；
- 封顶兜底在 scoring.score_one 内部（代码侧强制），本层不重复实现；
- 单生异常隔离（FR-12）：try/except 包住单生，失败写 Grade(status=failed, error_message)
  后继续下一生；批次级异常向上抛（grading_runner 线程把批次标 failed）；
- 进度计数写 BatchStat.snapshot JSON（done/total/current_sid/failures，FR-11 轮询数据源；
  Step 7 stats_report 批改完成后会以正式统计快照覆盖同一行——1 批次 1 份最新快照语义）；
- 重跑语义：计划入口先清本批旧 Grade 再全量重批（固定计划确定性可复现，
  FR-13 中断批次重新发起即全量重跑，v0.1 不做增量续跑）。

设计取舍（POST /{id}/parse 与本计划的关系）：
- parse_and_persist 是两处共用的「第 1 步」：独立端点先解析入库供对账联动；
  start 的固定计划内也会幂等重解析（upsert 同一 Student/Submission 行），未预 parse 也能直接 start。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.constants import BatchStatus, GradeStatus
from app.engine.llm.image_understand import understand_images
from app.engine.llm.scoring import contract_to_dict
from app.engine.llm.scoring import score_one as _score_one
from app.engine.tools import doc_status as doc_status_tool
from app.engine.tools import parse_zip as parse_zip_tool
from app.engine.tools import repo_check as repo_check_tool
from app.engine.tools.doc_status import is_capped, is_normal
from app.errors import AppError
from app.models import Batch, BatchStat, Grade, ScoringContract, Student, Submission
from app.services.reconciliation import persist_reconciliation
from app.services.storage import resolve_data_path

logger = logging.getLogger("grading.planner")

# 图片扩展名（复用 parse_zip 口径）
IMG_EXT = parse_zip_tool.IMG_EXT


def error_text(exc: Exception) -> str:
    """异常 → 复核清单用的错误文本：AppError 带 code 前缀；其余取类型名+消息（截 500 字）。"""
    if isinstance(exc, AppError):
        return f"{exc.code}: {exc.message}"
    return f"{type(exc).__name__}: {exc}"[:500]


@dataclass
class PlanServices:
    """计划依赖容器（architecture §3.1「签名即协议」的编排侧体现）。

    默认 = 真实工具实现；测试可注入 stub 或 trace：
    - trace 传 list 时，执行器把每步调用以 {"step": .., "sid": ..} 追加进去，
      作为 L3 轨迹级断言的数据源（调用序列 / 失败隔离 / 进度推进，testing-strategy §1）；
    - LLM 函数（understand_images/score_one）底层 call_llm 可 monkeypatch 打桩，
      真实 score_one 的封顶兜底逻辑照常执行。
    """

    parse_zip: Callable = parse_zip_tool.parse_zip
    doc_status: Callable = doc_status_tool.doc_status
    repo_check: Callable = repo_check_tool.repo_check
    understand_images: Callable = understand_images
    score_one: Callable = _score_one
    trace: list | None = None  # 轨迹日志；None = 不记录


def _step(services: PlanServices, step: str, **payload) -> None:
    """轨迹记录（trace=None 时不记录）。"""
    if services.trace is not None:
        services.trace.append({"step": step, **payload})


def _repo_mode(assignment_type: str) -> str:
    """doc_status/repo_check 的核查模式（坑 #20 显式枚举，禁布尔）：
    报告类不做仓库维度核查；编程类 v0.1 不联网（URL 存在即计「报告+仓库(未核验)」）。
    """
    return "报告类" if assignment_type == "报告类" else "不联网"


def _primary_basename(rec) -> str:
    """合并记录的主文件 basename（ext 与主扩展名一致者优先；Submission.file_path 用）。"""
    names = [n.strip() for n in (rec.file or "").split("|") if n.strip()]
    for n in names:
        if os.path.splitext(n)[1].lower() == (rec.ext or "").lower():
            return n
    return names[0] if names else (rec.file or "unknown")


def _image_paths(rec, work_dir: Path) -> list[str]:
    """从合并记录的 file 字段（' | ' 连接的 basename 列表）筛出落盘图片路径（有图才调 vision）。"""
    names = [n.strip() for n in (rec.file or "").split("|") if n.strip()]
    paths = []
    for n in names:
        if os.path.splitext(n)[1].lower() in IMG_EXT:
            p = work_dir / n
            if p.is_file():
                paths.append(str(p))
    return paths


def _record_to_dict(rec) -> dict:
    """SubmissionRecord → score/doc_status 用的 dict（text 取 text_head，prompt 有界）。

    text_len 取**记录全文原始长度**（rec.text_len，含 URL/HTML 噪声），不是 text_head 截断后
    的长度——v0.1.1 判定细分（有报告·无仓库地址）以原始篇幅为阈值口径（architecture §1），
    截断会给 >6000 字的报告错判档位（且与 length_tier 的既定口径不一致）。

    P-029：新增 text_full 键 = 解析全文（rec.text），供评分摘要 _summarize_run_signals
    优先取用（评分模型看全貌）；text 保持 text_head 口径不动——判定层
    （doc_status/length_tier，D-2026-11-20-20 的既定口径）继续用 text。
    """
    text = rec.text_head or rec.text
    return {
        "sid": rec.sid,
        "name": rec.name,
        "file": rec.file,
        "ext": rec.ext,
        "parse_note": rec.parse_note,
        "text": text,
        "text_full": rec.text or "",
        "text_len": int(rec.text_len or len(text)),
        "urls": list(rec.urls or []),
        "url": rec.url,
        "homepages": list(rec.homepages or []),
        "homepage": rec.homepage,
        "run_mentions": dict(rec.run_mentions or {}),
    }


def _get_or_create_student(db: Session, batch_id: int, sid: str, name: str) -> Student:
    """取/建学生行（P-021 并发兜底）：同一 (batch_id, sid) 被其他写者抢先插入时复用。

    - 正常路径：不存在则 INSERT（flush 拿 id 供 Submission 挂靠）；
    - 并发路径：INSERT 撞唯一键 uq_student_batch_sid → 回滚到保存点（不污染本轮
      已写入的其他学生/提交），再以「当前读」取并发写者刚提交的行继续；
    - 仅捕获 IntegrityError，且只在该键确实存在时复用；其余异常原样上抛
      （批次级失败语义不变）。
    """
    student = (
        db.query(Student)
        .filter(Student.batch_id == batch_id, Student.sid == sid)
        .first()
    )
    if student is not None:
        return student

    student = Student(batch_id=batch_id, sid=sid, name=name)
    try:
        with db.begin_nested():
            db.add(student)
            db.flush()
        return student
    except IntegrityError:
        # 保存点已回滚（student 退化为 transient）；重新取并发写者已提交的行。
        # FOR UPDATE = 当前读：MySQL REPEATABLE READ 下普通 SELECT 仍看事务快照，
        # 读不到并发提交的新行；SQLite 不支持该子句时由方言忽略。
        student = (
            db.query(Student)
            .filter(Student.batch_id == batch_id, Student.sid == sid)
            .with_for_update()
            .first()
        )
        if student is None:
            raise  # 不是「同键并发插入」→ 保持原异常上抛
        logger.info("批次 %s 学生 %s 并发插入冲突，复用已有行", batch_id, sid)
        return student


# ---------- 第 1 步：parse_zip 入库（独立端点与计划共用） ----------
def parse_and_persist(batch: Batch, db: Session, services: PlanServices | None = None) -> dict:
    """parse_zip → Student/Submission 幂等入库（对账联动与批改计划的共用前置）。

    - sid 命中的记录 upsert：Student 按 (batch_id, sid)、Submission 每生 1 行
      （file_path 指向解压产物 data/uploads/{batch_id}/_extracted/，与 zip 落盘位置同源）；
    - 未命中学号的记录（sid=''，名单外/无法识别）不入库——无法挂 Grade，计入 skipped
      （FR-07 名单外口径由对账的 extra 组承接「有 sid 但不在名册」的提交）；
    - 已有花名册学生行的姓名不覆盖（对账写入的真名优先于文件名派生名）；
    - 解析 commit 成功后自动触发对账（persist_reconciliation）刷新 Student.status=
      present/missing/extra（对账自动挂载：统计页/对账页不再依赖老师手动触发）；
      对账失败不阻断解析主流程——花名册未上传时 roster_not_found 是常态，
      其余异常 logger.warning 留痕后跳过，Student.status 保持入库时的值。
    - 返回 {"parsed", "students", "skipped", "records": sid → SubmissionRecord}。
    """
    services = services or PlanServices()
    zip_abs = resolve_data_path(batch.submissions_zip_path)
    work_dir = Path(zip_abs).parent / "_extracted"
    # v0.1.1 中间产物清理：每次 parse 前清空本批解压产物，从干净目录重建。
    # - 动机：重批时提交包可能已更换（学生换文件、图片变少），旧产物不清会永久
    #   残留、每轮只增不减（批次 26 实测 91 文件 / 25MB，含历史 docx media 落盘）。
    # - 失败语义取舍：zip 损坏导致 parse 失败时，旧解压产物也已被清掉——这是
    #   可接受且正确的：旧产物对应旧提交包，zip 都坏了本就该判失败（批次会标
    #   failed），不存在「新解析失败还能继续用旧文件下载」的合理预期。
    # - 清理面：只删 uploads/{batch_id}/ 下的 _extracted/ 子目录，绝不碰同目录
    #   三材料原件（assignment.* / submissions.zip / roster.xlsx）。
    # parse_zip 内部自行 makedirs 重建 work_dir，删除后无需手动建目录。
    shutil.rmtree(work_dir, ignore_errors=True)
    records = services.parse_zip(str(zip_abs), work_dir=str(work_dir))

    students = 0
    skipped = 0
    by_sid: dict[str, Any] = {}
    for rec in records:
        if not rec.sid:
            skipped += 1
            continue
        by_sid[rec.sid] = rec
        student = _get_or_create_student(db, batch.id, rec.sid, rec.name)
        rel_path = f"uploads/{batch.id}/_extracted/{_primary_basename(rec)}"
        sub = db.query(Submission).filter(Submission.student_id == student.id).first()
        if sub is None:
            db.add(
                Submission(
                    student_id=student.id,
                    file_path=rel_path,
                    ext=rec.ext,
                    parse_note=(rec.parse_note or "")[:255] or None,
                    text_len=rec.text_len,
                )
            )
        else:
            sub.file_path = rel_path
            sub.ext = rec.ext
            sub.parse_note = (rec.parse_note or "")[:255] or None
            sub.text_len = rec.text_len
        students += 1
    db.commit()

    # —— 解析 commit 后独立触发对账（自动挂载，幂等）——
    # 事务边界：persist_reconciliation 内部自带 commit，必须放在 parse commit
    # 之后独立调用，避免半截事务缠绕；失败（花名册未上传的 roster_not_found
    # 是常态路径，其他如 xlsx 缺列 400）只留痕不阻断解析——Student.status
    # 保持入库值，老师上传花名册后下次解析/手动对账仍会刷新。
    try:
        persist_reconciliation(db, batch.id)
    except Exception as exc:  # noqa: BLE001  对账失败不阻断解析主流程
        logger.warning(
            "批次 %s 解析后自动对账跳过：%s", batch.id, error_text(exc)
        )

    return {"parsed": len(records), "students": students, "skipped": skipped, "records": by_sid}


# ---------- 进度快照（FR-11 轮询数据源） ----------
def _load_progress(db: Session, batch_id: int) -> dict:
    """读当前进度快照（无行给默认结构）。"""
    stat = db.query(BatchStat).filter(BatchStat.batch_id == batch_id).first()
    snap = dict(stat.snapshot or {}) if stat is not None else {}
    snap.setdefault("done", 0)
    snap.setdefault("total", 0)
    snap.setdefault("current_sid", None)
    snap.setdefault("failures", [])
    return snap


def _write_progress(db: Session, batch_id: int, progress: dict) -> None:
    """进度快照 upsert（BatchStat 1 批次 1 行；JSON 深拷贝写入保证变更检测触发 UPDATE）。"""
    stat = db.query(BatchStat).filter(BatchStat.batch_id == batch_id).first()
    if stat is None:
        stat = BatchStat(batch_id=batch_id)
        db.add(stat)
    stat.snapshot = json.loads(json.dumps(progress, ensure_ascii=False))


def _reset_grades_and_progress(db: Session, batch: Batch) -> None:
    """开批重置：清本批旧 Grade（全量重批语义）+ 进度清零。"""
    sub = select(Student.id).where(Student.batch_id == batch.id)
    db.query(Grade).filter(Grade.student_id.in_(sub)).delete(synchronize_session=False)
    _write_progress(db, batch.id, {"done": 0, "total": 0, "current_sid": None, "failures": []})


# ---------- 单生 Grade 写入 ----------
def _abnormal_notes(rec_dict: dict, status_raw: str | None, normal: bool) -> str | None:
    """异常标注 JSON 列表：文档判定（非正常态）+ 解析备注（留痕线索）。"""
    notes: list[str] = []
    if not normal and status_raw:
        notes.append(f"文档判定:{status_raw}")
    if rec_dict.get("parse_note"):
        notes.append(f"解析备注:{rec_dict['parse_note']}")
    return json.dumps(notes, ensure_ascii=False) if notes else None


def _upsert_grade(db: Session, student: Student) -> Grade:
    """取/建该生 Grade 行（student_id 唯一）。"""
    grade = db.query(Grade).filter(Grade.student_id == student.id).first()
    if grade is None:
        grade = Grade(student_id=student.id)
        db.add(grade)
    return grade


def _write_grade_done(db: Session, student: Student, rec_dict: dict,
                      status_raw: str | None, normal: bool, result) -> None:
    """成功写 Grade：机器分 / 最终分=机器分 / 依据 / 评语 / 封顶标记 / 判定 / 异常标注。"""
    grade = _upsert_grade(db, student)
    grade.machine_score = int(result.score)
    grade.final_score = int(result.score)  # 机器分即最终分；人工改分走 GradeRevision（Step 6）
    grade.score_basis = result.score_basis or None
    grade.comment = result.comment or None
    grade.base_only = bool(result.base_only)
    grade.doc_status = status_raw
    grade.abnormal_notes = _abnormal_notes(rec_dict, status_raw, normal)
    grade.status = GradeStatus.DONE
    grade.error_message = None


def _write_grade_failed(db: Session, student: Student, status_raw: str | None, message: str) -> None:
    """失败写 Grade（FR-12）：status=failed + error_message 进复核清单；分数留空。"""
    grade = _upsert_grade(db, student)
    grade.machine_score = None
    grade.final_score = None
    grade.score_basis = None
    grade.comment = None
    grade.base_only = False
    grade.doc_status = status_raw  # 失败前已判定的文档情况保留（复核线索）
    grade.abnormal_notes = None
    grade.status = GradeStatus.FAILED
    grade.error_message = message


def mark_batch_failed(db: Session, batch_id: int, error: str) -> None:
    """批次级失败兜底（线程包装调用）：Batch.status=failed + 快照记 error。"""
    batch = db.get(Batch, batch_id)
    if batch is None:
        return
    batch.status = BatchStatus.FAILED
    progress = _load_progress(db, batch_id)
    progress["error"] = error
    progress["current_sid"] = None
    _write_progress(db, batch_id, progress)
    db.commit()


# ---------- 主入口 ----------
def run_batch_plan(batch_id: int, db: Session, services: PlanServices | None = None) -> None:
    """固定计划执行主入口（FR-11/12）。

    顺序：parse_zip → 逐生（doc_status → repo_check → [有图: image_understand] →
    score_one → 写 Grade）；进度实时写 BatchStat.snapshot；全部结束 Batch.status=done。

    单生 try/except 隔离（FR-12）：任何一步异常 → 该生 Grade(status=failed, error_message)
    → 继续下一生；批次级异常（zip 缺失/契约门未过等）向上抛，由线程包装标 failed。
    """
    services = services or PlanServices()

    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)
    if not batch.submissions_zip_path:
        raise AppError("materials_missing", "批次缺少学生提交包，无法批改", status_code=400)

    contract = db.query(ScoringContract).filter(ScoringContract.batch_id == batch_id).first()
    if contract is None or not contract.confirmed_by_teacher:
        raise AppError(
            "contract_not_confirmed",
            "评分契约未经老师二次确认，不能开始批改",
            status_code=403,
        )

    batch.status = BatchStatus.RUNNING
    _reset_grades_and_progress(db, batch)
    db.commit()

    # —— 第 1 步：parse_zip（幂等入库；预解析端点与本计划共用同一函数）——
    _step(services, "parse_zip", batch_id=batch.id)
    parsed = parse_and_persist(batch, db, services)
    records: dict[str, Any] = parsed["records"]
    total = len(records)

    progress = {"done": 0, "total": total, "current_sid": None, "failures": []}
    _write_progress(db, batch_id, progress)
    _step(services, "progress", done=0, total=total)
    db.commit()

    # —— 契约派生参数（assignment_type 从 ScoringContract 读，FR-15）——
    contract_dict = contract_to_dict(contract)
    assignment_type = contract.assignment_type or "报告类"
    mode = _repo_mode(assignment_type)
    topic_kws = list(contract.topic_keywords or [])
    context_text = (contract.merged_policy or "")[:200] or "、".join(topic_kws) or "本次作业"
    work_dir = Path(resolve_data_path(batch.submissions_zip_path)).parent / "_extracted"

    students_by_sid = {
        s.sid: s for s in db.query(Student).filter(Student.batch_id == batch_id).all()
    }

    # —— 逐生执行（sid 排序 = 确定性顺序）——
    for sid in sorted(records):
        rec = records[sid]
        # 学生开批：进度 current_sid 先行落库（前端轮询可见「正在批改谁」）
        progress["current_sid"] = sid
        _write_progress(db, batch_id, progress)
        db.commit()

        student = students_by_sid.get(sid)
        status_raw: str | None = None
        grade_status = GradeStatus.FAILED
        base_only = None
        score = None
        try:
            if student is None:
                raise AppError("student_missing", f"学生 {sid} 未入库，无法评分", status_code=500)
            rec_dict = _record_to_dict(rec)

            # 步骤 2：文档情况判定（组合入口；assignment_type 决定品类追加判定）
            _step(services, "doc_status", sid=sid)
            status_raw = services.doc_status(rec_dict, rec_dict["text"], assignment_type, mode, topic_kws)
            normal = is_normal(status_raw, mode)
            capped = is_capped(status_raw, mode)   # v0.1.1：封顶态与判定态解耦（FR-V011-02）

            # 步骤 3：仓库核查（结果 v0.1 供留痕/后续扩展；判定语义已由 doc_status 承接）
            _step(services, "repo_check", sid=sid)
            services.repo_check(list(rec_dict.get("urls") or []), mode)

            # 步骤 4（条件）：有图才调 vision 读图（batch_id 串给 llm_calls 留痕，P-029③）
            image_desc = ""
            image_paths = _image_paths(rec, work_dir)
            if image_paths:
                _step(services, "image_understand", sid=sid, n_images=len(image_paths))
                image_desc = services.understand_images(image_paths, context_text, batch_id=batch_id)

            # 步骤 4b（条件，v0.1.1 FR-V011-01）：图片里的仓库地址回灌 + 重判一次
            # 严格条件（缺一不可），否则既有轨迹断言破（test_planner 按步名精确等值）：
            #   ① image_desc 非空；② 正文当前没有任何 URL（rec_dict['urls'] 为空）
            #   ③ 从 image_desc 命中 gitee/github 仓库地址（回灌出了正文没有的新 URL）
            # 满足才补进 urls/url，并重判 doc_status（_step 记 doc_status(rejudge=True)）。
            if image_desc and not rec_dict.get("urls"):
                img_repos, img_homes = parse_zip_tool.classify_urls(
                    mm.group(0) for mm in parse_zip_tool.URL_RE.finditer(image_desc)
                )
                if img_repos or img_homes:
                    if img_repos:
                        rec_dict["urls"] = list(img_repos)
                        rec_dict["url"] = img_repos[0]
                    if img_homes:
                        rec_dict["homepages"] = list(img_homes)
                        rec_dict["homepage"] = img_homes[0]
                    _step(services, "doc_status", sid=sid, rejudge=True)
                    status_raw = services.doc_status(
                        rec_dict, rec_dict["text"], assignment_type, mode, topic_kws
                    )
                    normal = is_normal(status_raw, mode)
                    capped = is_capped(status_raw, mode)

            # 步骤 5：评分（正常态传 'normal'，异常态传判定原文；封顶由 capped 显式决定）
            _step(services, "score_one", sid=sid)
            status_arg = "normal" if normal else status_raw
            result = services.score_one(
                contract_dict, rec_dict, status_arg, image_desc, capped, batch_id=batch_id
            )

            # 步骤 6：写 Grade（机器分/最终分/依据/评语/封顶/判定/异常标注）
            _write_grade_done(db, student, rec_dict, status_raw, normal, result)
            grade_status = GradeStatus.DONE
            base_only = bool(result.base_only)
            score = int(result.score)
        except Exception as exc:  # noqa: BLE001  单生异常隔离（FR-12）：留痕后继续下一生
            db.rollback()  # 丢弃该生可能的半截写入，会话回到干净状态
            message = error_text(exc)
            logger.warning("批次 %s 学生 %s 批改失败：%s", batch_id, sid, message)
            student = (
                db.query(Student)
                .filter(Student.batch_id == batch_id, Student.sid == sid)
                .first()
            )
            if student is not None:
                _write_grade_failed(db, student, status_raw, message)
            progress["failures"].append({"sid": sid, "error": message})
            grade_status = GradeStatus.FAILED

        # 该生收尾：done+1 / 清 current_sid / 轨迹 / 落库
        progress["done"] = int(progress["done"]) + 1
        progress["current_sid"] = None
        _write_progress(db, batch_id, progress)
        _step(services, "grade", sid=sid, grade_status=grade_status, base_only=base_only, score=score)
        _step(services, "progress", done=progress["done"], total=total)
        db.commit()

    batch.status = BatchStatus.DONE
    db.commit()
    _step(services, "batch_done", batch_id=batch.id)

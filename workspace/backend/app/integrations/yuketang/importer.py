# -*- coding: utf-8 -*-
"""雨课堂导入管线（v0.2.0 Step 4，architecture §4）：三材料后台生成 → 复用既有 parse。

与 grading_runner.py:42-62 同款线程模式：模块级 _IMPORTS + _LOCK、daemon 线程、
独立 SessionLocal、异常兜底 mark_batch_failed、finally 清理注册。

管线（后台线程内串行）：
    subj_problem_list → assignment.docx（考题 HTML 纯文本化）
    page_students     → roster.xlsx（全班名单，缺交 = 并差由既有对账标出）
    subj_user_list ×题 → correction → 附件流式下载 → submissions.zip（临时名原子 rename）
      （无附件而答卷文本非空 → 纯文字 docx 兜底进 zip，P-036：纯文字提交不再漏抓）
    → 写回 Batch 三字段 + Roster 行（uploads.py:52-79 同款绑定）
    → parse_and_persist（同线程独立 Session，本体零改动）→ 批次回 pending

进度：BatchStat.snapshot（复用 fixed._write_progress）——下载阶段
{"phase": "importing", "imported": x, "total": N, "detail": 当前学生名}；
parse 完成转既有 done/total/current_sid/failures 形态（GET /progress 同款读法）。

防重复：同 (yuketang_classroom_id, yuketang_exam_id) 既有批次且状态非 failed →
409 yuketang_import_exists；failed 批次不挡重试（P-021 自救语义，老失败批次留老师删）；
进程内另有 _IMPORTS 存活门（409 yuketang_import_running，全局限一并发——克制策略串行下载）。

已知限制（记 CHANGELOG 已知问题口径）：服务重启时导入线程随进程死亡，
批次被 recover_interrupted 标 interrupted（非 failed）→ 同考试重导会被防重复门挡，
自救路径 = 删除该批次后重新导入（批次删除端点既有能力）。
"""
from __future__ import annotations

import html as html_mod
import logging
import os
import re
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from app.constants import BatchStatus
from app.db import SessionLocal
from app.engine.planner.fixed import (
    _load_progress,
    _write_progress,
    error_text,
    mark_batch_failed,
    parse_and_persist as _parse_and_persist,
)
from app.errors import AppError
from app.integrations.yuketang import api as ykt_api
from app.integrations.yuketang import client as ykt_client_mod
from app.integrations.yuketang.client import YuketangClient
from app.models import Batch, Roster
from app.repo import get_batch_or_404
from app.services.storage import _FIXED_BASENAME, batch_upload_dir

logger = logging.getLogger("grading.importer")

# 进程内运行中的导入（batch_id → Thread）：防并发双开；重启后自然清空
_IMPORTS: dict[int, threading.Thread] = {}
_LOCK = threading.Lock()

# 附件单请求超时（get_json 的 15s 是元数据小请求；附件体积大，放宽）
_DOWNLOAD_TIMEOUT_SECONDS = 60.0

# 批次名长度上限（batches.name String(128)）
_BATCH_NAME_MAX = 128


class ImportRequest(BaseModel):
    """POST /api/yuketang/import 请求体。"""

    classroom_id: int
    exam_id: int


@dataclass
class ImportServices:
    """导入依赖容器（签名即协议，PlanServices 同款）：默认全真实现，测试可注入 fake。

    download：附件流式下载器 (client, url) -> bytes 迭代器——默认实现复用
    YuketangClient 内部 httpx 会话（同 Cookie；红线不改 client.py，故经其
    内部 _http 实例，与 get_json 同款会话）；测试注入假下载器。
    """

    courses_list: Callable = ykt_api.courses_list
    teach_log: Callable = ykt_api.teach_log
    subj_problem_list: Callable = ykt_api.subj_problem_list
    subj_user_list: Callable = ykt_api.subj_user_list
    correction: Callable = ykt_api.correction
    page_students: Callable = ykt_api.page_students
    download: Callable = None  # dataclass 字段先占位，__post_init__ 补默认（见下）
    parse_and_persist: Callable = _parse_and_persist
    trace: list | None = None  # 轨迹日志；None = 不记录

    def __post_init__(self) -> None:
        if self.download is None:
            self.download = _download_stream


def _step(services: ImportServices, step: str, **payload) -> None:
    """轨迹记录（trace=None 时不记录；test_planner 按步名等值断言同款）。"""
    if services.trace is not None:
        services.trace.append({"step": step, **payload})


# ======================================================================
# 附件流式下载（默认实现）
# ======================================================================

def _download_stream(client, url: str) -> Iterator[bytes]:
    """附件流式下载（默认实现）：client.get_json 同款 httpx 会话 + 0.3s 串行间隔。

    - 复用 YuketangClient 内部 httpx.Client（同 Cookie 同会话，红线不改 client.py）；
    - 附件地址常见 302 到带签名的下载/CDN 地址 → 下载请求显式跟随重定向
      （登录失效检测面向业务接口的跳登录页，不适用于附件跳转，按非 2xx 判失败）；
    - 传输层异常统一收敛为 AppError("yuketang_download_failed", 502)，不自动重试
      （克制策略，失败交导入界面手动重发）。
    """
    time.sleep(ykt_client_mod.REQUEST_INTERVAL_SECONDS)
    try:
        with client._http.stream(  # noqa: SLF001  既有 client 不改，同会话借道
            "GET", url, follow_redirects=True, timeout=_DOWNLOAD_TIMEOUT_SECONDS,
        ) as resp:
            if resp.status_code >= 400:
                raise AppError(
                    "yuketang_download_failed",
                    f"附件下载失败 HTTP {resp.status_code}",
                    status_code=502,
                )
            yield from resp.iter_bytes()
    except httpx.HTTPError as exc:
        raise AppError(
            "yuketang_download_failed",
            f"附件下载失败: {type(exc).__name__}",
            status_code=502,
        ) from exc


# ======================================================================
# 材料 1：assignment.docx（考题 HTML → 纯文本 docx）
# ======================================================================

# 块级边界 → 换行（<br> 自闭合变体 + 常见块级闭标签）
_BLOCK_BREAK_RE = re.compile(r"(?i)<br\s*/?>|</p\s*>|</div\s*>|</li\s*>|</tr\s*>|</h[1-6]\s*>")
# 其余一切标签剥除（<a href> 自然只留链接文本）
_ANY_TAG_RE = re.compile(r"<[^>]+>")


def html_to_text(html: str) -> str:
    """考题 HTML → 纯文本：剥标签保换行（<p>/<br> 等块边界→换行；<a> 保留链接文本）。

    - HTML 实体（&amp;/&nbsp; 等）反转义，全角不间断空格归一为普通空格；
    - 空行丢弃（div/p 嵌套产生的连续边界不堆叠空行）。
    """
    if not html:
        return ""
    text = _BLOCK_BREAK_RE.sub("\n", html)
    text = _ANY_TAG_RE.sub("", text)
    text = html_mod.unescape(text).replace("\xa0", " ")
    lines = [ln.strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _add_html_text(doc, html: str) -> None:
    """HTML → 纯文本 → docx 段落（一行一段）——考题 assignment 与纯文字答卷共用。

    纯文本化统一走 html_to_text（块边界→换行、实体反转义、空行丢弃），
    两处共用本函数防止重复实现分叉（P-036）。
    """
    for line in html_to_text(html or "").splitlines():
        doc.add_paragraph(line)


def build_assignment_docx(problems: list, dir_path: Path) -> Path:
    """subj_problem_list 各题 content.Body → assignment.docx（多题按序合并）。

    题间加「——第 N 题——」分隔；python-docx 生成（既有依赖）；原子写
    （.tmp → rename，storage.save_upload 同款：Windows 目标存在先删）。
    """
    from docx import Document

    doc = Document()
    for idx, problem in enumerate(problems, 1):
        doc.add_paragraph(f"——第 {idx} 题——")
        _add_html_text(doc, problem.content.Body or "")

    final = dir_path / f"{_FIXED_BASENAME['assignment']}.docx"
    tmp = dir_path / f"{_FIXED_BASENAME['assignment']}.docx.tmp"
    doc.save(tmp)
    _atomic_replace(tmp, final)
    return final


# ======================================================================
# 材料 2：roster.xlsx（全班名单，缺交并差基准）
# ======================================================================

def build_roster_xlsx(members: list, dir_path: Path) -> Path:
    """page_students 全量 → roster.xlsx，列 = 学号/姓名/行政班。

    表头中文名按 engine/tools/roster.py 的解析约定（前 5 行内找含
    「学号」「姓名」的表头行）——行政班为附加列不影响其两列定位；
    无学号行跳过（parse_roster 遇空学号数据行会整批报错）。
    """
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "花名册"
    ws.append(["学号", "姓名", "行政班"])
    n_rows = 0
    for m in members:
        sid = (m.school_number or "").strip()
        if not sid:
            continue
        ws.append([sid, (m.name or "").strip(), (m.tradition_class_name or "").strip()])
        n_rows += 1
    if n_rows == 0:
        raise AppError(
            "yuketang_roster_empty", "雨课堂班级名单为空或无有效学号，无法生成花名册", status_code=400
        )

    final = dir_path / f"{_FIXED_BASENAME['roster']}.xlsx"
    tmp = dir_path / f"{_FIXED_BASENAME['roster']}.xlsx.tmp"
    wb.save(tmp)
    _atomic_replace(tmp, final)
    return final


# ======================================================================
# 材料 3：submissions.zip（逐生逐附件流式下载）
# ======================================================================

# 附件原名清洗：路径分隔符与 Windows 非法字符 → _（zip 条目名要能被 extract_top 落盘）
_UNSAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]')


def _sanitize_filename(name: str) -> str:
    return _UNSAFE_NAME_RE.sub("_", name or "").strip() or "file"


def _submission_arcname(user, original: str, used_names: set[str]) -> str:
    """zip 内条目名：学号-姓名@提交时间#原名.ext（homework-statistics 同款命名约定）。

    提交时间空格→-、冒号→-；zip 内重名兜底（同生跨题同名附件/多题纯文字答卷）
    在扩展名前追加 (重复n)，学号-姓名前缀不动（parse_zip 的 DEFAULT_ID_RE 照常命中）。
    """
    ts = re.sub(r"\s+", "-", user.submit_time or "").replace(":", "-")
    original = _sanitize_filename(original)
    name = f"{user.number}-{user.name}@{ts}#{original}"
    if name in used_names:
        stem, ext = os.path.splitext(name)
        n = 2
        while f"{stem}(重复{n}){ext}" in used_names:
            n += 1
        name = f"{stem}(重复{n}){ext}"
    used_names.add(name)
    return name


def _text_answer_docx_bytes(html: str) -> bytes:
    """纯文字答卷 → docx 字节（zip 条目用；python-docx 内存生成，零落盘）。

    段落化与 assignment 同款（_add_html_text 共享）；parse_zip 的 .docx 分支
    （python-docx 真解析）可直接读回。
    """
    import io

    from docx import Document

    doc = Document()
    _add_html_text(doc, html)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _collect_submission_entries(services: ImportServices, client, classroom_id: int, exam_id: int,
                                problems: list) -> tuple[list, list]:
    """全部主观题 × 提交名单 →（去重用户有序列表, (用户行, problem_id) 提交条目）。

    subj_user_list 的分页全量由 api 层聚合；多题试卷逐题循环（architecture §6：
    多题 = 多 problem_id 循环，一期支持）。
    """
    users: dict[int, object] = {}
    entries: list[tuple[object, int]] = []
    for problem in problems:
        pid = problem.content.ProblemID
        for u in services.subj_user_list(client, classroom_id, exam_id, pid):
            users.setdefault(u.user_id, u)
            entries.append((u, pid))
    return list(users.values()), entries


def _write_submission_files(services: ImportServices, client, zf: zipfile.ZipFile, user,
                            detail, assignment_name: str, used_names: set[str]) -> int:
    """单生单题 correction → zip 条目：附件优先逐份下载；无附件而答卷文本非空 →
    纯文字 docx 兜底（P-036：纯文字提交学生此前被漏抓、被并差错标「缺交」）。

    条目名沿用附件同款约定 `学号-姓名@提交时间#原名`，纯文字的原名取
    `学号-姓名-{作业名}.docx`（作业名 = 考试标题，对齐学生真实命名习惯），
    保证 parse_zip 按 学号-姓名 前缀照常命中。返回写入条目数。
    """
    n = 0
    for att in detail.attachments:
        if not att.fileUrl:
            continue
        arcname = _submission_arcname(user, att.fileName or f"file{att.fileID or ''}", used_names)
        _step(services, "download", sid=user.number, file=arcname)
        with zf.open(arcname, "w") as out:
            for chunk in services.download(client, att.fileUrl):
                out.write(chunk)
        n += 1
    if n == 0 and html_to_text(detail.content or ""):
        arcname = _submission_arcname(
            user, f"{user.number}-{user.name}-{assignment_name}.docx", used_names
        )
        _step(services, "text_answer", sid=user.number, file=arcname)
        zf.writestr(arcname, _text_answer_docx_bytes(detail.content or ""))
        n += 1
    return n


def _download_all_into_zip(services: ImportServices, client, db: Session, batch_id: int,
                           classroom_id: int, exam_id: int, users: list, entries: list,
                           zip_tmp: Path, assignment_name: str) -> int:
    """逐生逐附件流式下载进 zip（临时名；成功后由调用方原子 rename，中途死线程不留半包）。

    - 进度按学生粒度推进：处理前写 {phase: importing, imported: i, detail: 学生名}，
      完成后 imported+1、detail 清空（前端轮询可见「正在导入谁」）；
    - 未提交（无提交时间）/无学号的学生跳过——缺交由 roster × zip 的名单并差体现；
    - 每生逐题 correction：附件全下载；无附件而答卷文本非空 → 纯文字 docx 兜底（P-036）；
      两者都空 → 该题不入 zip（真缺交）。
    返回写入的条目数（附件 + 纯文字 docx）。
    """
    pids_by_user: dict[int, list[int]] = {}
    for u, pid in entries:
        pids_by_user.setdefault(u.user_id, []).append(pid)

    total = len(users)
    used_names: set[str] = set()
    file_count = 0
    with zipfile.ZipFile(zip_tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, user in enumerate(users):
            _write_progress(db, batch_id, {
                "phase": "importing", "imported": i, "total": total, "detail": user.name,
            })
            db.commit()

            if user.submit_time and user.number:
                for pid in pids_by_user.get(user.user_id, []):
                    detail = services.correction(
                        client, classroom_id, exam_id, user_id=user.user_id, problem_id=pid
                    )
                    file_count += _write_submission_files(
                        services, client, zf, user, detail, assignment_name, used_names
                    )
            # 未提交/无学号的学生跳过下载，但计数照常推进（缺交由名单并差体现）

            _write_progress(db, batch_id, {
                "phase": "importing", "imported": i + 1, "total": total, "detail": None,
            })
            db.commit()
    return file_count


def _atomic_replace(tmp: Path, final: Path) -> None:
    """原子落盘收尾：Windows 下目标存在先删再 rename（storage.save_upload 同款）。"""
    if final.exists():
        final.unlink()
    tmp.rename(final)


# ======================================================================
# 线程体
# ======================================================================

def _exam_title(services: ImportServices, client, classroom_id: int, exam_id: int) -> str:
    """teach_log 里找 type=5 的该考试标题；找不到给降级名（防接口形状变化卡死导入）。

    匹配键 = courseware_id == exam_id（P-032 真链路实测：各接口 exam_id 即
    courseware_id，活动 id 是另一序列——用 act.id 匹配真数据必落空，批次名
    回退「考试{id}」，即 P-036 要修的表象）；act.id == exam_id 保留作旧数据兜底。
    """
    try:
        for act in services.teach_log(client, classroom_id):
            if act.type == 5 and exam_id in (act.courseware_id, act.id):
                return act.title or f"考试{exam_id}"
    except AppError as exc:
        if exc.code == "yuketang_session_expired":
            raise  # 登录态失效照常透出（让老师重扫）
    return f"考试{exam_id}"


def _classroom_name(services: ImportServices, client, classroom_id: int) -> str:
    """courses_list 树里找班级名；找不到给降级名。"""
    try:
        for course in services.courses_list(client):
            for room in course.classrooms:
                if room.id == classroom_id:
                    return room.name or f"班级{classroom_id}"
    except AppError as exc:
        if exc.code == "yuketang_session_expired":
            raise
    return f"班级{classroom_id}"


def _rel_upload_path(batch_id: int, filename: str) -> str:
    """入库相对路径（storage.save_upload 同款形状）：uploads/{batch_id}/{filename}。"""
    return f"uploads/{batch_id}/{filename}"


def _run_import(batch_id: int, classroom_id: int, exam_id: int, exam_title: str,
                client_db, db: Session, client_factory: Callable, services: ImportServices) -> None:
    """导入主流程（线程内）：三材料生成 → 写回 → parse → pending。"""
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise AppError("batch_not_found", f"批次不存在: {batch_id}", status_code=404)

    target_dir = batch_upload_dir(batch_id)
    target_dir.mkdir(parents=True, exist_ok=True)

    client = client_factory(client_db)
    try:
        # —— 1) 作业要求 docx（考题 HTML；无主观题 = 该考试形态不支持导入）——
        problems = services.subj_problem_list(client, classroom_id, exam_id)
        if not problems:
            raise AppError(
                "yuketang_no_problems", "该考试没有主观题，无法导入批改", status_code=400
            )
        build_assignment_docx(problems, target_dir)
        _step(services, "build_assignment", n_problems=len(problems))

        # —— 2) 花名册 xlsx（全班名单，缺交基准）——
        members = services.page_students(client, classroom_id)
        build_roster_xlsx(members, target_dir)
        _step(services, "build_roster", n_students=len(members))

        # —— 3) 提交包 zip（逐生逐附件流式下载；临时名成功后原子 rename）——
        users, entries = _collect_submission_entries(
            services, client, classroom_id, exam_id, problems
        )
        zip_final = target_dir / f"{_FIXED_BASENAME['submissions']}.zip"
        zip_tmp = target_dir / f"{_FIXED_BASENAME['submissions']}.zip.tmp"
        try:
            file_count = _download_all_into_zip(
                services, client, db, batch_id, classroom_id, exam_id,
                users, entries, zip_tmp, exam_title,
            )
            _atomic_replace(zip_tmp, zip_final)
        finally:
            if zip_tmp.exists():
                try:
                    zip_tmp.unlink()
                except OSError:
                    pass
        _step(services, "zip_done", n_files=file_count)
    finally:
        close = getattr(client, "close", None)
        if close is not None:
            try:
                close()
            except Exception:  # noqa: BLE001  客户端收尾失败不影响导入结果
                pass

    # —— 4) 写回批次字段（uploads.py:52-79 同款绑定）+ Roster 行 ——
    batch.assignment_file_path = _rel_upload_path(batch_id, "assignment.docx")
    batch.submissions_zip_path = _rel_upload_path(batch_id, "submissions.zip")
    roster_row = Roster(batch_id=batch_id, file_path=_rel_upload_path(batch_id, "roster.xlsx"))
    db.add(roster_row)
    db.flush()
    batch.roster_path = _rel_upload_path(batch_id, "roster.xlsx")  # 门闩只看 Batch
    db.commit()

    # —— 5) parse 衔接（同线程独立 Session；parse_and_persist 本体零改动）——
    _write_progress(db, batch_id, {
        "phase": "parsing", "imported": len(users), "total": len(users),
        "detail": "解析入库中",
    })
    db.commit()
    parsed = services.parse_and_persist(batch, db)
    _step(services, "parse", students=parsed["students"], skipped=parsed["skipped"])

    # —— 6) 批次回 pending（老师走既有契约 → 批改流程）；进度转既有 done/total 形态 ——
    _write_progress(db, batch_id, {
        "done": 0, "total": parsed["students"], "current_sid": None, "failures": [],
    })
    batch.status = BatchStatus.PENDING
    db.commit()
    _step(services, "pending", batch_id=batch_id)
    logger.info(
        "批次 %s 雨课堂导入完成（附件 %d，解析学生 %d）", batch_id, file_count, parsed["students"]
    )


def _import_thread_target(batch_id: int, classroom_id: int, exam_id: int, exam_title: str,
                          session_factory: sessionmaker, client_factory: Callable,
                          services: ImportServices) -> None:
    """线程包装（grading_runner._thread_target 同款）：独立 Session、异常兜底、finally 清理。"""
    client_db = session_factory()  # 客户端专用会话：last_ok_at 刷新提交不掺和材料写事务
    db = session_factory()          # 材料写回 + parse 用会话
    try:
        _run_import(batch_id, classroom_id, exam_id, exam_title,
                    client_db, db, client_factory, services)
    except Exception as exc:  # noqa: BLE001  批次级失败（P-021：失败可解释 + 可重试）
        try:
            db.rollback()
            mark_batch_failed(db, batch_id, error_text(exc))
        except Exception:  # noqa: BLE001  兜底失败只打日志（库不可达时无可写）
            logger.exception("批次 %s 导入失败状态写库失败", batch_id)
        logger.exception("批次 %s 雨课堂导入线程异常终止", batch_id)
    finally:
        client_db.close()
        db.close()
        with _LOCK:
            _IMPORTS.pop(batch_id, None)


# ======================================================================
# 入口（POST /api/yuketang/import 的实现）与进度读取
# ======================================================================

def start_import(
    db: Session,
    classroom_id: int,
    exam_id: int,
    session_factory: sessionmaker | None = None,
    client_factory: Callable | None = None,
    services: ImportServices | None = None,
) -> dict:
    """发起导入：三门 → 建批次（先落库可见）→ 起线程 → 返回 {batch_id}。

    门次序：
    1. 会话已连——YuketangClient 构造即校验（无会话行 400 yuketang_not_connected，
       密文解不开 401 yuketang_session_expired）；
    2. 防重复——同 (yuketang_classroom_id, yuketang_exam_id) 既有批次且状态非
       failed → 409 yuketang_import_exists（message 带既有批次 id）；failed 不挡重试；
    3. 进程内导入线程存活 → 409 yuketang_import_running（全局限一并发：串行下载克制策略）。

    - session_factory / client_factory / services：测试注入（None = 真实现）。
    """
    services = services or ImportServices()
    factory = client_factory or YuketangClient

    with factory(db) as client:  # 门 1：构造即校验（不发起业务请求）
        pass

    existing = (
        db.query(Batch)
        .filter(
            Batch.yuketang_classroom_id == classroom_id,
            Batch.yuketang_exam_id == exam_id,
            Batch.status != BatchStatus.FAILED,
        )
        .first()
    )
    if existing is not None:
        raise AppError(
            "yuketang_import_exists",
            f"该考试已存在导入批次（批次 {existing.id}，状态 {existing.status}），不能重复导入",
            status_code=409,
        )

    with _LOCK:
        running = [bid for bid, t in _IMPORTS.items() if t.is_alive()]
    if running:
        raise AppError(
            "yuketang_import_running",
            f"已有导入任务进行中（批次 {running[0]}），请稍候再发起",
            status_code=409,
        )

    # 考试标题/班级名 → 批次名（两次元数据 GET；fetch 失败降级为考试{ id }/班级{id}）
    with factory(db) as client:
        title = _exam_title(services, client, classroom_id, exam_id)
        class_name = _classroom_name(services, client, classroom_id)

    batch = Batch(
        name=f"雨课堂-{title}-{class_name}"[:_BATCH_NAME_MAX],
        source="yuketang",
        yuketang_classroom_id=classroom_id,
        yuketang_exam_id=exam_id,
        status=BatchStatus.RUNNING,  # 先置 running 再启线程（grading_runner 同款：启动前可见）
    )
    db.add(batch)
    db.flush()
    batch_id = batch.id
    db.commit()

    thread = threading.Thread(
        target=_import_thread_target,
        args=(batch_id, classroom_id, exam_id, title,
              session_factory or SessionLocal, factory, services),
        name=f"yuketang-import-{batch_id}",
        daemon=True,  # 主进程退出即终止：库里 running 批次由 recover_interrupted 收口
    )
    with _LOCK:
        _IMPORTS[batch_id] = thread
    thread.start()

    return {"batch_id": batch_id, "status": BatchStatus.RUNNING}


def read_import_progress(db: Session, batch_id: int) -> dict:
    """导入进度读取（GET /api/yuketang/import/{batch_id}/progress 数据组装）。

    复用 GET /progress 的读法（BatchStat.snapshot + batch.status + error 透出）：
    importing 阶段快照键 = phase/imported/total/detail；parse 完成转既有
    done/total/current_sid/failures——两形态的键都原样带回，error 为批次级失败原因。
    """
    batch = get_batch_or_404(db, batch_id)
    progress = _load_progress(db, batch_id)
    return {
        "status": batch.status,
        "phase": progress.get("phase"),
        "imported": int(progress.get("imported") or 0),
        "total": int(progress.get("total") or 0),
        "detail": progress.get("detail"),
        "done": int(progress.get("done") or 0),
        "current_sid": progress.get("current_sid"),
        "failures": list(progress.get("failures") or []),
        "error": progress.get("error"),
    }

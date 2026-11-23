"""上传落盘服务：三材料统一在此写盘，路径入库（文件本体不进库）。

规则（Step 1）：
- 目录：{data_dir}/uploads/{batch_id}/，文件名固定 = kind + 原扩展名（assignment.docx / submissions.zip / roster.xlsx）；
- 格式校验：按 kind 的允许扩展名白名单，不符抛 AppError(415)；
- 大小限制：200MB，流式读取累计超限即抛 AppError(413)，不整包进内存；
- 原子写：先写 .tmp 再 rename，中断不会留下半个真名文件。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from fastapi import UploadFile

from app.config import data_root, get_settings
from app.errors import AppError

# 大小上限 200MB
MAX_UPLOAD_SIZE = 200 * 1024 * 1024

# 各材料类型的扩展名白名单（FR-01/02/03；校验只看扩展名大小写不敏感）
ALLOWED_EXTS: dict[str, set[str]] = {
    "assignment": {".docx", ".pdf", ".md", ".txt"},
    "submissions": {".zip"},
    "roster": {".xlsx"},
}

# 各材料类型落盘的固定文件名（无扩展名部分）
_FIXED_BASENAME: dict[str, str] = {
    "assignment": "assignment",
    "submissions": "submissions",
    "roster": "roster",
}

# 流式拷贝缓冲：8MB
_CHUNK = 8 * 1024 * 1024


def _data_root() -> Path:
    """data 根绝对化（单源见 config.data_root：相对路径锚定 backend/）。

    本模块的 get_settings 是模块级名字（测试 monkeypatch 此名隔离数据目录），
    因此显式把它的结果传给 data_root，保持 patch 生效。
    """
    return data_root(get_settings())


def extract_ext(filename: str | None) -> str:
    """从客户端文件名安全提取小写扩展名（含点），无扩展名返回空串。

    只剥路径部分防穿越；不清洗字符——中文名是常态（雨课堂导出），
    落盘名固定为 kind+ext，原始名不会被用作磁盘文件名。
    """
    base = os.path.basename((filename or "").replace("\\", "/"))
    return Path(base).suffix.lower()


def batch_upload_dir(batch_id: int | str) -> Path:
    """某批次的上传目录：{data_dir}/uploads/{batch_id}/（相对路径锚定 backend/）。"""
    return _data_root() / "uploads" / str(batch_id)


def save_upload(batch_id: int | str, kind: str, upload: UploadFile) -> str:
    """校验并流式落盘一个上传文件，返回入库用的相对路径字符串。

    - kind：assignment / submissions / roster；
    - 扩展名不符 → AppError(415)；超 200MB → AppError(413)；
    - 原子写：先 .tmp 再 rename。
    """
    allowed = ALLOWED_EXTS.get(kind)
    if allowed is None:
        raise AppError("invalid_kind", f"未知的材料类型: {kind}", status_code=400)

    ext = extract_ext(upload.filename)
    if ext not in allowed:
        fmt = " / ".join(sorted(allowed))
        raise AppError(
            "unsupported_format",
            f"不支持的格式，仅接受 {fmt}",
            status_code=415,
        )

    target_dir = batch_upload_dir(batch_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / f"{_FIXED_BASENAME[kind]}{ext}"
    tmp_path = target_dir / f"{_FIXED_BASENAME[kind]}{ext}.tmp"

    # 流式写盘：累计字节数，超限即删临时文件并抛 413
    written = 0
    try:
        with tmp_path.open("wb") as out:
            while True:
                chunk = upload.file.read(_CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_UPLOAD_SIZE:
                    raise AppError(
                        "file_too_large",
                        "文件超过 200MB 限制",
                        status_code=413,
                    )
                out.write(chunk)
        # 原子改名（Windows 下目标存在时 rename 会失败，先显式覆盖）
        if final_path.exists():
            final_path.unlink()
        tmp_path.rename(final_path)
    finally:
        # 任何异常路径都清理临时文件残留
        if tmp_path.exists():
            tmp_path.unlink()

    # v0.1.1 中间产物清理：换格式重传（assignment.docx → assignment.pdf）时，
    # 旧扩展名文件已不再被 DB 引用，留在磁盘即成永久孤儿 → 落盘成功后清掉。
    # 顺序约束：必须等原子 rename 成功后才删旧文件，上传失败路径不得动旧材料；
    # 匹配面：只按本 kind 的固定 basename 前缀精确匹配（如 assignment.*），
    # 不碰 submissions.zip / roster.xlsx 等其他材料；本次 .tmp 已在 finally 清掉，
    # 历史崩溃残留的 {basename}.*.tmp 也一并清（不属于任何有效落盘文件）。
    for stale in target_dir.glob(f"{_FIXED_BASENAME[kind]}.*"):
        if stale.is_file() and stale != final_path:
            stale.unlink(missing_ok=True)

    # 入库路径统一相对 data/ 根，形如 uploads/{batch_id}/assignment.docx
    return f"uploads/{batch_id}/{final_path.name}"


def resolve_data_path(rel_path: str | Path) -> Path:
    """把入库的相对路径（uploads/{batch_id}/xx.xlsx）解析回磁盘绝对路径。

    相对路径锚定 backend/ 下的 data 根（与 batch_upload_dir 同一基准）；
    已是绝对路径则原样返回（容错手工插入的数据）。
    """
    root = _data_root()
    p = Path(rel_path)
    return p if p.is_absolute() else root / p


def batch_output_dir(batch_id: int | str) -> Path:
    """某批次的导出目录：{data_dir}/outputs/{batch_id}/（build_excel 的缺省落盘位）。"""
    return _data_root() / "outputs" / str(batch_id)


def delete_upload_file(rel_path: str | None, *, with_extracted: bool = False) -> None:
    """删除单个材料文件（单材料删除端点用；与 delete_batch_files 的整目录清理互补）。

    - rel_path 为空（从未上传）或文件已不存在 → 静默跳过（幂等，重复删除不报错）；
    - with_extracted=True（submissions 用）：连带删同目录 _extracted/ 解压产物
      （提交包删了解压产物就成了孤儿，一并清）；
    - 只删具体文件 / 本批次 _extracted 子目录，不碰 uploads 根，误删面最小。
    """
    if not rel_path:
        return
    p = resolve_data_path(rel_path)
    if with_extracted:
        extracted = p.parent / "_extracted"
        if extracted.is_dir():
            shutil.rmtree(extracted, ignore_errors=True)
    if p.is_file():
        p.unlink(missing_ok=True)


def delete_batch_files(batch_id: int | str) -> None:
    """删批次时清理其磁盘文件（批次删除端点用）：

    - {data_dir}/uploads/{batch_id}/ 整目录（三材料 + _extracted 解压产物）；
    - {data_dir}/outputs/{batch_id}/ 整目录（该批次的导出 xlsx）。

    目录不存在静默跳过（幂等：重复删除/从未落盘都不报错）；只动本批次
    编号子目录，不碰 uploads/outputs 根，误删面最小。
    """
    for directory in (batch_upload_dir(batch_id), batch_output_dir(batch_id)):
        if directory.is_dir():
            shutil.rmtree(directory, ignore_errors=True)

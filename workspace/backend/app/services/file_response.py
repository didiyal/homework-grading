"""文件下载响应单源（architecture.md §5.2）。

原状：export.py 与 results.py 各写一份逐字相同的 Content-Disposition 构造
（`attachment; filename="{ascii}"; filename*=UTF-8''{quote(name)}`），仅
ascii 兜底名与 media_type 不同。此处收敛为单一构造。

约定：filename 给 ASCII 兜底（旧客户端不乱码）；filename* 按 RFC 5987
用 UTF-8 + percent-encode 传中文原名。
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi.responses import FileResponse


def attachment_response(
    path: Path,
    ascii_fallback: str,
    media_type: str | None = None,
) -> FileResponse:
    """构造「附件下载」FileResponse（RFC 5987 中文文件名单源）。

    - ascii_fallback：纯 ASCII 兜底名（如 grading-12.xlsx / submission-2024001.docx）；
    - path.name：真实文件名（可含中文），进 filename* 的 UTF-8 编码位；
    - media_type 为 None 时由 FileResponse 自行推断。
    """
    download_name = Path(path).name
    headers = {
        # RFC 5987：filename* 编码 UTF-8 文件名；filename 给 ASCII 兜底
        "Content-Disposition": (
            f'attachment; filename="{ascii_fallback}"; '
            f"filename*=UTF-8''{quote(download_name)}"
        ),
    }
    return FileResponse(path, media_type=media_type, headers=headers)

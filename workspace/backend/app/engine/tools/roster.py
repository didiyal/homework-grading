"""花名册解析纯函数（FR-03 列校验 / FR-05 预览数据源）。

职责边界：只负责「xlsx 文件 → 结构化名单」，不碰数据库、不碰 HTTP；
对账（花名册 × 提交记录）见 services/reconciliation.py。

规则（Step 2 / FR-03）：
- openpyxl 只读模式读第一个工作表；
- 表头行自动定位：在前 5 行内找同时含「学号」「姓名」字样的行；
- 严格两列语义：按表头文字定位列号，缺「学号」或「姓名」任一列抛
  AppError(400, "花名册缺少列: <具体列名>")（报具体缺的列，FR-03）；
- 空数据行跳过（学号姓名都空视为空行）；sid/name 做字符串清洗（去首尾空白，
  内部空白折叠）；sid 按文本读保留前导零（Excel 里 0023 这类学号不能变 23）；
- 一行数据都没有 → AppError(400, "花名册无有效学生数据")。
"""
from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook

from app.errors import AppError

# 表头自动定位的扫描范围（前 5 行）
_HEADER_SCAN_ROWS = 5
# 两列的表头关键字（含「学号」「姓名」字样即命中，兼容「学生学号」「学生姓名」）
_SID_KEY = "学号"
_NAME_KEY = "姓名"
# sid/name 内部连续空白折叠成一个空格
_WS_RE = re.compile(r"\s+")


def _clean(value) -> str:
    """单元格值 → 清洗后的字符串：去首尾空白、内部连续空白折叠、全角空格归一。"""
    if value is None:
        return ""
    # 全角空格也按空白处理（中文表格常见）
    text = str(value).replace("\u3000", " ").strip()
    return _WS_RE.sub(" ", text)


def parse_roster(xlsx_path: str | Path) -> list[dict[str, str]]:
    """解析花名册 xlsx，返回 [{"sid": ..., "name": ...}, ...]（按行序）。

    抛错口径（均为 AppError(400)，message 给前端直接展示）：
    - 表头前 5 行内找不到「学号」+「姓名」→ "花名册缺少列: 学号、姓名"；
    - 只缺其一 → "花名册缺少列: 姓名"（报具体缺的列名，FR-03）；
    - 有效数据行为 0 → "花名册无有效学生数据"。
    """
    path = Path(xlsx_path)
    if not path.exists():
        raise AppError("roster_not_found", f"花名册文件不存在: {path}", status_code=400)

    # read_only 流式读取；data_only=True 取单元格计算后的值
    # （学号列即使 Excel 显示为数字，也统一按文本转字符串，前导零不丢）
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]  # 只认第一个工作表
        rows = ws.iter_rows(min_row=1, max_row=_HEADER_SCAN_ROWS, values_only=True)

        # —— 1) 表头行自动定位：前 5 行内找含「学号」「姓名」的行 ——
        # 取「命中关键字最多」的行作表头候选：两列都命中即为表头；
        # 只命中其一 → 按该候选行报出具体缺的列名（FR-03）
        best_idx: int | None = None
        best_sid_col: int | None = None   # 0-based 列号
        best_name_col: int | None = None
        best_hits = 0
        for idx, row in enumerate(rows):
            texts = [_clean(c) for c in row]
            sid_col = next((c for c, t in enumerate(texts) if _SID_KEY in t), None)
            name_col = next((c for c, t in enumerate(texts) if _NAME_KEY in t), None)
            hits = (sid_col is not None) + (name_col is not None)
            if hits > best_hits:
                best_idx, best_sid_col, best_name_col, best_hits = idx, sid_col, name_col, hits
            if best_hits == 2:
                break  # 两列齐 → 表头行确定，无需再扫

        if best_hits < 2:
            # 报具体缺的列名：只缺姓名 → "花名册缺少列: 姓名"；两列都缺 → 全报
            missing = [
                label for col, label
                in ((best_sid_col, _SID_KEY), (best_name_col, _NAME_KEY))
                if col is None
            ]
            raise AppError(
                "roster_missing_column",
                f"花名册缺少列: {'、'.join(missing)}",
                status_code=400,
            )
        header_row_idx = best_idx
        sid_col, name_col = best_sid_col, best_name_col

        # —— 2) 逐行取数：空行跳过，sid/name 清洗 ——
        students: list[dict[str, str]] = []
        for row in ws.iter_rows(min_row=header_row_idx + 2, values_only=True):
            sid = _clean(row[sid_col]) if sid_col < len(row) else ""
            name = _clean(row[name_col]) if name_col < len(row) else ""
            if not sid and not name:
                continue  # 全空行跳过
            if not sid:
                raise AppError(
                    "roster_missing_column",
                    f"花名册第 {header_row_idx + 2} 行起存在缺少学号的学生行",
                    status_code=400,
                )
            students.append({"sid": sid, "name": name or sid})

        # —— 3) 空数据兜底（FR-03：空表给明确错误）——
        if not students:
            raise AppError("roster_empty", "花名册无有效学生数据", status_code=400)
        return students
    finally:
        wb.close()

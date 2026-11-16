# -*- coding: utf-8 -*-
"""Step 7 集成测试（FR-22/23）：三 Sheet 导出 / 统计口径 / 下载端点。

- build_excel：openpyxl 读回断言 Sheet 结构、行数、黄底（仅基础分）/橙底（缺交）/
  红字（failed）样式；导出含人工改分（PATCH 后成绩列取 final_score）；
- build_stats：数字与手算一致——提交4/缺交1；分数 [85,60,70]（failed 剔除）→
  max=85 min=60 avg=71.7；分段 60-69:1 / 80-89:1 / 70-79:1；
  异常计数（内容极少1、解析备注1、批改失败1）；待复核 3；
- 端点：/export.xlsx 200 + Content-Type 正确；/stats JSON 且写 BatchStat.snapshot。
"""
from __future__ import annotations

import io
import json

import pytest
from openpyxl import load_workbook

from app.models import BatchStat, Grade, Student
from tests.integration.conftest import G01, G02, G04, G05

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _detail_rows(ws) -> dict[str, dict]:
    """明细 Sheet → sid 行映射（含值与样式引用）。"""
    out = {}
    for row in ws.iter_rows(min_row=2):
        sid = row[0].value
        if sid:
            out[str(sid)] = list(row)
    return out


class TestBuildExcel:
    def test_three_sheets_structure(self, client, db, seeded_batch, tmp_path):
        """三 Sheet 齐备；明细 4 行 / 缺交 1 行 / 复核 3 行（口径与 review 端点一致）。"""
        from app.engine.tools.build_excel import build_excel

        out = tmp_path / "out.xlsx"
        path = build_excel(seeded_batch, db, out)
        assert str(path) == str(out) and out.is_file()

        wb = load_workbook(out)
        assert wb.sheetnames == ["批改明细", "缺交名单", "复核清单"]

        ws1 = wb["批改明细"]
        assert [c.value for c in ws1[1]] == [
            "学号", "姓名", "成绩", "评分依据", "评语", "文档情况", "异常标注",
        ]
        rows = _detail_rows(ws1)
        assert set(rows) == {G01, "2024002", "2024003", G04}
        assert rows[G01][1].value == "张三"
        assert rows[G01][2].value == 85

        # Sheet2 缺交：只有钱七，状态列 = 缺交
        ws2 = wb["缺交名单"]
        miss = [list(r) for r in ws2.iter_rows(min_row=2) if r[0].value]
        assert len(miss) == 1
        assert miss[0][0].value == G05 and miss[0][2].value == "缺交"

        # Sheet3 复核：G02/G03/G04（与 GET /review 同口径）
        ws3 = wb["复核清单"]
        assert [c.value for c in ws3[1]] == [
            "学号", "姓名", "复核原因", "当前成绩", "文档情况", "异常标注",
        ]
        review = [list(r) for r in ws3.iter_rows(min_row=2) if r[0].value]
        assert {str(r[0].value) for r in review} == {"2024002", "2024003", G04}

    def test_highlight_fills_and_fail_font(self, client, db, seeded_batch, tmp_path):
        """高亮规范（移植基准）：仅基础分行整行黄底 FFFFFF00；缺交橙底 FFC000；
        failed 行红字 FF0000；正常行无填充。"""
        from app.engine.tools.build_excel import build_excel

        out = tmp_path / "out.xlsx"
        build_excel(seeded_batch, db, out)
        wb = load_workbook(out)

        rows = _detail_rows(wb["批改明细"])
        # 黄底：base_only 行（G02 李四）整行 7 列全黄（ARGB 读回可能带 alpha 前缀，用 endswith）
        for cell in rows["2024002"]:
            rgb = str(cell.fill.start_color.rgb or "")
            assert rgb.endswith("FFFFFF00"), f"G02 第 {cell.column} 列应为黄底，实际 {rgb}"
        # 正常行（G01）：无填充
        g01 = rows[G01]
        assert g01[0].fill.patternType is None
        # failed 行（G04）：红字
        for cell in rows[G04]:
            assert cell.font.color is not None and str(cell.font.color.rgb).endswith("FF0000")

        # 橙底：缺交行
        ws2 = wb["缺交名单"]
        miss_row = [r for r in ws2.iter_rows(min_row=2) if r[0].value][0]
        for cell in miss_row:
            rgb = cell.fill.start_color.rgb or cell.fill.fgColor.rgb
            assert rgb.endswith("FFC000"), f"缺交行应为橙底 FFC000，实际 {rgb}"

    def test_export_contains_teacher_revision(self, client, db, seeded_batch, tmp_path):
        """FR-22「导出包含老师的人工改分」：PATCH 90 后导出的成绩列=90。"""
        from app.engine.tools.build_excel import build_excel

        grade = db.query(Grade).filter(Grade.machine_score == 85).first()
        grade_id = grade.id
        resp = client.patch(f"/api/grades/{grade_id}", json={"new_score": 90})
        assert resp.status_code == 200, resp.text

        # HTTP 侧提交后，直连会话里的缓存对象已陈旧——失效后再读
        db.expire_all()
        out = tmp_path / "out.xlsx"
        build_excel(seeded_batch, db, out)
        rows = _detail_rows(load_workbook(out)["批改明细"])
        assert rows[G01][2].value == 90

    def test_unknown_batch_404(self, client, db):
        from app.engine.tools.build_excel import build_excel
        from app.errors import AppError

        with pytest.raises(AppError) as ei:
            build_excel(999999, db)
        assert ei.value.status_code == 404

    def test_default_path_in_data_outputs(self, client, db, seeded_batch):
        """缺省 out_path 落在 data/outputs/{batch_id}/ 下且文件名含批次名。"""
        from app.engine.tools.build_excel import build_excel
        from tests.conftest import app as _app  # noqa: F401  确保夹具激活

        path = build_excel(seeded_batch, db)
        try:
            parts = path.parts
            assert "outputs" in parts and str(seeded_batch) in parts
            assert path.name.startswith("批改明细-第3次实验-")
        finally:
            path.unlink(missing_ok=True)


class TestStats:
    def test_stats_numbers_match_manual(self, client, db, seeded_batch):
        """FR-23 全指标 vs 手算：均分剔除 failed（(85+60+70)/3 = 71.666… → 71.7）。"""
        from app.engine.tools.stats_report import build_stats

        stats = build_stats(seeded_batch, db)
        assert stats["submitted"] == 4
        assert stats["missing"] == 1
        assert stats["total_students"] == 4
        assert stats["scored_count"] == 3  # failed 剔除
        assert stats["max"] == 85 and stats["min"] == 60
        assert stats["avg"] == 71.7  # 手算 (85+60+70)/3 = 71.67 → round 71.7
        assert stats["score_dist"] == {
            "0-59": 0, "60-69": 1, "70-79": 1, "80-89": 1, "90-100": 0,
        }
        # 异常分类计数（按 doc_status 分组 + failed 单列）
        assert stats["abnormal_by_status"] == {
            "内容极少": 1, "批改失败": 1,
        }
        # 待复核数 = review 口径（G02/G03/G04）
        assert stats["pending_review"] == 3

    def test_stats_written_to_snapshot_and_endpoint(self, client, db, seeded_batch):
        """结果写 BatchStat.snapshot；GET /stats 返回同口径 JSON。"""
        from app.engine.tools.stats_report import build_stats

        build_stats(seeded_batch, db)
        stat = db.query(BatchStat).filter(BatchStat.batch_id == seeded_batch).one()
        snap = stat.snapshot
        assert snap["max"] == 85 and snap["avg"] == 71.7
        assert snap["score_dist"]["60-69"] == 1
        assert snap["pending_review"] == 3

        resp = client.get(f"/api/batches/{seeded_batch}/stats")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True
        assert data["submitted"] == 4 and data["missing"] == 1
        assert data["max"] == 85 and data["min"] == 60 and data["avg"] == 71.7
        assert data["pending_review"] == 3
        assert data["abnormal_by_status"]["批改失败"] == 1

    def test_stats_after_teacher_revision(self, client, db, seeded_batch):
        """改分进入统计：G01 改 95 → max=95、avg=(95+60+70)/3=75.0。"""
        grade = db.query(Grade).filter(Grade.machine_score == 85).first()
        client.patch(f"/api/grades/{grade.id}", json={"new_score": 95})

        resp = client.get(f"/api/batches/{seeded_batch}/stats")
        data = resp.json()
        assert data["max"] == 95
        assert data["avg"] == 75.0
        assert data["score_dist"]["90-100"] == 1
        assert data["score_dist"]["80-89"] == 0

    def test_stats_unknown_batch_404(self, client):
        resp = client.get("/api/batches/999999/stats")
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "batch_not_found"


class TestExportEndpoint:
    def test_export_endpoint_200_and_mime(self, client, seeded_batch, tmp_path, monkeypatch):
        """/export.xlsx：200、Content-Type 为 xlsx MIME、body 可被 openpyxl 读开。"""
        # build_excel 缺省路径受 client 的 tmp data 目录覆盖，无需额外处理
        resp = client.get(f"/api/batches/{seeded_batch}/export.xlsx")
        assert resp.status_code == 200, resp.text
        assert resp.headers["content-type"] == XLSX_MIME
        assert "attachment" in resp.headers.get("content-disposition", "")

        # 响应体就是合法 xlsx（流式下载内容可解析）
        import io

        wb = load_workbook(io.BytesIO(resp.content))
        assert wb.sheetnames == ["批改明细", "缺交名单", "复核清单"]
        rows = _detail_rows(wb["批改明细"])
        assert rows[G01][2].value == 85

    def test_export_endpoint_unknown_batch_404(self, client):
        resp = client.get("/api/batches/999999/export.xlsx")
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "batch_not_found"

    def test_export_filename_url_encoded(self, client, seeded_batch):
        """中文文件名经 RFC 5987 filename* 编码（前端/浏览器可还原）。"""
        from urllib.parse import unquote

        resp = client.get(f"/api/batches/{seeded_batch}/export.xlsx")
        disp = resp.headers["content-disposition"]
        assert "filename*=UTF-8''" in disp
        encoded = disp.split("filename*=UTF-8''", 1)[1]
        assert unquote(encoded).startswith("批改明细-第3次实验-")

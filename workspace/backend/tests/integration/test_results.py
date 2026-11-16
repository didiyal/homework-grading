# -*- coding: utf-8 -*-
"""Step 6 集成测试（FR-19/20/21）：结果列表 / 改分留痕 / 复核清单。

构造方式：seeded_batch 夹具直接插库（不跑 LLM），HTTP 层走 TestClient 断言：
- FR-19：results 行结构、base_only 标记、?status=failed 过滤；
- FR-20：PATCH 改分——final 变 / machine 不变 / GradeRevision 增一条带
  old_machine_score/old_final/revised_at；越界分 400；空 body 400；grade 404；
- FR-21：review 清单口径（failed 或 abnormal_notes 非空）。
"""
from __future__ import annotations

from app.models import Grade, GradeRevision
from tests.integration.conftest import G01, G02, G03, G04, G05


def _results(client, batch_id):
    return client.get(f"/api/batches/{batch_id}/results")


class TestResultsList:
    def test_list_rows_and_base_only_flag(self, client, seeded_batch):
        """FR-19：行结构完整；仅基础分行 base_only=true；行按学号排序。"""
        resp = _results(client, seeded_batch)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True and data["total"] == 4
        rows = data["results"]
        assert [r["sid"] for r in rows] == [G01, G02, G03, G04]

        first = rows[0]
        # 展示字段齐全（学号/姓名/成绩/评分依据/评语/文档情况/异常标注/状态）
        for key in ("sid", "name", "final_score", "machine_score", "base_only",
                    "doc_status", "abnormal_notes", "comment", "status"):
            assert key in first
        assert first["name"] == "张三"
        assert first["final_score"] == 85 and first["machine_score"] == 85
        assert first["abnormal_notes"] == []
        assert first["base_only"] is False

        by_sid = {r["sid"]: r for r in rows}
        # 仅基础分行标记（前端高亮依据）
        assert by_sid[G02]["base_only"] is True
        assert by_sid[G02]["final_score"] == 60
        assert by_sid[G02]["abnormal_notes"] == ["文档判定:内容极少"]
        assert by_sid[G01]["base_only"] is False

        # failed 行无分、带失败原因
        assert by_sid[G04]["status"] == "failed"
        assert by_sid[G04]["final_score"] is None
        assert by_sid[G04]["error_message"] == "llm_error: 调用超时"

    def test_filter_by_failed_status(self, client, seeded_batch):
        """FR-19/21：?status=failed 只返回失败行（复核页数据源）。"""
        resp = _results(client, seeded_batch)
        assert resp.status_code == 200
        assert resp.json()["total"] == 4

        resp = client.get(f"/api/batches/{seeded_batch}/results?status=failed")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["total"] == 1
        assert data["results"][0]["sid"] == G04
        assert data["results"][0]["status"] == "failed"

    def test_results_unknown_batch_empty(self, client, db):
        """不存在的批次：返回空列表（不 404，便于前端结果页先渲染骨架）。

        说明：批次维度资源一律 404；results 是列表查询，空批次返回空集。
        （本断言用从未 seed 的真实 batch id=999999 验证。）
        """
        resp = client.get("/api/batches/999999/results")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["total"] == 0 and data["results"] == []


class TestPatchGrade:
    def _grade_id(self, db, batch_id, sid) -> int:
        from app.models import Student

        student = (
            db.query(Student)
            .filter(Student.batch_id == batch_id, Student.sid == sid)
            .first()
        )
        return db.query(Grade).filter(Grade.student_id == student.id).first().id

    def test_patch_score_revisions_and_machine_untouched(self, client, db, seeded_batch):
        """FR-20 核心：改分后 final 变、machine 不变、GradeRevision 增一条完整留痕。"""
        grade_id = self._grade_id(db, seeded_batch, G01)
        before = db.get(Grade, grade_id)

        resp = client.patch(
            f"/api/grades/{grade_id}",
            json={"new_score": 90, "new_comment": "复核后上调。"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["ok"] is True
        assert body["final_score"] == 90
        # 关键断言：机器分原样保留（FR-20「人工改分有留痕（原机器分可见）」）
        assert body["machine_score"] == before.machine_score == 85

        db.expire_all()
        after = db.get(Grade, grade_id)
        assert after.final_score == 90
        assert after.machine_score == 85  # 不覆盖机器分
        assert after.comment == "复核后上调。"

        revisions = (
            db.query(GradeRevision).filter(GradeRevision.grade_id == grade_id).all()
        )
        assert len(revisions) == 1
        rev = revisions[0]
        assert rev.old_machine_score == 85
        assert rev.old_final == 85
        assert rev.new_score == 90
        assert rev.new_comment == "复核后上调。"
        assert rev.revised_at is not None
        assert rev.revised_by == "teacher"

    def test_patch_comment_only(self, client, db, seeded_batch):
        """只改评语：分数不动，留痕 new_score 取当时 final。"""
        grade_id = self._grade_id(db, seeded_batch, G03)
        resp = client.patch(f"/api/grades/{grade_id}", json={"new_comment": "评语更新"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["final_score"] == 70
        assert body["comment"] == "评语更新"

        db.expire_all()
        revs = db.query(GradeRevision).filter(GradeRevision.grade_id == grade_id).all()
        assert len(revs) == 1 and revs[0].new_score == 70 and revs[0].old_final == 70

    def test_patch_score_out_of_range_400(self, client, db, seeded_batch):
        """越界分 400：101 与 -1 都拒绝，且不留痕不改分。"""
        grade_id = self._grade_id(db, seeded_batch, G01)
        for bad in (101, -1):
            resp = client.patch(f"/api/grades/{grade_id}", json={"new_score": bad})
            assert resp.status_code == 400, f"score={bad}: {resp.text}"
        db.expire_all()
        assert db.query(GradeRevision).count() == 0
        assert db.get(Grade, grade_id).final_score == 85

    def test_patch_empty_body_400(self, client, seeded_batch):
        """new_score 与 new_comment 都不给 → 400（无意义请求）。"""
        resp = client.patch(f"/api/grades/{self._gid(client, seeded_batch, G01)}", json={})
        assert resp.status_code == 400, resp.text
        assert resp.json()["code"] == "empty_grade_patch"

    def test_patch_unknown_grade_404(self, client, seeded_batch):
        resp = client.patch("/api/grades/999999", json={"new_score": 80})
        assert resp.status_code == 404, resp.text
        assert resp.json()["code"] == "grade_not_found"

    def _gid(self, client, batch_id, sid) -> int:
        """从 results 端点反查 grade_id（模拟前端取数路径）。"""
        resp = _results(client, batch_id)
        for row in resp.json()["results"]:
            if row["sid"] == sid:
                return row["grade_id"]
        raise AssertionError(f"sid {sid} 不在结果列表")


class TestReviewList:
    def test_review_scope(self, client, seeded_batch):
        """FR-21 口径：failed（G04）或 abnormal_notes 非空（G02/G03）入清单；
        正常行（G01）不进；缺交生（G05，无 Grade）不进。"""
        resp = client.get(f"/api/batches/{seeded_batch}/review")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["ok"] is True and data["total"] == 3
        sids = {item["sid"] for item in data["review"]}
        assert sids == {G02, G03, G04}

        by_sid = {item["sid"]: item for item in data["review"]}
        # failed 行：复核原因 = 失败原因
        assert by_sid[G04]["status"] == "failed"
        assert by_sid[G04]["review_reason"] == "llm_error: 调用超时"
        # 异常标注行：复核原因 = 标注拼接
        assert "内容极少" in by_sid[G02]["review_reason"]
        assert "解析备注" in by_sid[G03]["review_reason"]

    def test_review_empty_after_fix(self, client, db, seeded_batch):
        """异常处理干净后（改分不改标注，这里直接清标注模拟复核完成）清单归零。"""
        from app.models import Student

        for g in db.query(Grade).all():
            if g.status != "failed":
                g.abnormal_notes = None
        student = (
            db.query(Student)
            .filter(Student.batch_id == seeded_batch, Student.sid == G04)
            .first()
        )
        grade = db.query(Grade).filter(Grade.student_id == student.id).first()
        grade.status = "done"
        grade.error_message = None
        db.commit()

        resp = client.get(f"/api/batches/{seeded_batch}/review")
        assert resp.status_code == 200
        assert resp.json()["total"] == 0

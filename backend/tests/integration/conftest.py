"""集成测试公共夹具：client / db 实现上移至 tests/conftest.py；本文件另提供
Step 6/7 共用的 seeded_batch 夹具（直接插库构造「已批完」批次，不走 LLM 全流程）。
"""
from __future__ import annotations

import json

import pytest
from tests.conftest import client, db  # noqa: F401  re-export 供 integration 目录测试使用

from app.models import Batch, Grade, Roster, RosterStudent, Student, Submission

BATCH_NAME = "第3次实验"

# sid 常量（测试断言共用）
G01 = "2024001"  # 张三 done 机器85 正常
G02 = "2024002"  # 李四 done 机器60 base_only=True 内容极少（黄底行）
G03 = "2024003"  # 王五 done 机器70 有异常标注（进复核）
G04 = "2024004"  # 赵六 failed 无分（红字行/复核）
G05 = "2024005"  # 钱七 missing 缺交（橙底行）


def _mk_grade(db, student_id, **kw) -> Grade:
    grade = Grade(student_id=student_id, **kw)
    db.add(grade)
    return grade


@pytest.fixture()
def seeded_batch(db):
    """构造已批完批次：4 名提交生（1 failed）+ 1 名缺交生；返回 batch_id。

    覆盖 Step 6/7 各分支组合：
      s01 张三  done  机器85  base_only=False  doc=正常
      s02 李四  done  机器60  base_only=True   doc=内容极少（异常标注非空）
      s03 王五  done  机器70  base_only=False  doc=正常（解析备注进异常标注）
      s04 赵六  failed 无分    error_message 留痕
      s05 钱七  missing（无 Submission、无 Grade）
    """
    batch = Batch(name=BATCH_NAME, status="done")
    db.add(batch)
    db.flush()

    roster = Roster(batch_id=batch.id, file_path=f"uploads/{batch.id}/roster.xlsx", total_count=5)
    db.add(roster)
    db.flush()
    for sid, name in [
        (G01, "张三"), (G02, "李四"), (G03, "王五"), (G04, "赵六"), (G05, "钱七"),
    ]:
        db.add(RosterStudent(roster_id=roster.id, sid=sid, name=name))

    students: dict[str, Student] = {}
    specs = [
        (G01, "张三", "present", True),
        (G02, "李四", "present", True),
        (G03, "王五", "present", True),
        (G04, "赵六", "present", True),
        (G05, "钱七", "missing", False),
    ]
    for sid, name, status, has_sub in specs:
        s = Student(batch_id=batch.id, sid=sid, name=name, status=status)
        db.add(s)
        db.flush()
        students[sid] = s
        if has_sub:
            db.add(Submission(
                student_id=s.id,
                file_path=f"uploads/{batch.id}/_extracted/{sid}-{name}.docx",
                ext=".docx",
                text_len=500,
            ))
    db.flush()

    # Grade 数据（按上面速查注释；final=机器分，改分测试现场 PATCH）
    _mk_grade(db, students[G01].id, machine_score=85, final_score=85,
              score_basis="内容切题40/结构30/深度10/规范5", comment="报告完整。",
              base_only=False, doc_status="正常", abnormal_notes=None, status="done")
    _mk_grade(db, students[G02].id, machine_score=60, final_score=60,
              score_basis="基础分60；异常封顶", comment="内容过少。",
              base_only=True, doc_status="内容极少",
              abnormal_notes=json.dumps(["文档判定:内容极少"], ensure_ascii=False),
              status="done")
    _mk_grade(db, students[G03].id, machine_score=70, final_score=70,
              score_basis="基础分60；+10仓库", comment="有仓库佐证。",
              base_only=False, doc_status="正常",
              abnormal_notes=json.dumps(["解析备注:文件名编码修复"], ensure_ascii=False),
              status="done")
    _mk_grade(db, students[G04].id, machine_score=None, final_score=None,
              base_only=False, doc_status=None, abnormal_notes=None,
              status="failed", error_message="llm_error: 调用超时")
    db.commit()

    return batch.id


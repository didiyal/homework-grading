# -*- coding: utf-8 -*-
"""P-029（决策 D-2026-11-23-27「批改正确性优先于成本」）三合一的单测补齐（L2 组件级）。

三件事对应三个测试面（方法照 test_llm/test_planner：monkeypatch 各自模块的 call_llm
捕获实参，真端点 0 调用）：
- ①评分正文摘要→全文：_summarize_run_signals 优先取 record["text_full"]（1500 字
  不再 1200 截断）；无 text_full 的旧记录回退 text，行结构不变；
- ②图理解结构化 urls：understand_images 返回 str = description + 「图中链接: <url>」
  清单行（planner URL_RE 回灌依赖 str），max_tokens=1500，function_name 不变；
- ③llm_calls.batch_id 落库：score_one / merge_contract / understand_images 把
  batch_id 透传到 call_llm（捕获 kwargs 断言到位；不传时为 None）。
"""
from __future__ import annotations

import app.engine.llm.contract_merge as contract_merge_mod
import app.engine.llm.image_understand as image_understand_mod
import app.engine.llm.scoring as scoring_mod
from app.engine.llm.contract_merge import MergedContract, merge_contract
from app.engine.llm.image_understand import ImageUnderstanding, understand_images
from app.engine.llm.scoring import ScoreResult, _summarize_run_signals, score_one

# ---------- 公共夹具数据（口径同 test_llm.py 的 CONTRACT/RECORD） ----------
CONTRACT = {
    "assignment_type": "报告类",
    "severity": "适中",
    "base_score": 60,
    "topic_keywords": ["液压"],
    "merged_policy": "总分构成：内容切题40/结构30/深度20/规范10；基础分60；异常封顶。",
    "dimension_overrides": [],
}

RECORD = {
    "sid": "202210120520",
    "name": "闵宇凡",
    "ext": ".docx",
    "text": "本实验搭建了液压传动调速回路，通过调节溢流阀观察缸速变化并记录数据。",
    "urls": ["https://gitee.com/x/y"],
    "parse_note": "",
}

_PNG_1PX = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


# ---------- ① _summarize_run_signals：text_full 优先 + 回退兼容 ----------
class TestSummarizeRunSignals:
    def test_text_full_over_1200_not_truncated(self):
        """text_full 1500 字、第 1300 字处放标记 → 摘要含标记：不再按 1200 截断。

        旧口径 limit=1200 会把第 1300 字连标记一起截掉——标记能活下来即证明
        评分模型拿到全貌（批次 27 漏判根因已除）。
        """
        marker = "P029MARK1300"
        text_full = "前" * 1300 + marker + "后" * (1500 - 1300 - len(marker))
        assert len(text_full) == 1500

        out = _summarize_run_signals({"text_full": text_full})
        assert marker in out
        assert "后" * (1500 - 1300 - len(marker)) in out  # 结尾也完整（limit=8000 内全保留）

    def test_text_full_takes_priority_over_text(self):
        """text_full 与 text 同时在场 → 取 text_full，不取旧的截断版 text。"""
        out = _summarize_run_signals({
            "text_full": "全文版正文（P029 全貌）",
            "text": "text_head 截断版",
        })
        assert "全文版正文（P029 全貌）" in out
        assert "text_head 截断版" not in out

    def test_no_text_full_falls_back_to_text(self):
        """无 text_full 的旧记录 → 回退 text：1200 内短文本逐字保留，行结构不变。"""
        text = "旧" * 1200  # 旧口径记录的正文长度 ≤1200 时输出应与旧函数逐字一致
        out = _summarize_run_signals({
            "text": text,
            "urls": ["https://gitee.com/a/b"],
            "parse_note": "",
        })
        assert text in out
        assert "链接: https://gitee.com/a/b" in out
        assert "解析备注: （无）" in out


# ---------- ② understand_images：结构化 urls → 「图中链接: …」行 ----------
class TestUnderstandImagesStructured:
    def _capture_call_llm(self, monkeypatch, result):
        """打桩 image_understand.call_llm：捕获全部实参并返回指定结构化结果。"""
        calls: dict = {}

        def fake(function_name, prompt, output_type, images=None, batch_id=None,
                 max_tokens=None, **kwargs):
            calls.update(
                function_name=function_name, prompt=prompt, output_type=output_type,
                images=images, batch_id=batch_id, max_tokens=max_tokens,
            )
            return result

        monkeypatch.setattr(image_understand_mod, "call_llm", fake)
        return calls

    def test_returns_str_with_description_and_link_line(self, tmp_path, monkeypatch):
        """返回 str = description + 「图中链接: <url>」行（planner URL_RE 依赖此形态）。"""
        png = tmp_path / "shot.png"
        png.write_bytes(_PNG_1PX)
        calls = self._capture_call_llm(monkeypatch, ImageUnderstanding(
            description="图为运行截图，浏览器地址栏显示仓库主页",
            urls=["https://gitee.com/x/y"],
        ))

        out = understand_images([str(png)], "液压调速回路", batch_id=28)

        assert isinstance(out, str)
        assert "图为运行截图，浏览器地址栏显示仓库主页" in out
        assert "图中链接: https://gitee.com/x/y" in out
        assert calls["function_name"] == "image_understand"
        assert calls["max_tokens"] == 1500
        assert calls["batch_id"] == 28

    def test_no_urls_omits_link_line(self, tmp_path, monkeypatch):
        """urls 为空 → 只有 description，无「图中链接」行（空清单不输出占位行）。"""
        png = tmp_path / "shot.png"
        png.write_bytes(_PNG_1PX)
        self._capture_call_llm(monkeypatch, ImageUnderstanding(
            description="图为一张流程图", urls=[],
        ))

        out = understand_images([str(png)], "液压调速回路")
        assert out == "图为一张流程图"
        assert "图中链接" not in out

    def test_no_images_no_llm_call(self, monkeypatch):
        """无图片 → 返回空串且不发起 LLM 调用（既有门卫行为不变）。"""
        def _fail(*args, **kwargs):
            raise AssertionError("无图片不应发起 LLM 调用")

        monkeypatch.setattr(image_understand_mod, "call_llm", _fail)
        assert understand_images([], "液压调速回路") == ""


# ---------- ③ batch_id 透传到 call_llm ----------
class TestBatchIdPassthrough:
    def _capture(self, monkeypatch, module, result):
        """打桩指定模块的 call_llm：捕获 (function_name, kwargs)。"""
        calls: dict = {}

        def fake(function_name, prompt, output_type, **kwargs):
            calls["function_name"] = function_name
            calls["kwargs"] = kwargs
            return result

        monkeypatch.setattr(module, "call_llm", fake)
        return calls

    def test_score_one_passes_batch_id(self, monkeypatch):
        """score_one(batch_id=28) → call_llm 收到 batch_id=28。"""
        calls = self._capture(monkeypatch, scoring_mod, ScoreResult(
            score=85, score_basis="stub", comment="stub", base_only=False,
        ))

        score_one(CONTRACT, RECORD, "normal", capped=False, batch_id=28)

        assert calls["function_name"] == "score"
        assert calls["kwargs"]["batch_id"] == 28

    def test_score_one_default_batch_id_none(self, monkeypatch):
        """score_one 不传 batch_id → call_llm 收到 None（既有调用行为不变）。"""
        calls = self._capture(monkeypatch, scoring_mod, ScoreResult(
            score=85, score_basis="stub", comment="stub", base_only=False,
        ))

        score_one(CONTRACT, RECORD, "normal", capped=False)
        assert calls["kwargs"]["batch_id"] is None

    def test_merge_contract_passes_batch_id(self, monkeypatch):
        """merge_contract(batch_id=28) → call_llm 收到 batch_id=28。"""
        calls = self._capture(monkeypatch, contract_merge_mod, MergedContract(
            merged_policy="总分构成：内容切题40/结构30/深度20/规范10；基础分60。",
            dimension_overrides=[],
        ))

        merge_contract(CONTRACT, "图表占20%", batch_id=28)

        assert calls["function_name"] == "contract_merge"
        assert calls["kwargs"]["batch_id"] == 28

    def test_merge_contract_default_batch_id_none(self, monkeypatch):
        """merge_contract 不传 batch_id → call_llm 收到 None（既有调用行为不变）。"""
        calls = self._capture(monkeypatch, contract_merge_mod, MergedContract(
            merged_policy="总分构成：内容切题40/结构30/深度20/规范10；基础分60。",
            dimension_overrides=[],
        ))

        merge_contract(CONTRACT, "")
        assert calls["kwargs"]["batch_id"] is None

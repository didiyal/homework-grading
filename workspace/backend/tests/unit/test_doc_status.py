# -*- coding: utf-8 -*-
"""doc_status / repo_check 工具单测（L1 组件级·确定性，testing-strategy §2）。

覆盖（AC-10/11 / FR-10 / FR-15 / 坑 #20 回归）：
- 通用判定集边界：cn<10 × {有URL→仅仓库URL, 有图→仅图片, 无→内容极少}；
- 内容不相关（≥10 中文字零特征词，10–200 字短文不漏判）；
- 格式未解析（markitdown无法解析 措辞敏感）；
- 品类追加判定：编程类三模式 × 仓库/主页组合；报告类；未注册品类返回 None/兜底；
- repo_check 显式枚举：布尔误用/非法值/联网模式抛错断言（坑 #20 直接测试失败）；
- repo_check 工具：不联网「报告+仓库(未核验)」、无仓库、报告类空值；
- length_tier / report_depth / is_normal / strip_to_body 边界。

判定行为基准 = skill doc_status.py（41 份实测）。
"""
import pytest

from app.engine.tools.doc_status import (
    CN_RE,
    base_status,
    category_status,
    doc_status,
    is_capped,
    is_normal,
    length_tier,
    report_depth,
    strip_to_body,
)
from app.engine.tools.repo_check import RepoInfo, repo_check
from app.errors import AppError

LONG = "本实验搭建了液压传动调速回路，通过调节溢流阀观察缸速变化并记录数据。" * 3  # 中文 ≥10 且长


def rec(**kw):
    """构造最小记录 dict（doc_status 输入口径，字段缺省同 SubmissionRecord）。"""
    base = {"parse_note": "", "ext": ".docx", "url": None, "homepage": None, "repo": None}
    base.update(kw)
    return base


# ---------- strip_to_body / length_tier / report_depth ----------
def test_strip_to_body_removes_noise():
    t = "前言 https://gitee.com/a/b 参考 ![图](x.png) <b>加粗</b>。\n\n正文"
    assert strip_to_body(t) == "前言参考加粗。正文"


def test_length_tier_boundaries():
    assert length_tier(0) == "空"
    assert length_tier(1) == "简短"
    assert length_tier(799) == "简短"
    assert length_tier(800) == "中等"
    assert length_tier(2999) == "中等"
    assert length_tier(3000) == "充实"


def test_report_depth_tiers_and_screenshot_cap():
    assert report_depth(0) == 0
    assert report_depth(200) == 5
    assert report_depth(1000) == 11
    assert report_depth(5000) == 20
    assert report_depth(5000, screenshots=10) == 23   # 截图封顶 +3
    assert report_depth(1000, screenshots=2) == 13


# ---------- base_status 通用判定集边界（AC-10）----------
def test_base_status_cn_below_10_with_url():
    """cn<10 + 有仓库 URL → 仅仓库URL（只贴链接没写报告）。"""
    r = rec(url="https://gitee.com/zs/demo")
    assert base_status(r, "gitee.com/zs/demo") == "仅仓库URL"
    assert base_status(r, "") == "仅仓库URL"


def test_base_status_cn_below_10_with_homepage_only():
    """cn<10 + 仅个人主页 → 同样归「仅仓库URL」（skill 行为基准：has_repo or has_home）。"""
    r = rec(homepage="https://github.com/zs")
    assert base_status(r, "") == "仅仓库URL"


def test_base_status_cn_below_10_with_image():
    """cn<10 + 无链接有图 → 仅图片（正文优先于图片：仅当正文空且无 URL 才判）。"""
    assert base_status(rec(parse_note="图片(未配OCR模型,未解析)"), "") == "仅图片"
    assert base_status(rec(ext=".png"), "") == "仅图片"


def test_base_status_cn_below_10_nothing():
    """cn<10 + 无链接无图 → 内容极少（占位/糊弄/空文件）。"""
    assert base_status(rec(), "") == "内容极少"
    assert base_status(rec(), "用户名") == "内容极少"


def test_base_status_url_dropped_by_strip():
    """URL 被剥净后正文不足 10 中文 → 仅仓库URL；正文优先陷阱回归（陷阱 #2）。"""
    r = rec(url="https://gitee.com/zs/demo")
    assert base_status(r, "仓库地址 https://gitee.com/zs/demo 加几个字") == "仅仓库URL"


def test_base_status_image_merges_with_text_txt_priority():
    """合并记录 txt+jpg（正文≥10 中文）→ 正文成立，不判仅图片（陷阱 #2 回归）。"""
    r = rec(parse_note="图片(未配OCR模型,未解析)")
    assert base_status(r, LONG) is None


def test_base_status_irrelevant():
    """≥10 中文零特征词 → 内容不相关；10–200 字无关短文不漏判（v2 口径）。"""
    r = rec()
    junk10 = "今天天气真不错适合出去玩啊"          # 恰 10+ 中文，无关
    assert base_status(r, junk10, topic_kws=["液压", "溢流阀"]) == "内容不相关"
    assert base_status(r, junk10 * 5, topic_kws=["液压"]) == "内容不相关"
    assert base_status(r, LONG, topic_kws=["液压"]) is None          # 特征词命中
    assert base_status(r, junk10, topic_kws=None) is None            # 不检测
    assert base_status(r, junk10, topic_kws=[]) is None              # 空列表 = 不检测


def test_base_status_format_unparsed():
    """「markitdown无法解析」措辞命中 → 格式未解析（优先级最高，先于 cn 分支）。"""
    r = rec(parse_note="格式:wps(markitdown无法解析,建议另存为docx)", url="https://gitee.com/a/b")
    assert base_status(r, LONG) == "格式未解析"
    assert base_status(r, "") == "格式未解析"

# ---------- category_status 品类注册表（FR-15）----------
def test_category_status_unregistered_returns_none():
    """未注册品类 → None（FR-15 判定架构可扩展：新品类登记不动通用集）。"""
    assert category_status({"repo_check": "不联网"}, "设计类", rec(url="u")) is None
    assert category_status({"repo_check": "不联网"}, None, rec()) is None
    assert category_status({"repo_check": "不联网"}, "", rec()) is None


def test_category_status_code_offline_matrix():
    """编程类·不联网：仓库→未核验正常态；仅主页→有报告·仅主页；无→有报告·无仓库。"""
    args = {"repo_check": "不联网"}
    assert category_status(args, "编程类", rec(url="https://gitee.com/zs/demo")) == "报告+仓库(未核验)"
    assert category_status(args, "编程类", rec(homepage="https://github.com/zs")) == "有报告·仅主页"
    assert category_status(args, "编程类", rec()) == "有报告·无仓库"


def test_category_status_code_online_matrix():
    """编程类·联网：pullable 真/假/缺 → 报告+仓库 / 仓库不可达（skill 行为基准保留）。"""
    args = {"repo_check": "联网"}
    assert category_status(args, "编程类",
                           rec(url="https://gitee.com/zs/demo", repo={"pullable": True})) == "报告+仓库"
    assert category_status(args, "编程类",
                           rec(url="https://gitee.com/zs/demo", repo={"pullable": False})) == "有报告·仓库不可达"
    assert category_status(args, "编程类", rec(url="https://gitee.com/zs/demo")) == "有报告·仓库不可达"


def test_category_status_report_type():
    """报告类：有仓库/主页 → 有报告(+仓库)；无 → 有报告（不判仓库缺失）。"""
    args = {"repo_check": "报告类"}
    assert category_status(args, "报告类", rec(url="https://gitee.com/zs/demo")) == "有报告(+仓库)"
    assert category_status(args, "报告类", rec(homepage="https://github.com/zs")) == "有报告(+仓库)"
    assert category_status(args, "报告类", rec()) == "有报告"


# ---------- doc_status 组合入口 ----------
def test_doc_status_report_type_normal_paths():
    """报告类两正常态 + 无链接；正文成立时报告类不看仓库维度。"""
    assert doc_status(rec(), LONG, "报告类", "报告类") == "有报告"
    assert doc_status(rec(url="https://gitee.com/zs/demo"), LONG, "报告类", "报告类") == "有报告(+仓库)"
    assert doc_status(rec(homepage="https://github.com/zs"), LONG, "报告类", "报告类") == "有报告(+仓库)"


def test_doc_status_code_offline_normal_and_abnormal():
    """编程类·不联网：正常态「报告+仓库(未核验)」；无仓库异常；通用异常照常生效。"""
    assert doc_status(rec(url="https://gitee.com/zs/demo"), LONG, "编程类", "不联网") == "报告+仓库(未核验)"
    assert doc_status(rec(), LONG, "编程类", "不联网") == "有报告·无仓库"
    assert doc_status(rec(parse_note="图片(未配OCR模型,未解析)"), "", "编程类", "不联网") == "仅图片"
    assert doc_status(rec(), "无关内容凑够十个字以上啦", "编程类", "不联网", topic_kws=["液压"]) == "内容不相关"


def test_doc_status_code_online_unreachable():
    """编程类·联网 + pullable=False → 有报告·仓库不可达（41 份事故场景回归）。"""
    r = rec(url="https://gitee.com/zs/demo", repo={"pullable": False})
    assert doc_status(r, LONG, "编程类", "联网") == "有报告·仓库不可达"
    assert is_normal("有报告·仓库不可达", "联网") is False


def test_doc_status_unregistered_falls_back():
    """未注册品类：通用集通过 → 兜底「有报告」；通用异常仍先命中。"""
    assert doc_status(rec(), LONG, "设计类", "报告类") == "有报告"
    assert doc_status(rec(), "", "设计类", "报告类") == "内容极少"


def test_doc_status_accepts_dataclass_record():
    """入口兼容 dataclass（SubmissionRecord 按属性读取），与 dict 输入同结果。"""
    from app.engine.tools.parse_zip import SubmissionRecord

    d = SubmissionRecord(sid="1", name="n", file="f.txt", ext=".txt",
                         urls=["https://gitee.com/zs/demo"], url="https://gitee.com/zs/demo")
    assert doc_status(d, LONG, "编程类", "不联网") == "报告+仓库(未核验)"
    assert doc_status({"ext": ".txt", "url": "https://gitee.com/zs/demo"}, LONG,
                      "编程类", "不联网") == "报告+仓库(未核验)"


# ---------- repo_check 显式枚举（坑 #20 回归）----------
def test_repo_check_boolean_misuse_rejected():
    """布尔误用直接抛错（坑 #20：测试覆盖此误用——testing-strategy §2 要求）。"""
    with pytest.raises(ValueError):
        doc_status(rec(), LONG, "编程类", repo_check=True)
    with pytest.raises(ValueError):
        doc_status(rec(), LONG, "编程类", repo_check=False)
    with pytest.raises(ValueError):
        is_normal("报告+仓库", True)
    with pytest.raises(ValueError):
        repo_check([], mode=True)


def test_repo_check_online_mode_raises_not_implemented():
    """联网模式显式抛 AppError("not_implemented")（留接口不实现）。"""
    with pytest.raises(AppError) as ei:
        repo_check(["https://gitee.com/zs/demo"], mode="联网")
    assert ei.value.code == "not_implemented"


def test_repo_check_offline_exists_counts():
    """不联网：URL 存在即「报告+仓库(未核验)」，pullable=None/verified=False（FR-10）。"""
    info = repo_check(["https://gitee.com/zs/demo/blob/main/a.py?x=1"])
    assert info.url == "https://gitee.com/zs/demo"
    assert info.urls == ["https://gitee.com/zs/demo"]
    assert info.pullable is None and info.verified is False
    assert info.status == "报告+仓库(未核验)"


def test_repo_check_offline_no_url_and_report_mode():
    """无 URL → 无仓库；报告类模式 → 空值不核查。"""
    empty = repo_check([])
    assert empty.url is None and empty.status == "无仓库" and empty.pullable is None
    rep = repo_check(["https://gitee.com/zs/demo"], mode="报告类")
    assert rep.url is None and rep.status == "无仓库"
    assert isinstance(rep, RepoInfo)


# ---------- is_normal 三模式 ----------
def test_is_normal_modes():
    """正常态集合与三模式严格对应（skill 行为基准）。"""
    assert is_normal("报告+仓库", "联网") is True
    assert is_normal("报告+仓库(未核验)", "联网") is False        # 联网下未核验非正常
    assert is_normal("报告+仓库(未核验)", "不联网") is True
    assert is_normal("有报告", "报告类") is True
    assert is_normal("有报告(+仓库)", "报告类") is True
    for bad in ("仅仓库URL", "仅图片", "内容极少", "内容不相关", "格式未解析",
                "有报告·无仓库", "有报告·仅主页"):
        assert is_normal(bad, "不联网") is False
        assert is_normal(bad, "报告类") is False


# ==================== v0.1.1 Step 10：判定细分 + 封顶解耦（FR-V011-02）====================
# 判定新档：编程类·不联网、无 repo 无 homepage 时按 length_tier(text_len) 拆两档：
#   text_len ≥800（中等/充实）→ 有报告·无仓库地址 [非正常但不封顶，进复核]
#   text_len  <800（简短/空）  → 有报告·无仓库     [非正常且封顶，v0.1.0 行为]
# 阈值口径 = 原始 text_len（含 URL/HTML 噪声），不是剥净后中文字符数。

def _noise_report(raw_len: int) -> str:
    """构造「原始长度达标但剥净后中文很少」的报告（覃祯獒形态：大批 URL 行 + 表格残留）。

    三行一组：两条纯 ASCII 噪声行（长 URL / 表格残留）+ 一条 20 汉字正文行——
    噪声约占 85% 原始长度，故剥净后中文字符数远低于 800。
    """
    noise_url = ("https://gitee.com/owner/repo/blob/main/src/main.py?utm_source=x&ref=main"
                 "  运行截图与日志片段 " + "=" * 40)
    noise_tbl = "| name | sid | score | note | --- | --- | --- | --- | " * 2
    body_line = "实验过程叙述完整，压力流量数据记录齐全，结论与改进方案均已给出。"
    lines = []
    while sum(len(x) + 1 for x in lines) < raw_len:
        lines.extend([noise_url, noise_tbl, body_line])
    return "\n".join(lines)[:raw_len]


def test_doc_status_offline_no_repo_long_report_uncapped():
    """不联网·无仓库·原始 text_len ≥800 → 「有报告·无仓库地址」；非正常但不封顶。"""
    body = LONG * 40                                   # 原始长度远超 800
    r = rec(text_len=len(body))
    st = doc_status(r, body, "编程类", "不联网")
    assert st == "有报告·无仓库地址"
    assert is_normal(st, "不联网") is False            # 判定态不变：仍进复核清单
    assert is_capped(st, "不联网") is False            # 封顶态解耦：不压基础分


def test_doc_status_offline_no_repo_short_report_capped():
    """不联网·无仓库·原始 text_len <800 → 「有报告·无仓库」；非正常且封顶（v0.1.0 行为）。"""
    body = "本实验搭建液压传动调速回路，记录缸速变化。"      # 20 余字，<800
    r = rec(text_len=len(body))
    st = doc_status(r, body, "编程类", "不联网")
    assert st == "有报告·无仓库"
    assert is_normal(st, "不联网") is False
    assert is_capped(st, "不联网") is True


def test_doc_status_offline_no_repo_text_len_boundary_800():
    """边界：text_len 恰 800 → 归 ≥800 档（「中等」下界含等号，与 length_tier 一致）。"""
    r = rec(text_len=800)
    st = doc_status(r, LONG, "编程类", "不联网")
    assert st == "有报告·无仓库地址"
    assert is_capped(st, "不联网") is False
    # 799 对照组：落到「简短」档
    assert doc_status(rec(text_len=799), LONG, "编程类", "不联网") == "有报告·无仓库"


def test_doc_status_noise_heavy_report_judged_by_raw_length():
    """口径校正回归（覃祯獒形态）：原始 2800+ 字含大量 URL/空白噪声，剥净后中文 <800。

    ★ 本条是最关键用例：若实现误用「剥净后中文字符数」作阈值，此用例必红。
    实测依据（批次 26）：覃祯獒 text_len=2823，剥净后中文仅 746。
    """
    body = _noise_report(2823)
    assert len(body) >= 2800                                  # 原始长度达标
    cn = len(CN_RE.findall(strip_to_body(body)))
    assert cn < 800                                           # 剥净后中文不足（噪声占大头）
    st = doc_status(rec(text_len=len(body)), body, "编程类", "不联网")
    assert st == "有报告·无仓库地址"
    assert is_normal(st, "不联网") is False
    assert is_capped(st, "不联网") is False


def test_doc_status_offline_with_repo_still_normal():
    """不联网·有仓库 URL → 「报告+仓库(未核验)」正常态，不封顶（v0.1.0 行为不变）。"""
    st = doc_status(rec(url="https://gitee.com/zs/demo", text_len=100), LONG, "编程类", "不联网")
    assert st == "报告+仓库(未核验)"
    assert is_normal(st, "不联网") is True
    assert is_capped(st, "不联网") is False


def test_doc_status_offline_homepage_only_still_capped():
    """不联网·无 repo 有 homepage → 「有报告·仅主页」；封顶（仅主页不适用新档）。"""
    st = doc_status(rec(homepage="https://github.com/zs", text_len=3000), LONG, "编程类", "不联网")
    assert st == "有报告·仅主页"
    assert is_capped(st, "不联网") is True


def test_doc_status_report_type_never_emits_repo_labels():
    """报告类同素材：不出现任何仓库类标注（品类追加判定互不干扰，FR-V010-15 / AC-V011-02④）。"""
    for r in (rec(text_len=2823), rec(url="https://gitee.com/zs/demo", text_len=2823),
              rec(homepage="https://github.com/zs", text_len=2823)):
        st = doc_status(r, LONG * 40, "报告类", "报告类")
        assert st in ("有报告", "有报告(+仓库)")
        assert is_capped(st, "报告类") is False


def test_is_capped_generic_set_all_true():
    """通用集五档全部封顶（v0.1.0 封顶行为零变更）。"""
    for bad in ("仅图片", "内容极少", "内容不相关", "格式未解析", "仅仓库URL"):
        assert is_capped(bad, "不联网") is True
        assert is_capped(bad, "联网") is True
        assert is_capped(bad, "报告类") is True


def test_is_capped_three_mode_truth_table():
    """is_capped 三模式 × 状态真值表（封顶集 = 非正常集 − {有报告·无仓库地址}）。"""
    normal_map = {
        "联网": {"报告+仓库"},
        "不联网": {"报告+仓库", "报告+仓库(未核验)"},
        "报告类": {"有报告", "有报告(+仓库)"},
    }
    statuses = set(normal_map["联网"]) | set(normal_map["不联网"]) | set(normal_map["报告类"]) | {
        "仅仓库URL", "仅图片", "内容极少", "内容不相关", "格式未解析",
        "有报告·无仓库", "有报告·无仓库地址", "有报告·仅主页", "有报告·仓库不可达",
    }
    for mode, normals in normal_map.items():
        for st in statuses:
            expected = (st not in normals) and st != "有报告·无仓库地址"
            assert is_capped(st, mode) is expected, f"mode={mode} status={st}"


def test_is_capped_report_mode_boundary_not_capped_label():
    """边界：报告类下传入「有报告·无仓库地址」（不该发生）→ False（不被当作封顶态）。"""
    assert is_capped("有报告·无仓库地址", "报告类") is False
    assert is_normal("有报告·无仓库地址", "报告类") is False   # 判定态仍是「非正常」


def test_is_capped_rejects_boolean_mode():
    """is_capped 与 is_normal 同口径：mode 必须显式枚举（坑 #20 回归）。"""
    with pytest.raises(ValueError):
        is_capped("内容极少", True)
    with pytest.raises(ValueError):
        is_capped("内容极少", "offline")

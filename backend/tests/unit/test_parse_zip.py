# -*- coding: utf-8 -*-
"""parse_zip 工具单测（L1 组件级·确定性，testing-strategy §2）。

覆盖（AC-02 / FR-02 / FR-14 / FR-18）：
- 文件名三异常形态：缺 @（姓名吃到行尾）/ 无学号（临时名）/ 不含 -（名单外）；
- 中文名 GBK 修复（手工拼无 UTF-8 flag 的 zip，触发 fix_name cp437 分支）；
- 嵌套 zip：报告提取 / .git 排除 / 损坏包 / 包内无可读报告；
- 纯图片 / docx 真解析 / 不支持格式标注；
- 同生多份合并：URL 并集、长文本优先、EXT_PRIORITY 主文件；
- classify_urls 清洗、run_signals、text_head 6000 截断、尽力解析不中断。

测试 zip 全部现场构造（tmp_path 隔离），行为基准 = skill parse_submissions.py（41 份实测）。
"""
import io
import struct
import zipfile
import zlib

import pytest

from app.engine.tools.parse_zip import (
    DEFAULT_ID_RE,
    SubmissionRecord,
    build_record,
    classify_urls,
    dedup,
    extract_top,
    fix_name,
    merge_records,
    parse_zip,
    run_signals,
)
from app.errors import AppError


# ---------- zip 构造辅助 ----------
def make_zip(path, entries: dict) -> None:
    """普通 zip（zipfile 写入；中文名自动带 UTF-8 flag，走 fix_name utf-8 分支）。"""
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            if isinstance(data, str):
                data = data.encode("utf-8")
            z.writestr(name, data)


def make_raw_gbk_zip(path, entries: dict) -> None:
    """手工按 zip 规范拼字节：文件名以 GBK 原始字节写入且不带 UTF-8(0x800) flag。

    模拟雨课堂导出（GBK 文件名）：Python zipfile 写中文名必置 0x800 flag，
    走不到 fix_name 的 cp437 还原分支，故手工拼 stored 条目（本地头+中央目录+EOCD）。
    """
    body = b""
    centrals = b""
    offset = 0
    for name, data in entries.items():
        if isinstance(data, str):
            data = data.encode("utf-8")
        nb = name.encode("gbk")
        crc = zlib.crc32(data) & 0xFFFFFFFF
        local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0,
                            crc, len(data), len(data), len(nb), 0) + nb + data
        centrals += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0,
                                crc, len(data), len(data), len(nb), 0, 0, 0, 0, 0, offset) + nb
        body += local
        offset += len(local)
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries),
                       len(centrals), offset, 0)
    path.write_bytes(body + centrals + eocd)


def write_src(tmp_path, name, content):
    """在 tmp_path 落一个源文件（build_record 直测用），返回其路径字符串。"""
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    return str(p)


# ---------- fix_name：中文文件名三重编码修复 ----------
def test_fix_name_repairs_gbk_mojibake():
    """GBK 名（无 UTF-8 flag）：zipfile 误解为 cp437 → 还原原始字节再按 gbk 解。"""
    mojo = "202210120520-李四@t.txt".encode("gbk").decode("cp437")
    zi = zipfile.ZipInfo(mojo)  # flag_bits 默认 0 = 无 UTF-8 flag
    assert fix_name(zi) == "202210120520-李四@t.txt"


def test_fix_name_utf8_flag_passthrough():
    """带 0x800 flag 的名：按 utf-8 还原后原样返回。"""
    zi = zipfile.ZipInfo("202210120520-中文报告.txt")
    zi.flag_bits = 0x800
    assert fix_name(zi) == "202210120520-中文报告.txt"


# ---------- extract_top：顶层解压与杂物排除 ----------
def test_extract_top_skips_json_hidden_and_dirs(tmp_path):
    """跳 .json / . 开头 / 目录项；子目录内文件按 basename 平铺提取（skill 同口径）。"""
    make_zip(tmp_path / "t.zip", {
        "ok.txt": "hello",
        ".hidden.txt": "x",
        "meta.json": "{}",
        "sub/inner.txt": "inner",
    })
    (tmp_path / "ex").mkdir()  # skill main() 口径：先建 work_dir 再 extract_top
    out = extract_top(tmp_path / "t.zip", tmp_path / "ex")
    assert sorted(n for n, _ in out) == ["inner.txt", "ok.txt"]


# ---------- build_record：文件名三异常形态（AC-02）----------
def test_filename_with_at_normal(tmp_path):
    """正常「学号-姓名@时间」：学号+姓名命中，正文读出。"""
    path = write_src(tmp_path, "202210120520-张三@2026-11-15 093500-实验三.txt", "液压实验报告正文")
    r = build_record("202210120520-张三@2026-11-15 093500-实验三.txt", path,
                     __import__("re").compile(DEFAULT_ID_RE))
    assert r.sid == "202210120520"
    assert r.name == "张三"
    assert r.ext == ".txt"
    assert r.text == "液压实验报告正文"
    assert r.text_len == len("液压实验报告正文")
    assert r.parse_note == ""


def test_filename_missing_at_name_eats_to_eol(tmp_path):
    """缺 @：姓名组吃到行尾（testing-strategy §2 原例：闵宇凡）。

    skill 行为基准：`(.+?)(?:@|$)` 的 `$` 命中整个 basename（含扩展名），
    故姓名 = 「闵宇凡-软件工程实验三.txt」——与 skill 41 份实测一致，勿「修正」。"""
    base = "202210120520-闵宇凡-软件工程实验三.txt"
    path = write_src(tmp_path, base, "内容")
    r = build_record(base, path, __import__("re").compile(DEFAULT_ID_RE))
    assert r.sid == "202210120520"
    assert r.name == "闵宇凡-软件工程实验三.txt"


def test_filename_no_sid_temp_name(tmp_path):
    """无学号（名单外）：sid 空 + 文件名临时名（FR-02/07 尽力解析不中断）。"""
    base = "我的作业.txt"
    path = write_src(tmp_path, base, "内容")
    r = build_record(base, path, __import__("re").compile(DEFAULT_ID_RE))
    assert r.sid == ""
    assert r.name == "我的作业"


def test_filename_no_hyphen_outside_roster(tmp_path):
    """不含 -（及有数字无连字符）→ 未命中正则 → 名单外临时名。"""
    rx = __import__("re").compile(DEFAULT_ID_RE)
    for base in ("实验报告终稿.txt", "123456789.txt"):
        path = write_src(tmp_path, base, "内容")
        r = build_record(base, path, rx)
        assert r.sid == ""
        assert r.name == base[:-4]  # 去掉 .txt 的临时名


# ---------- GBK 中文文件名端到端 ----------
def test_parse_zip_gbk_chinese_names(tmp_path):
    """GBK 构造 zip：fix_name 还原后学号/姓名/正文/URL 全部正确（FR-14 中文名支持）。"""
    make_raw_gbk_zip(tmp_path / "sub.zip", {
        "202210120520-李四@2026-11-15.txt": "液压系统实验报告正文若干字",
        "202210120521-王五@2026-11-15.txt": "gitee.com/wangwu/demo 仓库地址",
    })
    recs = parse_zip(tmp_path / "sub.zip", work_dir=tmp_path / "work")
    assert [r.sid for r in recs] == ["202210120520", "202210120521"]
    by = {r.sid: r for r in recs}
    assert by["202210120520"].name == "李四"
    assert "液压系统实验报告" in by["202210120520"].text
    assert by["202210120521"].urls == ["https://gitee.com/wangwu/demo"]


# ---------- 嵌套 zip ----------
def test_nested_zip_extracts_report_and_excludes_git(tmp_path):
    """嵌套 zip：REPORT_EXT 提取报告；.git/.gitignore/非报告扩展名排除（FR-14 嵌套支持）。"""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("proj/.git/config", "gitconfig")
        z.writestr(".gitignore", "build/")
        z.writestr("main.py", "print(1)")
        z.writestr("REPORT.md", "# 液压实验\nhttps://gitee.com/stu/repo")
    make_zip(tmp_path / "top.zip", {"202210120520-王五.zip": inner.getvalue()})
    recs = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")
    assert len(recs) == 1
    r = recs[0]
    # skill 行为基准：缺 @ 时姓名组吃到行尾（含 .zip 扩展名）
    assert r.sid == "202210120520" and r.name == "王五.zip"
    assert r.fmt_tag == "格式:zip"
    assert "液压实验" in r.text
    assert r.urls == ["https://gitee.com/stu/repo"]
    assert r.parse_note == ""


def test_nested_zip_gbk_inner_filename(tmp_path):
    """嵌套 zip 内的 GBK 中文名报告文件同样被修复提取。"""
    inner_path = tmp_path / "inner.zip"
    make_raw_gbk_zip(inner_path, {"实验报告.md": "液压泵站搭建与调试过程说明文字足够多"})
    make_zip(tmp_path / "top.zip", {"202210120520-赵六.zip": inner_path.read_bytes()})
    recs = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")
    assert len(recs) == 1
    assert "液压泵站" in recs[0].text
    assert recs[0].parse_note == ""


def test_nested_zip_broken_note(tmp_path):
    """嵌套 zip 损坏：不中断整包，parse_note 记录原因（FR-14）。"""
    make_zip(tmp_path / "top.zip", {"broken.zip": b"this is not a zip file"})
    recs = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")
    assert len(recs) == 1
    assert recs[0].parse_note == "压缩包损坏/无法解压"


def test_nested_zip_without_readable_report_note(tmp_path):
    """嵌套 zip 内无可读报告（只有 .py/.png）→ 标注留痕。"""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("main.py", "print(1)")
        z.writestr("pic.png", b"\x89PNG")
    make_zip(tmp_path / "top.zip", {"202210120520-孙七.zip": inner.getvalue()})
    recs = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")
    assert recs[0].parse_note == "压缩包内无可读报告"
    assert recs[0].text == ""


# ---------- 纯图片 / docx / 不支持格式 ----------
def test_image_record_marks_no_ocr(tmp_path):
    """纯图片：OCR 未配（Step 3 桩）→ parse_note 标注，文本为空。"""
    make_zip(tmp_path / "top.zip", {"202210120520-周八.png": b"\x89PNG\r\n\x1a\n fake"})
    r = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")[0]
    assert r.fmt_tag == "格式:png"
    assert r.parse_note == "图片(未配OCR模型,未解析)"
    assert r.text == "" and r.text_len == 0


def test_docx_real_parse(tmp_path):
    """docx 真解析（python-docx）：正文与表格文本可读出。"""
    from docx import Document

    doc = Document()
    doc.add_paragraph("液压系统实验报告：本实验搭建溢流阀调压回路并记录运行结果。")
    doc.add_paragraph("结论：压力稳定，达到设计要求。")
    src = tmp_path / "a.docx"
    doc.save(str(src))
    make_zip(tmp_path / "top.zip", {"202210120520-吴九.docx": src.read_bytes()})
    r = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")[0]
    assert "溢流阀" in r.text
    assert "达到设计要求" in r.text
    assert r.parse_note == "" and r.ext == ".docx"


def test_docx_without_text_marks_note(tmp_path):
    """docx 无文本（空文档）→「文档无文本」标注（FR-14 不中断）。"""
    from docx import Document

    src = tmp_path / "e.docx"
    Document().save(str(src))
    make_zip(tmp_path / "top.zip", {"202210120520-郑十.docx": src.read_bytes()})
    r = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")[0]
    assert r.parse_note == "文档无文本(疑为纯图片/扫描件)"
    assert r.text == ""


def test_unsupported_format_note(tmp_path):
    """.wps 等兜底分支：markitdown 桩取不到文本 → 标具体格式原因（FR-14 格式未解析）。"""
    make_zip(tmp_path / "top.zip", {"202210120520-钱一.wps": b"binary-wps-bytes"})
    r = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")[0]
    assert r.fmt_tag == "格式:wps"
    assert r.parse_note == "格式:wps(markitdown无法解析,建议另存为docx)"
    assert r.text == ""


# ---------- classify_urls / run_signals ----------
def test_classify_urls_cleaning_and_dedup():
    """清洗：去 .git 后缀 / blob/tree 路径 / query / markdown 转义；仓库与主页分列、各自去重。"""
    repos, homes = classify_urls([
        "https://gitee.com/user1/proj1.git",
        "gitee.com/user1/proj1",                              # 与上同仓 → 去重
        "https://github.com/u2/r2/tree/master/src",
        "https://github.com/u2/r2/blob/main/app.py",
        "https://gitee.com/u3/r3?utm_source=x",
        "https://gitee.com/u4/my\\_repo",                     # markdown 转义还原
        "https://github.com/user2",                           # 仅 owner → 主页
        "gitee.com/user3",
        "gitee.com/user3",                                    # 主页去重
    ])
    assert repos == [
        "https://gitee.com/user1/proj1",
        "https://github.com/u2/r2",
        "https://gitee.com/u3/r3",
        "https://gitee.com/u4/my_repo",
    ]
    assert homes == ["https://github.com/user2", "https://gitee.com/user3"]


def test_run_signals_counts():
    s = run_signals("运行结果如下图：![截图](result.png)，最后打包生成 app.exe")
    assert s["screenshot"] >= 2   # 「运行结果」「![」「截图」「.png」均命中
    assert s["exe"] is True
    assert s["run_word"] is True
    assert run_signals("纯文本没有任何相关迹象") == {
        "screenshot": 0, "exe": False, "run_word": False,
    }


# ---------- 同生多份合并（FR-18）----------
def test_merge_same_student_url_union_and_longest_text(tmp_path):
    """同生 docx+txt 场景（txt 放 URL、长文本放正文）：URL 并集、长文本优先占头部。

    夹具用雨课堂真实形态：同生多份均带 @ 时间戳（缺 @ 是另一测试分支的事）。"""
    long_text = "液压传动实验报告正文内容。" * 30
    short_text = "仓库 https://gitee.com/zs/demo"
    make_zip(tmp_path / "top.zip", {
        "202210120520-张三@1.txt": short_text,
        "202210120520-张三@2.txt": long_text,
    })
    recs = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")
    assert len(recs) == 1
    r = recs[0]
    assert r.sid == "202210120520" and r.name == "张三"
    assert r.urls == ["https://gitee.com/zs/demo"]      # URL 并集去重
    assert r.text.startswith(long_text)                  # 长文本优先
    assert r.text_len == len(long_text) + 2 + len(short_text)
    assert r.file == "202210120520-张三@1.txt | 202210120520-张三@2.txt"


def test_merge_records_ext_priority_and_note_merge():
    """EXT_PRIORITY 主文件（docx > txt）；parse_note 去重合并；URL/主页并集。"""
    a = SubmissionRecord(sid="s", name="n", file="a.docx", ext=".docx",
                         parse_note="文档无文本(疑为纯图片/扫描件)")
    b = SubmissionRecord(sid="s", name="n", file="b.txt", ext=".txt", text="t" * 100)
    c = SubmissionRecord(sid="s", name="n", file="c.txt", ext=".txt",
                         urls=["https://gitee.com/zs/demo"], url="https://gitee.com/zs/demo",
                         homepages=["https://gitee.com/zs"], homepage="https://gitee.com/zs")
    m = merge_records("s", [b, a, c])
    assert m.ext == ".docx"                              # 主文件取 EXT_PRIORITY 最高
    assert m.file == "b.txt | a.docx | c.txt"
    assert m.parse_note == "文档无文本(疑为纯图片/扫描件)"  # 去重后仅一条
    assert m.text == "t" * 100 and m.text_len == 100
    assert m.urls == ["https://gitee.com/zs/demo"]
    assert m.homepages == ["https://gitee.com/zs"]
    assert m.run_mentions == {"screenshot": 0, "exe": False, "run_word": False}


# ---------- dedup 顺序 / 顶层入口行为 ----------
def test_dedup_puts_nosid_last():
    r1 = SubmissionRecord(sid="202210120520", name="a", file="a.txt", ext=".txt")
    r2 = SubmissionRecord(sid="", name="b", file="b.txt", ext=".txt")
    r3 = SubmissionRecord(sid="202210120521", name="c", file="c.txt", ext=".txt")
    out = dedup([r1, r2, r3])
    assert [r.sid for r in out] == ["202210120520", "202210120521", ""]


def test_parse_zip_text_head_truncation_and_order(tmp_path):
    """text_head 截断 6000（skill 行为基准，字段名 text_head）；名单外排后、学号有序。"""
    make_zip(tmp_path / "top.zip", {
        "nosid.txt": "a" * 7000,
        "202210120520-张三.txt": "x" * 7000,
        "202210120521-李四.txt": "y" * 10,
    })
    recs = parse_zip(tmp_path / "top.zip", work_dir=tmp_path / "work")
    assert [r.sid for r in recs] == ["202210120520", "202210120521", ""]
    big = recs[0]
    assert big.text_len == 7000
    assert len(big.text_head) == 6000
    assert recs[2].name == "nosid"


def test_parse_zip_custom_id_regex(tmp_path):
    """解析规则可自定义（FR-02）：自备正则抽学号/姓名。"""
    make_zip(tmp_path / "top.zip", {"20220101_小明_期中作业.txt": "内容"})
    recs = parse_zip(tmp_path / "top.zip", id_regex=r"^(\d{8})_(.+?)\.txt",
                     work_dir=tmp_path / "work")
    assert recs[0].sid == "20220101"
    assert recs[0].name == "小明_期中作业"  # 懒惰组命中到 .txt 前（自定义正则语义自负）


def test_parse_zip_missing_file_and_bad_regex_raise(tmp_path):
    """包不存在 / 正则非法 → AppError 明确报错（不静默）。"""
    with pytest.raises(AppError):
        parse_zip(tmp_path / "nope.zip", work_dir=tmp_path)
    make_zip(tmp_path / "ok.zip", {"a.txt": "x"})
    with pytest.raises(AppError):
        parse_zip(tmp_path / "ok.zip", id_regex="(((", work_dir=tmp_path)

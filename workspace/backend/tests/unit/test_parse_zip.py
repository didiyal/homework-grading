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


# ---------- v0.1.1 测试辅助：docx 内嵌图 / docx 外链注入 ----------
_PNG_1PX = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def make_docx_with_media(path, text="正文内容", media: dict[str, bytes] | None = None,
                         extra_entries: dict[str, bytes] | None = None):
    """python-docx 造 docx → 再用 zipfile 手工塞 word/media/* 等条目（测内嵌图用）。"""
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    data = buf.getvalue()
    patch = dict(media or {})
    patch.update(extra_entries or {})
    if patch:
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
            for zi in src.infolist():
                dst.writestr(zi.filename, src.read(zi))
            for name, blob in patch.items():
                dst.writestr(name, blob)
        data = out.getvalue()
    path.write_bytes(data)
    return str(path)


def _media_files(directory) -> list[str]:
    """列出目录下由内嵌图提取产生的文件（命名含 -media- 标记）。"""
    import os

    return sorted(f for f in os.listdir(str(directory)) if "-media-" in f)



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


# ==================== v0.1.1 Step 9：docx 内嵌图提取（FR-V011-01）====================
def test_docx_media_extracted_and_in_file_field(tmp_path):
    """docx 含 word/media/image1.png → 落盘 + rec.file 含该图片 basename。"""
    docx = make_docx_with_media(tmp_path / "src.docx", media={"word/media/image1.png": _PNG_1PX})
    r = build_record("202301001-张三.docx", docx, __import__("re").compile(DEFAULT_ID_RE))
    assert r.parse_note == ""                       # 内嵌图提取不改写 parse_note
    assert len(_media_files(tmp_path)) == 1
    media_name = _media_files(tmp_path)[0]
    assert media_name.startswith("src-media-")
    assert media_name in [n.strip() for n in r.file.split("|")]
    # 主扩展名仍是 docx（图片扩展名不在 EXT_PRIORITY，不抢主文件）
    assert r.ext == ".docx"


def test_docx_multi_media_all_extracted_with_unique_names(tmp_path):
    """同 docx 3 张 media → 三张全落盘，命名带序号不冲突。"""
    docx = make_docx_with_media(tmp_path / "multi.docx", media={
        "word/media/image1.png": _PNG_1PX,
        "word/media/image2.png": _PNG_1PX + b"second",
        "word/media/image3.jpeg": b"\xff\xd8\xff\xe0jpeg-bytes",
    })
    r = build_record("202301002-李四.docx", docx, __import__("re").compile(DEFAULT_ID_RE))
    files = _media_files(tmp_path)
    assert len(files) == 3
    assert len(set(files)) == 3                       # 不撞名
    names = [n.strip() for n in r.file.split("|")]
    assert all(f in names for f in files)


def test_docx_without_media_adds_no_files(tmp_path):
    """无 media 的 docx → 无多余文件产出（防误提取回归）。"""
    docx = make_docx_with_media(tmp_path / "plain.docx")
    r = build_record("202301003-王五.docx", docx, __import__("re").compile(DEFAULT_ID_RE))
    assert _media_files(tmp_path) == []
    assert r.file == "202301003-王五.docx"


def test_two_docx_media_names_prefixed_by_basename(tmp_path):
    """两份不同 basename 的 docx 各有 media → 落盘名带各自 basename 前缀，互不覆盖。"""
    a = make_docx_with_media(tmp_path / "reportA.docx", media={"word/media/image1.png": _PNG_1PX})
    b = make_docx_with_media(tmp_path / "reportB.docx", media={"word/media/image1.png": b"second"})
    ra = build_record("reportA.docx", a, __import__("re").compile(DEFAULT_ID_RE))
    rb = build_record("reportB.docx", b, __import__("re").compile(DEFAULT_ID_RE))
    files = _media_files(tmp_path)
    assert len(files) == 2
    assert any(f.startswith("reportA-media-") for f in files)
    assert any(f.startswith("reportB-media-") for f in files)
    assert ra.file != rb.file


def test_docx_corrupt_media_entry_skipped_no_note_change(tmp_path):
    """损坏 media（目录项 / 空字节）跳过、不抛异常、parse_note 不被改写。"""
    docx = make_docx_with_media(
        tmp_path / "bad.docx", media={"word/media/image1.png": b""},
        extra_entries={"word/media/": b"", "word/media/notes.txt": b"not an image"},
    )
    r = build_record("202301004-赵六.docx", docx, __import__("re").compile(DEFAULT_ID_RE))
    assert r.parse_note == ""
    assert "正文内容" in r.text


def test_docx_oversize_media_skipped_with_note(tmp_path):
    """单图 >20MB → 跳过并留 parse_note 提示（磁盘护栏）。"""
    from app.engine.tools import parse_zip as pz

    big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (pz._MEDIA_MAX_BYTES + 64)
    docx = make_docx_with_media(tmp_path / "big.docx", media={"word/media/image1.png": big})
    r = build_record("202301005-钱七.docx", docx, __import__("re").compile(DEFAULT_ID_RE))
    assert _media_files(tmp_path) == []            # 未落盘
    assert "内嵌图" in r.parse_note                # 留痕提示
    assert "正文内容" in r.text


def test_docx_media_total_cap_stops_extraction(tmp_path, monkeypatch):
    """单文档 media 总量 >100MB → 停止提取（护栏常量可 monkeypatch 便于测试）。"""
    from app.engine.tools import parse_zip as pz

    monkeypatch.setattr(pz, "_MEDIA_TOTAL_MAX", 10)   # 总量上限压到 10 字节
    docx = make_docx_with_media(tmp_path / "many.docx", media={
        "word/media/image1.png": b"0123456789ab",
        "word/media/image2.png": b"0123456789ab",
    })
    r = build_record("202301006-孙八.docx", docx, __import__("re").compile(DEFAULT_ID_RE))
    assert len(_media_files(tmp_path)) <= 1
    assert "内嵌图" in r.parse_note


def test_docx_media_absent_when_python_docx_missing_semantics(tmp_path):
    """无 word/ 包结构的伪 docx → 提取返回空、不抛异常（尽力解析不中断）。"""
    from app.engine.tools.parse_zip import _extract_docx_media

    fake = tmp_path / "fake.docx"
    fake.write_bytes(b"not a zip at all")
    assert _extract_docx_media(str(fake), str(tmp_path)) == []


# ==================== v0.1.1 Step 11：.doc 老格式（FR-V011-03）====================
DOC_FALLBACK_NOTE = "格式:doc(markitdown无法解析,建议另存为docx)"
# Word 97-2003 OLE2 CFB 文件头（签名门判据；桩文件需带此前缀才进入转换路径）
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _make_real_doc(tmp_path, name="legacy.doc"):
    """用本机 soffice 生成一份真实 .doc（无 soffice 时返回 None 供 skipif）。"""
    import shutil
    import subprocess

    soffice = shutil.which("soffice") or (
        r"C:\Program Files\LibreOffice\program\soffice.exe"
        if __import__("os").path.isfile(r"C:\Program Files\LibreOffice\program\soffice.exe") else None
    )
    if not soffice:
        return None
    from docx import Document

    src_docx = tmp_path / "_gen.docx"
    doc = Document()
    doc.add_paragraph("软件工程实验一报告：本实验完成需求分析与用例设计，仓库地址 gitee.com/zhangsan/se-lab")
    doc.save(str(src_docx))
    outdir = tmp_path / "_gen"
    outdir.mkdir(exist_ok=True)
    subprocess.run([soffice, "--headless", "--convert-to", "doc:MS Word 97",
                    "--outdir", str(outdir), str(src_docx)],
                   capture_output=True, timeout=120)
    produced = outdir / "_gen.doc"
    if not produced.is_file():
        return None
    dst = tmp_path / name
    dst.write_bytes(produced.read_bytes())
    return str(dst)


def test_doc_fake_bytes_rejected_by_signature_gate(tmp_path):
    """伪造 .doc（无 OLE2 也无 OOXML）→ 签名门直接落兜底，不调用转换工具。

    必要性（实测）：soffice 对任意字节可能「转换成功」并把原字节当正文吐出；
    若不加签名门，损坏 .doc 会绕过兜底被判可解析（AC-V011-03 判据失效）。
    """
    src = tmp_path / "fake.doc"
    src.write_bytes(b"this is plain text, definitely not a word document")
    r = build_record("202301015-蒋十七.doc", src, __import__("re").compile(DEFAULT_ID_RE))
    assert r.parse_note == DOC_FALLBACK_NOTE
    assert r.text == ""


def test_doc_fallback_when_no_converter(tmp_path, monkeypatch):
    """两工具都不可用（monkeypatch which→None）→ 兜底文案原样保留、不抛异常。

    兜底路径不依赖外部工具，必须始终执行（testing-strategy §1.3 纪律）。
    """
    from app.engine.tools import parse_zip as pz

    monkeypatch.setattr(pz.shutil, "which", lambda name: None)
    monkeypatch.setattr(pz, "_SOFFICE", None)
    monkeypatch.setattr(pz, "_SOFFICE_ABS", None)
    src = tmp_path / "broken.doc"
    src.write_bytes(b"not a real doc either")
    r = build_record("202301007-周九.doc", str(src), __import__("re").compile(DEFAULT_ID_RE))
    assert r.parse_note == DOC_FALLBACK_NOTE
    assert r.text == ""
    assert r.fmt_tag == "格式:doc"
    from app.engine.tools.doc_status import is_capped, doc_status

    assert doc_status(r, "", "编程类", "不联网") == "格式未解析"
    assert is_capped("格式未解析", "不联网") is True


def test_doc_corrupt_with_converter_falls_back(tmp_path, monkeypatch):
    """损坏 .doc + 两只转换工具都可用 → 仍兜底、不抛异常（签名门挡住伪造文件）。"""
    from app.engine.tools import parse_zip as pz

    # 故意不 monkeypatch 工具（本机有 antiword/soffice）——靠 OLE2 签名门拒绝
    src = tmp_path / "corrupt.doc"
    src.write_bytes(b"\x00\x01\x02 garbage bytes")
    r = build_record("202301008-吴十.doc", src, __import__("re").compile(DEFAULT_ID_RE))
    assert r.parse_note == DOC_FALLBACK_NOTE
    assert r.text == ""


@pytest.mark.skipif(
    __import__("shutil").which("antiword") is None,
    reason="本机无 antiword（成功路径用例跳过；兜底路径另有用例始终执行）",
)
def test_doc_via_antiword_text_and_url(tmp_path):
    """antiword 可用（真实工具）→ 正文非空、fmt_tag=格式:doc、仓库链接提取到。"""
    real = _make_real_doc(tmp_path)
    if real is None:
        pytest.skip("本机无 soffice，无法生成真实 .doc 素材（成功路径用例跳过）")
    r = build_record("202301009-郑十一.doc", real, __import__("re").compile(DEFAULT_ID_RE))
    assert r.text.strip()
    assert "格式未解析" not in r.parse_note
    assert r.fmt_tag == "格式:doc"
    assert r.urls and "gitee.com/zhangsan/se-lab" in r.urls[0]


def _make_stub_script(tmp_path, stem: str, body: str) -> str:
    """造可执行桩：写 <stem>.py + <stem>.bat（bat 用 venv python 直跑，避开文件关联）。

    bat 内容按 GBK 写入：Windows cmd 按系统代码页读批处理，而 venv 路径可能含中文
    （本项目路径 `D:\\桌面\\毕业设计\\...`），UTF-8 写入会「系统找不到指定的路径」。
    """
    import sys

    py = tmp_path / f"{stem}.py"
    py.write_text(body, encoding="utf-8")
    bat = tmp_path / f"{stem}.bat"
    bat.write_text(f'@"{sys.executable}" "{py}" %*\r\n', encoding="gbk")
    return str(bat)


def test_doc_antiword_path_with_monkeypatched_stub(tmp_path, monkeypatch):
    """antiword 路可单测：假 antiword 输出正文（GBK 编码，覆盖字节安全解码分支）。

    不依赖本机 antiword：假脚本把预置 GBK 文本写到 stdout。
    """
    payload = "软件工程实验一报告：仓库地址 https://gitee.com/stu/anti"
    stub = _make_stub_script(
        tmp_path, "fake_antiword",
        "import sys\n"
        f"sys.stdout.buffer.write({payload!r}.encode('gbk'))\n",
    )
    from app.engine.tools import parse_zip as pz

    monkeypatch.setattr(pz, "_ANTIWORD", stub)
    src = tmp_path / "stub_anti.doc"
    src.write_bytes(OLE2_MAGIC + b"fake doc bytes")
    r = build_record("202301012-陈十四.doc", str(src), __import__("re").compile(DEFAULT_ID_RE))
    assert "软件工程实验一报告" in r.text          # GBK 字节被正确解码（不出现乱码）
    assert r.fmt_tag == "格式:doc"
    assert "格式未解析" not in r.parse_note
    assert r.urls == ["https://gitee.com/stu/anti"]


def test_doc_antiword_failure_falls_through_to_soffice(tmp_path, monkeypatch):
    """antiword 返回空/失败 → 自动降级 soffice 路（不直接判兜底）。"""
    from docx import Document

    staged = tmp_path / "_s2.docx"
    doc = Document()
    doc.add_paragraph("降级路径正文：https://gitee.com/stu/fallback")
    doc.save(str(staged))

    fail_anti = _make_stub_script(tmp_path, "fail_antiword", "raise SystemExit(9)\n")
    conv = _make_stub_script(
        tmp_path, "conv",
        "import shutil, sys\n"
        "args = sys.argv[1:]\n"
        "outdir = args[args.index('--outdir') + 1]\n"
        f"shutil.copyfile(r'{staged}', outdir + '/conv.docx')\n",
    )
    from app.engine.tools import parse_zip as pz

    monkeypatch.setattr(pz, "_ANTIWORD", fail_anti)
    monkeypatch.setattr(pz, "_SOFFICE", conv)
    src = tmp_path / "fallback.doc"
    src.write_bytes(OLE2_MAGIC + b"fake doc bytes")
    r = build_record("202301013-褚十五.doc", str(src), __import__("re").compile(DEFAULT_ID_RE))
    assert "降级路径正文" in r.text
    assert r.urls == ["https://gitee.com/stu/fallback"]


def test_doc_via_soffice_conversion(tmp_path, monkeypatch):
    """antiword 不可用、soffice 可用（真实工具）→ 转 docx 解析（正文 + 链接）。"""
    real = _make_real_doc(tmp_path)
    if real is None:
        pytest.skip("本机无 soffice，无法生成真实 .doc 素材（成功路径用例跳过）")
    from app.engine.tools import parse_zip as pz

    monkeypatch.setattr(pz, "_ANTIWORD", None)              # 强制走 soffice 路
    r = build_record("202301010-王十二.doc", real, __import__("re").compile(DEFAULT_ID_RE))
    assert r.text.strip()
    assert "格式未解析" not in r.parse_note
    assert r.fmt_tag == "格式:doc"
    assert r.urls and "gitee.com/zhangsan/se-lab" in r.urls[0]


def test_doc_renamed_docx_parsed_as_ooxml(tmp_path, monkeypatch):
    """后缀 .doc 但实为 OOXML 容器（WPS/Word 另存改名，实测李海琦案例）→ 按 docx 链路解析。

    不依赖 antiword/soffice：即便两者都不可用也必须能解析（这是实测数据的主路径）。
    """
    from docx import Document

    from app.engine.tools import parse_zip as pz

    # 构造含仓库链接的 docx，再改名为 .doc
    doc = Document()
    doc.add_paragraph("软件工程实验一报告正文，仓库地址：https://gitee.com/lihaiqi/se-lab")
    real = tmp_path / "202301014-卫十六.doc"
    doc.save(str(real))
    monkeypatch.setattr(pz, "_ANTIWORD", None)
    monkeypatch.setattr(pz, "_SOFFICE", None)

    r = build_record("202301014-卫十六.doc", real, __import__("re").compile(DEFAULT_ID_RE))
    assert "软件工程实验一报告正文" in r.text
    assert r.fmt_tag == "格式:doc"
    assert "格式未解析" not in r.parse_note
    assert r.urls == ["https://gitee.com/lihaiqi/se-lab"]


def test_doc_soffice_path_with_monkeypatched_stub(tmp_path, monkeypatch):
    """soffice 路可单测：用假 soffice 脚本产出 docx，验证走 docx 解析（含链接提取）。

    不依赖本机 LibreOffice（CI/他机可跑）：假脚本把预置 docx 复制成 <outdir>/<stem>.docx。
    """
    from docx import Document

    staged = tmp_path / "_staged.docx"
    doc = Document()
    doc.add_paragraph("软件工程实验报告正文，仓库：https://gitee.com/stu/proj")
    doc.save(str(staged))

    fake_soffice = _make_stub_script(
        tmp_path, "fake_soffice",
        "import shutil, sys\n"
        "args = sys.argv[1:]\n"
        "outdir = args[args.index('--outdir') + 1]\n"
        f"shutil.copyfile(r'{staged}', outdir + '/analytic.docx')\n",
    )
    from app.engine.tools import parse_zip as pz

    monkeypatch.setattr(pz, "_ANTIWORD", None)
    monkeypatch.setattr(pz, "_SOFFICE", fake_soffice)
    src = tmp_path / "stub.doc"
    src.write_bytes(OLE2_MAGIC + b"fake doc bytes")
    r = build_record("202301011-冯十三.doc", str(src), __import__("re").compile(DEFAULT_ID_RE))
    assert "软件工程实验报告正文" in r.text
    assert r.urls == ["https://gitee.com/stu/proj"]
    assert "格式未解析" not in r.parse_note

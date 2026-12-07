"""提交包解析工具（FR-02/14/18）：一份学生提交 zip → 每生一条 SubmissionRecord。

移植自 skill `assignment-grading/scripts/parse_submissions.py`（41 份实测行为基准），
解析逻辑保持一致；接口改造：dict → dataclass SubmissionRecord。

与 skill 的差异（均有意为之，其余逐行对齐）：
- markitdown / OCR 为接口桩（Step 3 未接入）：parse_markdown 一律返回 ''，
  由调用方按 skill 口径标 parse_note；.docx 用 python-docx 真解析（架构 §1 文档解析选型）；
- main()/JSON 落盘不再需要：顶层入口 parse_zip() 直接返回记录列表，
  skill main() 的 6000 截断保留，字段名改为 text_head。

尽力解析口径（FR-02/07）：
- 文件名命中「学号-姓名」即取（默认雨课堂 `学号-姓名@时间戳`，缺 @ 时姓名吃到行尾）；
- 完全无法识别 → sid='' + 文件名临时名，dedup 后排尾部（名单外提交，FR-07）；
- 单文件解析失败不中断整包（FR-14），失败原因写 parse_note 留痕（FR-18）。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field

from app.errors import AppError

# 雨课堂默认 `学号-姓名@时间戳#原名`；有的学生会改名漏掉 @，故 name 组吃到 @ 或行尾皆可
# （移植自 skill parse_submissions.py L19）
DEFAULT_ID_RE = r'^(\d{9,12})-(.+?)(?:@|$)'
# 通用 git 仓库 URL（gitee/github），带 markdown 转义/查询串/blob/tree 等噪声清洗
# （移植自 skill parse_submissions.py L21-24）
URL_RE = re.compile(r'(?:https?://)?(?:www\.)?(gitee|github)\.com/[^\s\)\)\]）】、，,。<>「」“”"]+', re.I)
REPO_RE = re.compile(r'(?:https?://)?(?:www\.)?(gitee|github)\.com/'
                     r'([A-Za-z0-9][\w.-]{0,38})/([A-Za-z0-9][\w.-]{1,80})', re.I)
HOME_RE = re.compile(r'(?:https?://)?(?:www\.)?(gitee|github)\.com/([A-Za-z0-9][\w.-]{2,38})', re.I)
# 报告类扩展名（嵌套 zip 内只提取这些）
REPORT_EXT = ('.docx', '.pdf', '.md', '.markdown', '.txt')
IMG_EXT = ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.tiff', '.tif')
# 正文截断长度：移植自 skill main() 的 text_head 6000 截断（字段名改为 text_head）
TEXT_HEAD_LEN = 6000

# ---------- v0.1.1 Step 9：docx 内嵌图提取护栏（FR-V011-01）----------
# 上限常量集中定义（不散落）：单图 >20MB 跳过；单文档 media 总量 >100MB 停止提取
_MEDIA_MAX_BYTES = 20 * 1024 * 1024
_MEDIA_TOTAL_MAX = 100 * 1024 * 1024
# 条目名前缀（docx 包内图片目录）
_DOCX_MEDIA_PREFIX = 'word/media/'
# 内嵌图提取留痕文案（跳过时写 parse_note 提示；正常提取不改写 parse_note）
_MEDIA_SKIP_NOTE = '内嵌图超限已跳过部分图片'

# ---------- v0.1.1 Step 11：.doc 转换工具探测（模块级缓存，避免每份文档都跑 which）----------
_ANTIWORD = shutil.which('antiword')
_SOFFICE_ABS = r'C:\Program Files\LibreOffice\program\soffice.exe'
_SOFFICE = shutil.which('soffice')
if _SOFFICE is None and os.path.isfile(_SOFFICE_ABS):   # Windows 上 soffice 常不在 PATH
    _SOFFICE = _SOFFICE_ABS
# .doc 转换子进程统一超时（防 soffice 卡死拖住整批）
_DOC_CONVERT_TIMEOUT = 60
# Word 老格式文件签名（OLE2 CFB 复合文档头；Word 97-2003 必以此开头）
# 用于「先确认这确实是 Word 文档」——soffice 对任意字节都可能"转换成功"并吐出
# 原字节当正文，若不设签名门，损坏 .doc 会绕过兜底被判成可解析（AC-V011-03 判据失效）。
_DOC_OLE2_MAGIC = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'


@dataclass
class SubmissionRecord:
    """单生提交记录（parse_zip 的返回单元；doc_status / score 的输入）。

    text     = 全文（合并后）；text_head = text[:6000]（agent 判读用，skill 同口径）；
    url/homepage 为 classify_urls 清洗后的仓库 / 个人主页（None = 无）；
    run_mentions = 运行迹象计数（截图数 / 可执行 / 运行措辞）。
    """
    sid: str
    name: str
    file: str
    ext: str
    fmt_tag: str = ''
    parse_note: str = ''
    text: str = ''
    text_len: int = 0
    urls: list[str] = field(default_factory=list)
    url: str | None = None
    homepages: list[str] = field(default_factory=list)
    homepage: str | None = None
    run_mentions: dict = field(default_factory=lambda: {'screenshot': 0, 'exe': False, 'run_word': False})
    text_head: str = ''  # 由 parse_zip 顶层入口统一截断填充


# ---------- helpers ----------
def fix_name(zi) -> str:
    """zip 内中文文件名修复：按 flag_bits 决定原始编码，再尝试 utf-8/gbk/gb18030。

    移植自 skill parse_submissions.py L29-37 行为基准。
    雨课堂导出用 GBK 文件名（无 UTF-8 flag，zipfile 按 cp437 误解码）→
    重新 encode('cp437') 还原原始字节后再按中文编码解。
    """
    raw = zi.orig_filename.encode('cp437') if not (zi.flag_bits & 0x800) else zi.filename.encode('utf-8')
    for enc in ('utf-8', 'gbk', 'gb18030'):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return zi.filename


# markitdown 转换器接口桩：Step 3 未接入（Step 4 接真 markitdown + vision OCR）
_MD = None
_MD_OCR = None
OCR_ENABLED = False
OCR_MODEL = ''

# ---------- v0.3.0：pdftotext 工具探测（markitdown 桩的 PDF 替代，D-35 加壳前置）----------
# markitdown 未安装导致 PDF 正文恒空（批次 34 实测：马虎 2520 字/杨少杰 17846 字
# 完整报告被误判「文档无文本(疑为纯图片/扫描件)」封顶 60）。改接 pdftotext 子进程
# （Poppler，Windows 上 preinstalled-tools 自带；Linux 上 poppler-utils 常规可装）。
_PDFTOTEXT_ABS = r'C:\Users\Administrator\.zcode\preinstalled-tools\production\bin\pdftotext.EXE'
_PDFTOTEXT = shutil.which('pdftotext')
if _PDFTOTEXT is None and os.path.isfile(_PDFTOTEXT_ABS):
    _PDFTOTEXT = _PDFTOTEXT_ABS


def parse_markdown(path, is_image=False) -> str:
    """非 docx 报告转文本（v0.3.0：PDF 走 pdftotext，其余仍桩返回 ''）。

    历史：本函数原为 markitdown 桩（未安装 → PDF 正文恒空），批次 34 实测两名
    学生（马虎/杨少杰）的完整 PDF 报告被误判「文档无文本」封顶 60。pdftotext
    只提取文本层（扫描件/纯图 PDF 天然返回空，parse_note 语义不变）。
    图片仍由 Step 4 image_understand（vision LLM）承接，此处不做 OCR。
    """
    if is_image:
        return ''  # OCR 未配（image_understand 由 Step 4 的 vision LLM 承接）
    ext = os.path.splitext(path)[1].lower()
    if ext == '.pdf' and _PDFTOTEXT:
        # Windows 版 pdftotext 的 stdout（`-`）模式实测静默返回空（批次 34 调试），
        # 改走「输出到临时文件再读」的文件模式（命令行实测 5847B 正常）。
        out_txt = os.path.splitext(path)[0] + '.pdftotext.txt'
        ok, _ = _run_tool([_PDFTOTEXT, '-layout', path, out_txt])
        try:
            if ok and os.path.isfile(out_txt):
                with open(out_txt, 'r', encoding='utf-8', errors='ignore') as fh:
                    return fh.read()
            if ok and os.path.isfile(out_txt):
                with open(out_txt, 'r', encoding='gbk', errors='ignore') as fh:
                    return fh.read()
        finally:
            try:
                os.remove(out_txt)
            except OSError:
                pass
        return ''
    return ''


def _extract_docx_links(path) -> list[str]:
    """提取 docx 内全部超链接目标 URL（2026-11-19 新增，仓库链接误判修复）。

    背景：学生常把仓库地址写成 Word 超链接（老式 HYPERLINK 字段或新式 rels 外链），
    两类目标 URL 都不在可见文本里——python-docx 的 p.text / markitdown 转换均只拼
    显示文本（实测周子皓案例：『六、仓库地址 周子皓/软件工程』，gitee.com/reetatd/...
    完全丢失 ⇒ urls=[] ⇒ 误判「有报告·无仓库」封顶）。双路提取：
    1. word/document.xml 的 instrText 老式字段（HYPERLINK "url"）；
    2. word/_rels/document.xml.rels 的新式外链（Target + TargetMode=External）。
    返回原始 URL 列表（去重保序；交给 classify_urls 清洗分类）。
    """
    urls: list[str] = []
    try:
        with zipfile.ZipFile(path) as z:
            try:
                xml = z.read('word/document.xml').decode('utf-8', errors='ignore')
            except KeyError:
                return urls
            # 老式字段超链接：instrText 里的 HYPERLINK "url"（&quot; 是 XML 转义引号）
            for instr in re.findall(r'<w:instrText[^>]*>([^<]*)</w:instrText>', xml):
                m = re.match(r'\s*HYPERLINK\s+&quot;([^&]+)&quot;', instr) or \
                    re.match(r'\s*HYPERLINK\s+"([^"]+)"', instr)
                if m and m.group(1).startswith('http'):
                    urls.append(m.group(1))
            # 新式外链：rels Target + External
            try:
                rels = z.read('word/_rels/document.xml.rels').decode('utf-8', errors='ignore')
                urls.extend(
                    t for t in re.findall(r'Target="([^"]+)"', rels) if t.startswith('http')
                )
            except KeyError:
                pass
    except Exception:
        return []
    # 去重保序（同链接可能同时出现在字段与 rels）
    return list(dict.fromkeys(urls))


def _extract_docx_media(path, out_dir, skipped: list | None = None) -> list[str]:
    """提取 docx 内嵌图片（word/media/*）落盘到 out_dir，返回落盘绝对路径列表（FR-V011-01）。

    背景：学生把运行截图/流程图贴进 Word，图片存在包内 word/media/*，正文抽取
    （python-docx p.text / 超链接补录）完全看不到 → vision 链路筛不到图（架构 §3.1）。
    落盘位置 = docx 所在目录（即 _extracted/），与独立图片文件同层——
    planner._image_paths 从 rec.file 拆 basename 后同目录即可定位，下游零改动。

    命名 `<docx basename 去扩展名>-media-<序号><原扩展名>`：同生多份 docx 天然去重，
    同 docx 内按包内条目序号递增。序号从 1 起，顺序按 zip 条目名排序保证确定性。

    护栏（架构 §3.2）：单图 >_MEDIA_MAX_BYTES 跳过；单文档 media 总量 >_MEDIA_TOTAL_MAX
    停止提取。发生跳过时往 skipped 列表追加标记（调用方据此补 parse_note 提示）。

    **异常全部吞掉返回 []**：包结构异常/图片损坏/磁盘写失败都只跳过，不改 parse_note、
    不中断该生批改（parse_zip「尽力解析不中断」原则）。
    """
    stem = os.path.splitext(os.path.basename(path))[0]
    saved: list[str] = []
    total = 0
    seq = 0
    try:
        with zipfile.ZipFile(path) as z:
            names = sorted(
                n for n in z.namelist()
                if n.startswith(_DOCX_MEDIA_PREFIX) and not n.endswith('/')
            )
            for name in names:
                try:
                    info = z.getinfo(name)
                except KeyError:
                    continue
                size = int(getattr(info, 'file_size', 0) or 0)
                if size <= 0:
                    continue                                  # 空条目/目录：跳过
                if size > _MEDIA_MAX_BYTES:
                    if skipped is not None:
                        skipped.append(name)                  # 单图超限：跳过并留痕
                    continue
                if total + size > _MEDIA_TOTAL_MAX:
                    if skipped is not None:
                        skipped.append(name)                  # 总量超限：停止提取并留痕
                    break
                ext = os.path.splitext(name)[1].lower()
                seq += 1
                target = os.path.join(out_dir, f'{stem}-media-{seq}{ext}')
                try:
                    with z.open(name) as src, open(target, 'wb') as dst:
                        dst.write(src.read())
                except Exception:
                    # 写失败/图片损坏：清掉半截产物后跳过（不抛）
                    try:
                        if os.path.isfile(target):
                            os.remove(target)
                    except Exception:
                        pass
                    seq -= 1
                    continue
                total += size
                saved.append(os.path.abspath(target))
    except Exception:
        return []          # 包结构异常：整段放弃（尽力解析不中断）
    return saved


def _decode_bytes(raw) -> str:
    """子进程输出字节安全解码：先 utf-8，再 gbk / gb18030（v0.1.0 既有坑：GBK 环境编码）。

    返回首个成功解码结果；全失败返回 utf-8(errors='ignore') 的半成品（尽力解析）。
    """
    if not raw:
        return ''
    for enc in ('utf-8', 'gbk', 'gb18030'):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode('utf-8', errors='ignore')


def _run_tool(cmd, timeout=_DOC_CONVERT_TIMEOUT):
    """执行转换工具子进程：返回 (ok, stdout_bytes)，任何异常/超时 → (False, b'')。

    统一走 capture_output + 超时（防外部工具卡死拖住整批）；不检查 stderr 文案
    （不同版本措辞不同，只以「产物/退出码 + 是否有输出」为准）。
    """
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except Exception:
        return False, b''
    if proc.returncode != 0:
        return False, proc.stdout or b''
    return True, proc.stdout or b''


def _is_docx_zip(path) -> bool:
    """探测「后缀 .doc 实为 OOXML(docx) 容器」的改名文件（PK 头 + word/document.xml）。

    实测（批次 26 李海琦）：学生用 WPS/Word 另存时把 docx 改名成 .doc，
    文件头是 PK\x03\x04、包内含 word/document.xml——antiword 会直接报
    「is not a Word Document」。这类文件能被 python-docx 完整解析（含超链接/内嵌图），
    比走 soffice 转换更快更稳（soffice 在某些机器上不可用）。
    """
    try:
        with zipfile.ZipFile(path) as z:
            return 'word/document.xml' in z.namelist()
    except Exception:
        return False


def _is_doc_ole2(path) -> bool:
    """探测「确实是 Word 97-2003 老格式」：文件头为 OLE2 CFB 魔数（D0CF11E0...）。

    必要性（实测）：soffice 对任意字节文件常报「转换成功」并把原字节当正文吐出，
    若不加签名门，损坏/伪造的 .doc 会绕过兜底被判「可解析」，AC-V011-03 的
    「损坏 doc 回退格式未解析」判据随之失效。签名门同时避免 antiword 白跑一趟。
    """
    try:
        with open(path, 'rb') as f:
            return f.read(8) == _DOC_OLE2_MAGIC
    except Exception:
        return False


def _parse_docx_zip(path, out_dir) -> tuple[str, list[str], list[str]]:
    """把「改名 .doc 的 docx」按 docx 链路解析：正文 + 超链接补录 + 内嵌图提取。

    返回 (text, media_files, skipped_media)；与 build_record 的 .docx 分支同口径。
    """
    text = _parse_docx(path)
    links = _extract_docx_links(path)
    if links:
        text = (text + '\n' if text.strip() else '') + '\n'.join(f'链接: {u}' for u in links)
    skipped: list[str] = []
    media_files = _extract_docx_media(path, out_dir, skipped)
    return text, media_files, skipped


def _parse_doc_via_antiword(path) -> str:
    """antiword 提取 .doc 纯文本（FR-V011-03 第一级：最轻，无临时产物）。失败返回 ''。"""
    if not _ANTIWORD:
        return ''
    ok, out = _run_tool([_ANTIWORD, path])
    if not ok:
        return ''
    return _decode_bytes(out).strip()


def _parse_doc_via_soffice(path) -> tuple[str, str | None]:
    """soffice 把 .doc 转成 docx，再走既有 docx 链路（含超链接 + 内嵌图）。

    返回 (text, docx_path)：docx_path 非空表示转换成功（调用方据此继续提取内嵌图）。
    临时目录设在 docx 同目录下的 _docconv/ 子目录（架构 §4：批次删除时随目录清理）。
    失败（工具缺失/超时/找不到产物）返回 ('', None)。
    """
    if not _SOFFICE:
        return '', None
    src_dir = os.path.dirname(os.path.abspath(path))
    out_dir = os.path.join(src_dir, '_docconv')
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception:
        return '', None
    _run_tool([_SOFFICE, '--headless', '--convert-to', 'docx',
               '--outdir', out_dir, path])
    # 不直接以退出码判失败：不同版本 soffice 在部分字体/宏警告下仍会返回非零码，
    # 但只要产物 docx 落地且能解析出正文即为成功（以产物为准，更稳）。
    # 产物名通常同名换扩展名，但 soffice 可能改名/加后缀——按 stem 模糊匹配兜底
    stem = os.path.splitext(os.path.basename(path))[0]
    try:
        produced = sorted(
            n for n in os.listdir(out_dir)
            if n.lower().endswith('.docx') and (n.startswith(stem) or not stem)
        )
    except Exception:
        return '', None
    if not produced:
        # 极端兜底：目录里唯一一个新 docx 也算（避免 stem 判定过严导致白白丢弃）
        try:
            produced = [n for n in os.listdir(out_dir) if n.lower().endswith('.docx')]
        except Exception:
            return '', None
    if not produced:
        return '', None
    docx_path = os.path.join(out_dir, produced[0])
    text = _parse_docx(docx_path)
    links = _extract_docx_links(docx_path)
    if links:
        text = (text + '\n' if text.strip() else '') + '\n'.join(f'链接: {u}' for u in links)
    return text, docx_path


def _parse_docx(path) -> str:
    """docx 真解析（python-docx）：段落 + 表格单元格拼接为纯文本。

    Step 3 新增（skill 用 markitdown 转 docx→markdown，本卡以 python-docx 承接，
    架构 §1「markitdown + python-docx」选型）；Step 4 接真 markitdown 后可整体替换。
    解析失败返回 ''（由调用方标「文档无文本」），不抛错——FR-14 不中断。
    """
    try:
        from docx import Document
        doc = Document(path)
        parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        for tbl in doc.tables:
            for row in tbl.rows:
                cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                if cells:
                    parts.append(' '.join(cells))
        return '\n'.join(parts)
    except Exception:
        return ''


def classify_urls(raw_urls):
    """清洗并分类 URL：还原 markdown 转义、去 query/fragment/blob/tree。

    移植自 skill parse_submissions.py L92-121 行为基准。
    返回 (repos, homepages)：
      repos      = owner/repo 仓库地址（可克隆核查）；
      homepages  = 仅 owner 的个人主页（学生常误填，非仓库）。
    """
    repos, homes = [], []
    seen_r, seen_h = set(), set()
    for raw in raw_urls:
        u = raw.strip()
        u = re.sub(r'\\([_\.*`~\-])', r'\1', u)          # \_ \. 等 markdown 转义还原
        u = u.split('?')[0].split('#')[0]
        u = u.rstrip('.,;:)]）】》」』*/=+')
        # 去掉 /blob/xxx /tree/xxx 这类路径段
        u = re.sub(r'/(blob|tree)/[^/]+', '', u, flags=re.I)
        m = REPO_RE.match(u)
        if m:
            dom, owner, repo = m.group(1).lower(), m.group(2), m.group(3)
            repo = repo[:-4] if repo.lower().endswith('.git') else repo
            key = f"{dom}.com/{owner}/{repo}"
            if key not in seen_r:
                seen_r.add(key)
                repos.append(f"https://{key}")
            continue
        mh = HOME_RE.match(u)
        if mh:
            dom, owner = mh.group(1).lower(), mh.group(2)
            key = f"{dom}.com/{owner}"
            if key not in seen_h:
                seen_h.add(key)
                homes.append(f"https://{key}")
    return repos, homes


def run_signals(text) -> dict:
    """通用「运行迹象」计数，供评分判定可运行分时参考。

    移植自 skill parse_submissions.py L124-131 行为基准。
    """
    low = text.lower()
    return {
        'screenshot': len(re.findall(r'!\[|截图|运行结果|效果|mmexport|\.png|\.jpg|\.jpeg', text, re.I)),
        'exe': bool(re.search(r'\.exe|可执行|打包', low)),
        'run_word': bool(re.search(r'运行|可运行|成功运行|测试通过|试玩|正常运行', text)),
    }


def read_report_files(dir_path) -> str:
    """读取目录下所有报告类文件，返回拼接文本（嵌套 zip 解包后用）。

    移植自 skill parse_submissions.py L134-149：docx/pdf 走转换器；
    本卡 docx 改走 python-docx 真解析（_parse_docx），pdf 走 markitdown 桩（返回 ''）。
    """
    parts = []
    for f in sorted(os.listdir(dir_path)):
        fp = os.path.join(dir_path, f)
        if not os.path.isfile(fp):
            continue
        ext = os.path.splitext(f)[1].lower()
        if ext == '.docx':
            parts.append(_parse_docx(fp))
        elif ext == '.pdf':
            parts.append(parse_markdown(fp))
        elif ext in ('.md', '.markdown', '.txt'):
            try:
                parts.append(open(fp, 'r', encoding='utf-8', errors='ignore').read())
            except Exception:
                pass
    return '\n'.join(parts)


# ---------- 主流程 ----------
def extract_top(zip_path, dest_dir) -> list[tuple[str, str]]:
    """解压顶层文件（跳 .json / . 开头 / 系统杂物），返回 [(basename, abspath)]。

    移植自 skill parse_submissions.py L153-167 行为基准。
    顶层按 basename 平铺（雨课堂顶层即学生文件）；同名 basename 后写覆盖先写（skill 同口径）。
    """
    out = []
    with zipfile.ZipFile(zip_path) as z:
        for zi in z.infolist():
            if zi.is_dir():
                continue
            base = os.path.basename(fix_name(zi))
            if not base or base.startswith('.') or base.lower().endswith('.json'):
                continue
            fp = os.path.join(dest_dir, base)
            with z.open(zi) as src, open(fp, 'wb') as dst:
                dst.write(src.read())
            out.append((base, fp))
    return out


def build_record(base, path, id_re) -> SubmissionRecord:
    """单个顶层文件 → 一条记录。parse_note 记录「为何文本为空/异常」的具体原因（FR-18 留痕）。

    移植自 skill parse_submissions.py L170-243 行为基准，分支次序与措辞逐条对齐：
    嵌套 zip → REPORT_EXT 提取；纯图片 → OCR 未配标注；docx/pdf 无文本 → 标注；
    markitdown 兜底（本卡为桩）→ 格式原因标注。
    """
    m = id_re.match(base)
    sid = m.group(1) if m else ''
    name = m.group(2) if m else os.path.splitext(base)[0]  # 未命中正则 → 文件名临时名（FR-02 尽力解析）
    ext = os.path.splitext(base)[1].lower()
    fmt_tag, text, parse_note = '', '', ''
    media_files: list[str] = []   # v0.1.1：内嵌图落盘路径（docx / .doc→docx 分支填充）

    if ext == '.zip':
        fmt_tag = '格式:zip'
        sub_dir = os.path.join(os.path.dirname(path), os.path.splitext(base)[0] + '_unz')
        os.makedirs(sub_dir, exist_ok=True)
        try:
            with zipfile.ZipFile(path) as zz:
                for szi in zz.infolist():
                    if szi.is_dir():
                        continue
                    full = fix_name(szi)
                    sb = os.path.basename(full)
                    if not sb or sb.startswith('.') or '/.git/' in full or sb == '.git':
                        continue  # 跳 .git / 系统杂物
                    sext = os.path.splitext(sb)[1].lower()
                    if sext in REPORT_EXT:
                        with zz.open(szi) as src, open(os.path.join(sub_dir, sb), 'wb') as dst:
                            dst.write(src.read())
            text = read_report_files(sub_dir)
            if not text.strip():
                parse_note = '压缩包内无可读报告'
        except Exception:
            parse_note = '压缩包损坏/无法解压'
    elif ext in IMG_EXT:
        fmt_tag = f'格式:{ext[1:]}'
        if OCR_ENABLED:  # Step 3 恒 False：OCR 由 Step 4 image_understand 承接
            text = parse_markdown(path, is_image=True)
            parse_note = '图片(已OCR)' if text.strip() else '图片(OCR无结果)'
            text = text.strip()
        else:
            parse_note = '图片(未配OCR模型,未解析)'
    elif ext in ('.docx', '.pdf'):
        fmt_tag = '格式:pdf' if ext == '.pdf' else ''
        # docx → python-docx 真解析；pdf → markitdown 桩（Step 3 恒空，Step 4 接真）
        text = _parse_docx(path) if ext == '.docx' else parse_markdown(path)
        if ext == '.docx':
            # 超链接目标 URL 补录（2026-11-19 仓库链接误判修复）：p.text/转换器均只拼
            # 显示文本，HYPERLINK 目标 URL 会整体丢失——追加为「链接: url」行，
            # 让 URL_RE 照常提取（正常态判定依赖仓库 URL 存在）。
            links = _extract_docx_links(path)
            if links:
                text = (text + '\n' if text.strip() else '') + '\n'.join(
                    f'链接: {u}' for u in links
                )
            # 内嵌图提取（v0.1.1 FR-V011-01）：word/media/* 落盘到同目录，
            # basename 并入 file 字段 → planner._image_paths 即可筛到并交 vision。
            skipped_media: list[str] = []
            media_files = _extract_docx_media(path, os.path.dirname(path) or '.', skipped_media)
            if skipped_media:
                parse_note = _MEDIA_SKIP_NOTE
        if not text.strip():
            parse_note = parse_note or '文档无文本(疑为纯图片/扫描件)'
            text = ''
    elif ext == '.doc':
        # v0.1.1 FR-V011-03：老格式 .doc 转换优先、失败兜底
        # ⓿ 改名 docx 嗅探（WPS/Word 另存为 .doc 实为 OOXML 容器，实测存在）
        # ① antiword 纯文本（最轻，无临时产物）
        # ② soffice --convert-to docx → 走 docx 全套能力（超链接 + 内嵌图）
        # ③ 都不可用/失败 → 沿用原兜底文案（措辞保持不变，既有断言依赖）
        fmt_tag = '格式:doc'
        renamed_docx = _is_docx_zip(path)      # 只探测一次（避免重复开包）
        ole2_doc = _is_doc_ole2(path)          # 真老格式签名（OLE2 CFB）
        if renamed_docx:
            text, media_files, _skipped = _parse_docx_zip(path, os.path.dirname(path) or '.')
            if _skipped:
                parse_note = _MEDIA_SKIP_NOTE
            if not text.strip():
                # 与 .docx 分支同口径：容器可读但无正文（疑纯图片/扫描件）
                parse_note = parse_note or '文档无文本(疑为纯图片/扫描件)'
        elif ole2_doc:
            text = _parse_doc_via_antiword(path)
            if not text.strip():
                text, docx_path = _parse_doc_via_soffice(path)
                if docx_path and text.strip():
                    # 转换出的 docx 参与内嵌图提取（与独立 docx 提交同路径能力）
                    skipped_media: list[str] = []
                    media_files = _extract_docx_media(
                        docx_path, os.path.dirname(path) or '.', skipped_media
                    )
                    if skipped_media:
                        parse_note = _MEDIA_SKIP_NOTE
        # 既非 OOXML 亦非 OLE2 → 损坏/伪造文件：不调转换工具，直接落兜底（AC-V011-03）
        if not text.strip():
            parse_note = '格式:doc(markitdown无法解析,建议另存为docx)'
            text = ''
    elif ext in ('.md', '.markdown', '.txt'):
        try:
            text = open(path, 'r', encoding='utf-8', errors='ignore').read()
        except Exception:
            text = ''
    else:
        # 兜底：.doc/.wps/.odt/.7z 等 — 交给 markitdown（本卡为桩），取不到就标具体格式原因
        fmt_tag = f'格式:{ext[1:]}' if ext else ''
        text = parse_markdown(path)
        if not text.strip():
            parse_note = f'格式:{ext[1:]}(markitdown无法解析,建议另存为docx)' if ext else '无法解析'
            text = ''

    # 正文内提取仓库 / 主页 URL（清洗去噪后去重）
    repos, homes = classify_urls(mm.group(0) for mm in URL_RE.finditer(text))

    # 内嵌图 basename 并入 file 字段（' | ' 连接口径与 merge_records 一致）：
    # merge_records 自然把图片 basename 带进合并记录，planner._image_paths 据此定位。
    # 图片扩展名不在 EXT_PRIORITY → 主扩展名仍取 docx（安全，不抢主文件）。
    file_field = base
    if media_files:
        media_names = [os.path.basename(p) for p in media_files]
        file_field = ' | '.join([base] + media_names)

    return SubmissionRecord(
        sid=sid,
        name=name,
        file=file_field,
        ext=ext,
        fmt_tag=fmt_tag,
        parse_note=parse_note,
        text=text,
        text_len=len(text),
        urls=repos,
        url=repos[0] if repos else None,
        homepages=homes,
        homepage=homes[0] if homes else None,
        run_mentions=run_signals(text),
    )


# 主文件优先级：同生多份合并时按此取主扩展名（docx > pdf > md > txt）
# 移植自 skill parse_submissions.py L246
EXT_PRIORITY = {'.docx': 0, '.pdf': 1, '.md': 2, '.markdown': 3, '.txt': 4}


def merge_records(sid, recs: list[SubmissionRecord]) -> SubmissionRecord:
    """把同一学号的多条记录合并成一条（雨课堂常见：content.txt 放仓库 URL + docx 放报告）。

    移植自 skill parse_submissions.py L249-287 行为基准：
    URL 并集（去重保序）、文本按长度降序拼接（长文本优先占据正文头部 = FR-18 取正文最长）、
    fmt_tag/parse_note 去重合并、主扩展名按 EXT_PRIORITY、运行迹象累加。
    """
    if len(recs) == 1:
        return recs[0]
    urls: list[str] = []
    homes: list[str] = []
    for r in recs:
        for u in (r.urls or []):
            if u not in urls:
                urls.append(u)
        for h in (r.homepages or []):
            if h not in homes:
                homes.append(h)
    # 长文本优先，让报告正文占据 text_head 头部
    texts = sorted((r.text for r in recs if r.text), key=len, reverse=True)
    merged_text = '\n\n'.join(texts)
    fmt_tags = ' | '.join(dict.fromkeys(r.fmt_tag for r in recs if r.fmt_tag))
    notes = ' | '.join(dict.fromkeys(r.parse_note for r in recs if r.parse_note))
    primary = min(recs, key=lambda r: EXT_PRIORITY.get(r.ext, 9))
    rm = {'screenshot': 0, 'exe': False, 'run_word': False}
    for r in recs:
        s = r.run_mentions or {}
        rm['screenshot'] += int(s.get('screenshot', 0) or 0)
        rm['exe'] = bool(rm['exe']) or bool(s.get('exe'))
        rm['run_word'] = bool(rm['run_word']) or bool(s.get('run_word'))
    return SubmissionRecord(
        sid=sid,
        name=recs[0].name,
        file=' | '.join(r.file for r in recs),
        ext=primary.ext,
        fmt_tag=fmt_tags,
        parse_note=notes,
        text=merged_text,
        text_len=len(merged_text),
        urls=urls,
        url=urls[0] if urls else None,
        homepages=homes,
        homepage=homes[0] if homes else None,
        run_mentions=rm,
    )


def dedup(records: list[SubmissionRecord]) -> list[SubmissionRecord]:
    """按学号合并：同一学生的多个文件（如 content.txt + docx）合并为一条，URL 取并集、文本拼接。

    移植自 skill parse_submissions.py L290-300 行为基准：
    无学号（未命中正则）不参与合并，追加在尾部（名单外提交，FR-07）。
    """
    by_sid: dict[str, list[SubmissionRecord]] = {}
    nosid: list[SubmissionRecord] = []
    for r in records:
        if not r.sid:
            nosid.append(r)
            continue
        by_sid.setdefault(r.sid, []).append(r)
    out = [merge_records(sid, recs) for sid, recs in by_sid.items()]
    out.extend(nosid)
    return out


def parse_zip(zip_path, id_regex: str = DEFAULT_ID_RE, work_dir=None) -> list[SubmissionRecord]:
    """顶层入口：一份学生提交 zip → list[SubmissionRecord]（尽力解析，不中断）。

    - id_regex：文件名抽「学号-姓名」的正则（FR-02 解析规则可自定义），默认雨课堂格式；
    - work_dir：解压临时目录，默认压缩包旁 _extracted/（skill 同口径）；
    - 未命中正则 → sid='' + 文件名临时名，dedup 后排尾部（FR-07 名单外）；
    - 返回按「有学号在前（按学号排序）、无学号排后」的确定性顺序。
    """
    zip_path = os.path.abspath(str(zip_path))
    if not os.path.isfile(zip_path):
        raise AppError('submissions_zip_not_found', f'提交压缩包不存在: {zip_path}', status_code=404)
    try:
        id_re = re.compile(id_regex)
    except re.error as e:
        raise AppError('invalid_id_regex', f'学号解析正则非法: {e}') from e

    # 解压临时目录：默认压缩包旁 _extracted/（移植自 skill main() 的 work-dir 默认口径）
    work_dir = work_dir or os.path.join(os.path.dirname(zip_path), '_extracted')
    os.makedirs(work_dir, exist_ok=True)

    top = extract_top(zip_path, work_dir)
    records = [build_record(base, fp, id_re) for base, fp in top]
    records = dedup(records)

    # 移植自 skill main()：全文裁剪保留 head 给 agent 判读（避免下游 prompt 过大），字段名 text_head
    for r in records:
        r.text_head = r.text[:TEXT_HEAD_LEN]

    # nosid（名单外/未识别）排后；其余按学号+姓名排序保证确定性
    records.sort(key=lambda r: (not r.sid, r.sid, r.name))
    return records

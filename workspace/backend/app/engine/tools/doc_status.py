"""「文档情况」维度判定工具（FR-15）：提交构成 + 合规性 + 相关性，可复用判定模块。

移植自 skill `assignment-grading/scripts/doc_status.py`（41 份实测行为基准），
判定逻辑与取值措辞原样保留；接口按 architecture §3.3 拆层：

  base_status(rec, text, topic_kws=None)      通用判定集（所有品类）：
                                              格式未解析 / 仅仓库URL / 仅图片 / 内容极少 / 内容不相关
  category_status(status_args, atype, rec)    品类追加判定（注册表 dict，按 assignment_type 查）
  doc_status(rec, text, assignment_type, repo_check, topic_kws)  组合入口（兼容签名）
  is_normal(status, mode)                     按 mode 判正常态（决定是否进复核清单）
  is_capped(status, mode)                     按 mode 判是否封顶基础分（v0.1.1 与判定态解耦）

repo_check 必须显式传 '联网' / '不联网' / '报告类'（坑 #20：禁用布尔——
41 份批次实测事故：布尔误传导致全员误判「仓库不可达」封顶）。

「内容不相关」归通用集的依据：skill 原实现中该判定位于 mode 分支之前，
对编程类与报告类同样生效（拆层时保持行为一致，勿移进品类分支）。

取值语义（与 skill docstring 严格对应）：
  正常（可继续加分）：
    联网  ：报告+仓库
    不联网：报告+仓库 / 报告+仓库(未核验)
    报告类：有报告 / 有报告(+仓库)
  非正常（封顶基础分 → 异常标注、整行高亮）：
    仅仓库URL / 仅图片 / 格式未解析 / 内容极少 / 内容不相关   ← 通用集
    有报告·无仓库 / 有报告·仅主页 / 有报告·仓库不可达          ← 编程类追加
  非正常但**不封顶**（v0.1.1 FR-V011-02：异常进复核清单，但按报告质量正常打分）：
    有报告·无仓库地址   ← 编程类·不联网，且报告原始篇幅达「中等」及以上（见下）

「有报告·无仓库地址」的判别口径（v0.1.1，2026-11-20 实测校正）：
  编程类·不联网 + 无 repo 无 homepage 时，按 length_tier(text_len) 再拆两档：
    中等/充实（原始 text_len ≥800）→ 有报告·无仓库地址（不封顶）
    简短/空  （原始 text_len <800） → 有报告·无仓库（封顶）
  ★ 阈值口径必须是**原始 text_len（含 URL/HTML 噪声）**，不是 strip_to_body 后的
    中文字符数。实测依据：批次 26 覃祯獒 text_len=2823、剥净后中文仅 746，
    若用中文字符数判则会继续误封顶，与「报告完整、仅漏地址」的事实相反。
    阈值复用 length_tier 一处（改阈值只改该函数，判定语义自动跟随）。

三个判定陷阱（实战踩过，勿回退——移植自 skill docstring）：
  1. 用【中文字符数】判「有没有写报告」，不用字符长度。cn<10 ⇒ 没写。
  2. 【正文优先于图片】。合并记录可能同时有 txt+jpg——先看剥净后的正文；
     仅当正文空且无 URL 时才判「仅图片」。
  3. 相关性检测默认开：正文中文≥10 且零特征词 ⇒ 内容不相关
     （v2 起 200 字下限废除——10–200 字的无关短文同样判不相关）。
"""
from __future__ import annotations

import re

CN_RE = re.compile(r'[一-鿿]')
IMG_EXT = ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.tif', '.tiff')

# 正常态集合（is_normal 用；取值与 doc_status 返回值严格对应——移植自 skill L67-70）
NORMAL_CODE = {'报告+仓库'}                    # 编程类·联网 正常态
NORMAL_NC = {'报告+仓库', '报告+仓库(未核验)'}   # 编程类·不联网 正常态
NORMAL_REPORT = {'有报告', '有报告(+仓库)'}      # 报告类 正常态

# repo_check 合法模式枚举（坑 #20：显式枚举，禁布尔）
REPO_CHECK_MODES = ('联网', '不联网', '报告类')

# v0.1.1 FR-V011-02：非正常但**不封顶**的判定档（唯一例外集，is_capped 单源用）
# 「有报告·无仓库地址」= 报告成立但漏写仓库地址：进复核清单提示老师核对，不压基础分。
_NOT_CAPPED = {'有报告·无仓库地址'}

# 篇幅达「中等」及以上的档位（length_tier 返回值口径）——用于「报告是否实质成立」
_SUBSTANTIAL_TIERS = {'中等', '充实'}


def strip_to_body(text) -> str:
    """剥掉 URL / HTML 标签 / markdown 图片 / 空白 后的纯正文（用于判「实质内容」）。

    移植自 skill doc_status.py L73-78 行为基准。
    """
    t = re.sub(r'https?://\S+', '', text or '')
    t = re.sub(r'<[^>]+>', '', t)
    t = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', t)
    return re.sub(r'\s+', '', t)


def length_tier(tlen) -> str:
    """报告篇幅档位（按原文长度，含 URL/HTML 噪声）。返回 充实/中等/简短/空。

    移植自 skill doc_status.py L81-90 行为基准。
    """
    tlen = int(tlen or 0)
    if tlen >= 3000:
        return '充实'
    if tlen >= 800:
        return '中等'
    if tlen > 0:
        return '简短'
    return '空'


def report_depth(tlen, screenshots=0) -> int:
    """报告深度加分档位（默认实现，0–20）：篇幅档 + 截图数。agent 可改阈值/封顶。

    移植自 skill doc_status.py L93-112 行为基准。
    """
    tlen = int(tlen or 0)
    if tlen >= 5000:
        r = 20
    elif tlen >= 3000:
        r = 17
    elif tlen >= 1800:
        r = 14
    elif tlen >= 1000:
        r = 11
    elif tlen >= 500:
        r = 8
    elif tlen >= 200:
        r = 5
    elif tlen > 0:
        r = 3
    else:
        r = 0
    return r + min(3, int(screenshots or 0))


def _require_mode(repo_check) -> str:
    """校验 repo_check 为显式枚举（坑 #20 回归：布尔/其他值直接报错，测试覆盖此误用）。"""
    if repo_check not in REPO_CHECK_MODES:
        raise ValueError(
            f"repo_check 必须显式传 {REPO_CHECK_MODES} 之一（禁布尔，坑 #20），实收: {repo_check!r}"
        )
    return repo_check


def base_status(rec, text, topic_kws=None) -> str | None:
    """通用判定集（architecture §3.3 左半）：所有品类共用，不看仓库维度。

    移植自 skill doc_status() 的通用分支（L142-151）：
      格式未解析 → cn<10 分支（有URL/主页→仅仓库URL / 有图→仅图片 / 无→内容极少）
      → 内容不相关（中文≥10 且零特征词；位于 mode 分支之前，对全品类生效）。
    topic_kws 为 None/[] 时不检测相关性（skill 同口径）。
    返回 None = 通用集通过（正文成立且相关），交给品类层追加判定。
    """
    note = rec.get('parse_note') or ''
    fmt_unparsed = 'markitdown无法解析' in note
    has_image = ('图片' in note) or (rec.get('ext', '').lower() in IMG_EXT)
    body = strip_to_body(text)
    cn = len(CN_RE.findall(body))             # 中文字符数（正经报告必 ≫10）

    if fmt_unparsed:
        return '格式未解析'
    if cn < 10:
        # 正文中文<10字 = 没写报告：有链接→仅仓库URL；有图片→仅图片；再否则→内容极少
        if rec.get('url') or rec.get('homepage'):
            return '仅仓库URL'
        return '仅图片' if has_image else '内容极少'
    # 有正文：中文≥10 且无任何本实验特征词 → 内容不相关（v2：废除 200 字下限）
    if topic_kws and not any(re.search(k, text, re.I) for k in topic_kws):
        return '内容不相关'
    return None


# 品类追加判定注册表（architecture §3.3）：新品类在此登记专属 handler，通用集不动（FR-15 扩展点）
_CATEGORY_REGISTRY = {
    '编程类': '_code_category_status',
    '报告类': '_report_category_status',
}


def category_status(status_args, assignment_type, rec) -> str | None:
    """品类追加判定（architecture §3.3 右半）：按 assignment_type 查注册表 dict。

    status_args = dict(text=..., repo_check=...)（通用集通过后由 doc_status 组装；
    相关性已归通用集，此处只判仓库维度）；
    未注册品类（含 assignment_type 为空）返回 None = 无追加判定，落 doc_status 兜底「有报告」。
    """
    handler_name = _CATEGORY_REGISTRY.get(assignment_type)
    if handler_name is None:
        return None  # 未注册品类：无品类追加判定（FR-15 判定架构可扩展点）
    handler = globals()[handler_name]
    return handler(status_args, rec)


def _code_category_status(status_args, rec) -> str:
    """编程类追加判定：仓库维度四分支（skill doc_status '联网'/'不联网' 分支 L152-164 行为基准）。

    联网模式读 rec['repo'].pullable（由 check_repos.py 回填）；v0.1 联网核查不实现，
    该分支保留以对齐 skill 行为（测试用桩字段验证）。

    v0.1.1（FR-V011-02）：'不联网' 的「无仓库无主页」末支再按报告篇幅拆两档——
    正文原始 text_len 达「中等」及以上 → '有报告·无仓库地址'（非正常但不封顶）；
    「简短/空」→ 保持 '有报告·无仓库'（非正常且封顶，v0.1.0 行为）。
    text_len 缺失（既有调用方/旧测试未传）按 0 处理 → 落封顶档，行为与 v0.1.0 一致。
    """
    mode = status_args['repo_check']  # 已由 doc_status 校验为显式枚举
    text_len = status_args.get('text_len', 0)   # v0.1.1：原始正文长度（含噪声，length_tier 同口径）
    has_repo = bool(rec.get('url'))           # 真仓库 owner/repo
    has_home = bool(rec.get('homepage'))      # 仅个人主页（非仓库）

    if mode == '联网':
        if has_repo:
            pullable = bool((rec.get('repo') or {}).get('pullable'))
            return '报告+仓库' if pullable else '有报告·仓库不可达'
        if has_home:
            return '有报告·仅主页'
        return '有报告·无仓库'
    if mode == '不联网':
        if has_repo:
            return '报告+仓库(未核验)'          # 正常态：存在即视为有代码佐证（FR-10）
        if has_home:
            return '有报告·仅主页'
        # 末支拆档（FR-V011-02）：篇幅达标 ⇒ 报告实质成立，仅漏地址 ⇒ 不封顶
        if length_tier(text_len) in _SUBSTANTIAL_TIERS:
            return '有报告·无仓库地址'
        return '有报告·无仓库'
    # mode == '报告类'：编程类不该出现此组合，按报告类口径兜底
    return '有报告(+仓库)' if (has_repo or has_home) else '有报告'


def _report_category_status(status_args, rec) -> str:
    """报告类追加判定（skill doc_status 末分支 L166 行为基准）：不判仓库缺失，只标注有无佐证。"""
    has_repo = bool(rec.get('url'))
    has_home = bool(rec.get('homepage'))
    return '有报告(+仓库)' if (has_repo or has_home) else '有报告'


def doc_status(rec, text, assignment_type='报告类', repo_check='不联网', topic_kws=None) -> str:
    """「文档情况」组合入口 = base_status（通用集）+ category_status（品类追加）。

    rec            : SubmissionRecord（属性读取）或同构 dict（键读取），需含
                     parse_note/ext/url/homepage（联网模式另需 repo.pullable）
    text           : 该记录正文（text_head）；为空时自然落到「仅图片/内容极少」
    assignment_type: 品类名（'编程类'/'报告类'/其他）；未注册品类无追加判定
    repo_check     : '联网' / '不联网' / '报告类' 三模式显式枚举（坑 #20，禁布尔）
    topic_kws      : 本实验特征词列表，用于相关性检测；None/[] = 不检测

    返回 status 字符串（见模块 docstring 取值语义表）。
    """
    mode = _require_mode(repo_check)
    get = _rec_getter(rec)

    # —— 1) 通用判定集（所有品类；相关性判定在此，对全品类生效）——
    base = base_status(
        {'parse_note': get('parse_note'), 'ext': get('ext'),
         'url': get('url'), 'homepage': get('homepage')},
        text, topic_kws,
    )
    if base is not None:
        return base

    # —— 2) 品类追加判定（注册表）——
    # text_len：v0.1.1 判定细分依据（原始正文长度，含 URL/HTML 噪声；取记录字段，
    # 缺省 0 → 落封顶档，与 v0.1.0 行为一致——既有直接调 category_status 的用例不破）
    text_len = get('text_len', 0)
    status_args = {'text': text, 'repo_check': mode, 'text_len': text_len}
    cat = category_status(
        status_args, assignment_type,
        {'url': get('url'), 'homepage': get('homepage'), 'repo': get('repo')},
    )
    if cat is not None:
        return cat

    # 未注册品类兜底：通用集通过 = 有报告（正文中文≥10 且相关）
    return '有报告'


def is_normal(status, mode='不联网') -> bool:
    """该 status 是否为「正常态」（可继续加分；非正常 → 进复核清单、写异常标注）。

    mode 必须显式传 '联网' / '不联网' / '报告类'（坑 #20：禁布尔）。
    移植自 skill doc_status.py L169-176 行为基准；skill 旧 require_repo 布尔参数
    不移植——布尔隐含正是坑 #20 根因，一律显式枚举。

    ★ v0.1.1 语义**不变**（review/statistics 依赖本谓词的口径）：
      「有报告·无仓库地址」仍是 False（非正常，进复核清单）。
      是否需要封顶基础分请看 is_capped()——两者已解耦。
    """
    mode = _require_mode(mode)
    if mode == '联网':
        return status in NORMAL_CODE
    if mode == '不联网':
        return status in NORMAL_NC
    return status in NORMAL_REPORT


def is_capped(status, mode='不联网') -> bool:
    """该 status 是否**触发封顶**（score_one 据此强制 score=base_score、base_only=True）。

    v0.1.1 FR-V011-02 新增：把「判定态」与「封顶态」拆成两个正交谓词。
    定义单源：封顶集 = 该 mode 下的非正常集 **减去** _NOT_CAPPED（不封顶的非正常档）。
      ⇒ `not is_normal(status, mode) and status not in _NOT_CAPPED`
    这样无需另建映射表，与 is_normal 的关系自解释、不会两套口径漂移。

    三 mode 结果（封顶 = 非正常 且 非「有报告·无仓库地址」）：
      联网  ：正常 {报告+仓库}；其余非正常一律封顶（联网不产出 '有报告·无仓库地址'）
      不联网：正常 {报告+仓库, 报告+仓库(未核验)}；'有报告·无仓库地址' 不封顶，其余非正常封顶
      报告类：正常 {有报告, 有报告(+仓库)}；其余非正常一律封顶（报告类不判仓库维度）

    边界（已单测确认）：报告类/联网 mode 下若误传 '有报告·无仓库地址'，返回 False
    （不被当作封顶态）——该档语义本身就是「不封顶」，跨 mode 误传也不该反过来封顶。
    """
    mode = _require_mode(mode)
    return (not is_normal(status, mode)) and status not in _NOT_CAPPED


def _rec_getter(rec):
    """记录字段读取兼容：dict 直接 get；dataclass/对象读属性（None 归一为默认值）。"""
    if isinstance(rec, dict):
        return rec.get

    def get(key, default=None):
        val = getattr(rec, key, default)
        return default if val is None else val

    return get

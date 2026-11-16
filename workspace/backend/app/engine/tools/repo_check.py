"""仓库核查工具（FR-10）：编程类提交的代码佐证核查。

签名即协议（architecture §3.2 repo_check 行）：`repo_check(urls, mode='不联网') -> RepoInfo`。

mode 显式枚举（坑 #20：禁布尔——41 份批次实测事故：布尔误传导致全员误判封顶）：
  '不联网'（v0.1 默认）：URL 存在即计「有仓库」，pullable=None / verified=False，
                        状态「报告+仓库(未核验)」——不连通性判定（FR-10 明确口径）；
  '联网'             ：显式抛 AppError("not_implemented")——v0.1 留接口不实现（Step 4+ 接 git ls-remote）；
  '报告类'           ：不做仓库维度核查，RepoInfo 空值。

URL 清洗复用 parse_zip.classify_urls（单一来源，skill check_repos.py 清洗逻辑同源）。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.engine.tools.parse_zip import classify_urls
from app.errors import AppError

# mode 显式枚举（坑 #20）
MODES = ('联网', '不联网', '报告类')


@dataclass
class RepoInfo:
    """仓库核查结果（写入 Submission/Grade 的仓库维度字段）。

    url       = 首个清洗后的仓库地址（owner/repo），无则 None；
    urls      = 全部仓库地址（同生多文件合并后的并集口径）；
    pullable  = git 可拉取性（True/False）；v0.1 不联网模式恒 None（未核验）；
    verified  = 是否做过联网核查；v0.1 恒 False；
    status    = 核查结论（与 doc_status 取值同源）。
    """
    url: str | None = None
    urls: list[str] | None = None
    pullable: bool | None = None
    verified: bool = False
    status: str = '无仓库'


def repo_check(urls, mode: str = '不联网') -> RepoInfo:
    """仓库核查入口：清洗后的仓库 URL 列表 + 核查模式 → RepoInfo。

    urls 交 classify_urls 二次清洗（容错：调用方可能直接塞原始 URL 列表，
    转义/query/blob 噪声在此归一——skill check_repos.py 同口径）。
    """
    if mode not in MODES:
        raise ValueError(
            f"mode 必须显式传 {MODES} 之一（禁布尔，坑 #20），实收: {mode!r}"
        )
    if mode == '联网':
        # 显式留接口：联网核查 v0.1 未实现（git clone/ls-remote 由后续 Step 接入）
        raise AppError('not_implemented', '联网核查 v0.1 未实现', status_code=501)
    if mode == '报告类':
        return RepoInfo(status='无仓库')  # 报告类不做仓库维度核查

    repos, _homes = classify_urls(urls or [])
    if not repos:
        return RepoInfo(status='无仓库')
    # 不联网模式：URL 存在即视为有代码佐证 =「报告+仓库(未核验)」（FR-10）
    return RepoInfo(url=repos[0], urls=repos, pullable=None, verified=False,
                    status='报告+仓库(未核验)')

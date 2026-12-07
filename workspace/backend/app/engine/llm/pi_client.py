"""Pi Coding Agent 客户端封装（v0.3.0 加壳架构，D-35）。

架构定位：Pi = AI 判断内核；本模块 = Python 壳对 Pi 子进程的强控制层——
流程步骤、输入材料、输出校验、超时重试全部由本模块决定，Pi 只做
「读给定材料 → 按 system prompt 输出 JSON」的单步判断器，不碰文件系统之外
的任何东西（--no-tools 无执行能力）。

调用形态（调研 D-35 定案）：每步一次性 `pi --mode json --no-session` 子进程——
进程天然隔离、无会话状态污染、超时/失败可整体杀掉重试；RPC 长驻留二期。

关键事实（官方文档 + issue 核验）：
- `--mode json` 输出严格 JSONL，`message_end` 是权威最终消息（agent_end 不是结束）；
- Pi 无 response schema / seed / 超时参数 → JSON 契约靠 --system-prompt 锁 +
  pydantic 校验 + 有限重试；墙钟超时由本模块看门狗实现（issue #12436 卡死先例）；
- Ark 无内置 provider（issue #11819 等），走 models.json 自定义 openai-completions，
  禁用 openai-responses 路（issue #9959）；`@路径` 与提示词必须用 `--` 分隔，
  路径用 POSIX 形态（Windows Git Bash 实测）；
- Windows 版 pdftotext stdout 模式返空（本仓 parse_zip 已绕，文件模式）；
- 批改线程是 daemon 线程，子进程超时后必须 terminate（communicate TimeoutExpired）
  并回收进程树，防孤儿。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time

from app.config import get_settings
from app.errors import AppError

logger = logging.getLogger("grading.pi")

# 墙钟超时基线：对齐原 HTTP 层 LLM_HTTP_TIMEOUT_SECONDS；vision 多图放宽由调用方传入
DEFAULT_PI_TIMEOUT_SECONDS = 180.0

# Pi 子进程固定参数（最小权限组合，D-35 残余风险对冲矩阵）：
# --no-tools        无任何工具（纯问答器，消灭 bash/edit/write 执行面）
# --no-extensions / --no-mcp / --no-context-files / --no-skills
#                   掐断扩展/MCP/AGENTS.md/技能等一切外部资源加载面
# --no-session      纯内存不持久化（每次调用无历史残留）
# --offline         关闭对 pi.dev 的启动联网请求（PI_OFFLINE=1 同义）
_PI_BASE_FLAGS = [
    "--no-tools", "--no-extensions", "--no-mcp",
    "--no-context-files", "--no-skills", "--no-session", "--offline",
]


def _pi_bin() -> str:
    """Pi 可执行文件路径（Settings.pi_bin；缺省 PATH 上的 pi）。"""
    s = get_settings()
    bin_path = (s.pi_bin or "").strip()
    if bin_path and os.path.isfile(bin_path):
        return bin_path
    which = shutil.which("pi")
    if which:
        return which
    raise AppError("llm_unreachable", "Pi 可执行文件未找到（PI_BIN 或 PATH）", status_code=502)


def _build_env() -> dict:
    """子进程环境变量：继承 + PI_OFFLINE=1 双保险（issue #8684：值必须为 1 才可靠）。"""
    env = os.environ.copy()
    env["PI_OFFLINE"] = "1"
    return env


def _posix(path: str) -> str:
    """Windows 路径 → POSIX 形态（Pi @file 实测要求 Git Bash 风格路径）。"""
    p = path.replace("\\", "/")
    # Git Bash 挂载点：C:\... → /c/...（仅盘符形如单字母+冒号时转换）
    if len(p) >= 2 and p[1] == ":":
        p = "/" + p[0].lower() + p[2:]
    return p


def _extract_final_text(jsonl_lines: list[str]) -> tuple[str, dict | None]:
    """从 JSONL 事件流提取权威最终文本与 usage。

    - `message_end`（role=assistant）的 text parts 拼接 = 权威最终消息；
    - `agent_end` 不是结束标志（后面可能有重试/compaction）；
    - usage 取最后一条 assistant message 的累计用量（input/output/totalTokens）。
    """
    final_text = ""
    usage = None
    for line in jsonl_lines:
        try:
            ev = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue  # 非协议行（警告等）跳过
        if ev.get("type") != "message_end":
            continue
        msg = ev.get("message") or {}
        if msg.get("role") != "assistant":
            continue
        parts = msg.get("content") or []
        text = "".join(
            p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"
        )
        if text:
            final_text = text
            usage = msg.get("usage")
    return final_text, usage


def _json_from_text(text: str) -> str:
    """从模型自由文本中提取 JSON 串（容忍 markdown 代码块包裹与前后杂讯）。"""
    t = (text or "").strip()
    if t.startswith("```"):
        # 剥 ```json ... ``` 围栏
        first_nl = t.find("\n")
        tail = t[first_nl + 1 :] if first_nl >= 0 else t[3:]
        end = tail.rfind("```")
        t = (tail[:end] if end >= 0 else tail).strip()
        if t.startswith("json"):
            t = t[4:].strip()
    # 定位第一个 { 或 [ 到最后一个 } 或 ]
    starts = [i for i in (t.find("{"), t.find("[")) if i >= 0]
    if not starts:
        raise ValueError("输出中不含 JSON 对象/数组")
    start = min(starts)
    end = max(t.rfind("}"), t.rfind("]"))
    if end <= start:
        raise ValueError("JSON 边界不完整")
    return t[start : end + 1]


def _kill_tree(proc: subprocess.Popen) -> None:
    """回收子进程树（Windows taskkill /T /F；POSIX terminate+kill 兜底）。"""
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True, timeout=10,
            )
        else:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    except Exception:  # noqa: BLE001  回收失败只记日志，不让看门狗自身炸批改线程
        logger.exception("Pi 子进程树回收失败（pid=%s）", proc.pid)


def call_pi(
    system_prompt: str,
    user_prompt: str,
    image_paths: list[str] | None = None,
    timeout_seconds: float = DEFAULT_PI_TIMEOUT_SECONDS,
    max_retries: int = 2,
) -> tuple[str, dict | None]:
    """单次 Pi 调用：返回 (最终文本, usage_dict|None)。

    - 子进程：`pi --mode json [最小权限 flags] --system-prompt <sys> -- <@files...> "<prompt>"`
    - 看门狗：墙钟超时 → 杀进程树 → AppError("llm_unreachable")；
    - 非零退出且无最终文本 → AppError("llm_unreachable")；
    - 重试语义：仅对「进程级失败」（超时/崩溃/无输出）重试；输出拿到但 JSON 不合法
      由调用方（call_llm）做 pydantic 校验后决定是否重发。
    """
    bin_path = _pi_bin()
    s = get_settings()
    provider = (s.pi_provider or "ark-coding").strip()
    model = (s.pi_model or "").strip()

    # 关键坑（Windows 对照实验定位）：--system-prompt 参数含换行符时 Pi 静默无输出
    # （exit=0、stdout/stderr 全空）；同内容单行则完全正常。system prompt 强制单行化
    # （换行 → 分号），多行细节由 user prompt 尾注的填空骨架承担。
    system_prompt = "；".join(
        seg.strip() for seg in system_prompt.splitlines() if seg.strip()
    )

    cmd = [
        bin_path, "--mode", "json",
        *_PI_BASE_FLAGS,
        "--provider", provider,
    ]
    if model:
        cmd += ["--model", model]
    # system prompt 直接内联（关键坑：--system-prompt 指向 Git Bash POSIX 路径时
    # Windows 原生 Node 进程不认识该挂载形态，且文件不存在时 Pi 静默忽略不报错——
    # 实测约束完全丢失、模型自由发挥输出 Markdown。内联传参实测生效。）
    cmd += ["--system-prompt", system_prompt]
    cmd += ["--"]

    # 输入材料：图片用 @POSIX 路径挂载（@file 由 bash 工具链解析路径，实测可用）。
    # user prompt 经 stdin 传入（关键坑：Windows 命令行上限 32K，P-029 全文评分
    # prompt（8000 字中文 ≈ 24KB）+ system prompt 超 → "命令行太长" exit=1——
    # 批次 34 重跑 16 人失败的根因。Pi 文档：stdin 被管道重定向时自动 prepend
    # 到首个 prompt，与 `--` 位置参数共存无冲突）。
    for p in image_paths or []:
        cmd.append("@" + _posix(p))
    cmd.append("--")

    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        proc = None
        started = time.perf_counter()
        try:
            proc = subprocess.Popen(
                cmd, cwd=os.getcwd() or ".",
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=_build_env(),
            )
            try:
                stdout_raw, stderr_raw = proc.communicate(
                    input=user_prompt.encode("utf-8"), timeout=timeout_seconds
                )
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                last_err = AppError(
                    "llm_unreachable",
                    f"Pi 子进程墙钟超时（{timeout_seconds:.0f}s）",
                    status_code=502,
                )
                logger.warning("Pi 超时（attempt=%s, timeout=%ss）", attempt, timeout_seconds)
                continue

            stdout_lines = [
                ln for ln in stdout_raw.decode("utf-8", errors="ignore").splitlines()
                if ln.strip()
            ]
            final_text, usage = _extract_final_text(stdout_lines)
            latency = int((time.perf_counter() - started) * 1000)
            if final_text:
                logger.info(
                    "Pi 调用完成 latency=%sms out=%sB usage=%s",
                    latency, len(final_text),
                    (usage or {}).get("totalTokens"),
                )
                return final_text, usage
            # 跑完但无权威文本：看 stderr 给出可诊断信息。
            # Windows 下 Pi 子进程 stderr 是 GBK 编码（中文报错乱码截断根因），
            # 双编码尝试；诊断日志落盘完整 stderr（异步排障用，不进异常串）。
            stderr_text = ""
            if stderr_raw:
                for enc in ("utf-8", "gbk"):
                    try:
                        stderr_text = stderr_raw.decode(enc)
                        break
                    except UnicodeDecodeError:
                        continue
                if not stderr_text:
                    stderr_text = stderr_raw.decode("utf-8", errors="ignore")
            stderr_head = stderr_text[:300]
            if stderr_text:
                logger.error("Pi 完整 stderr: %s", stderr_text[:2000])
                try:
                    import tempfile as _tf

                    dbg = _tf.gettempdir() / "pi_stderr_last.log" if False else os.path.join(
                        os.environ.get("TEMP", "."), "pi_stderr_last.log"
                    )
                    with open(dbg, "a", encoding="utf-8") as fh:
                        fh.write(f"--- {time.strftime('%H:%M:%S')} exit={proc.returncode} ---\n{stderr_text}\n")
                except OSError:
                    pass
            last_err = AppError(
                "llm_unreachable",
                f"Pi 无最终输出（exit={proc.returncode}）stderr={stderr_head}",
                status_code=502,
            )
            logger.warning("Pi 无输出（attempt=%s, exit=%s）", attempt, proc.returncode)
        except OSError as exc:  # 可执行文件不存在等
            last_err = AppError(
                "llm_unreachable", f"Pi 启动失败: {exc}", status_code=502,
            )
            break  # 环境性问题，重试无意义
        finally:
            if proc is not None and proc.poll() is None:
                _kill_tree(proc)

    raise last_err or AppError("llm_unreachable", "Pi 调用失败", status_code=502)


def extract_json_output(text: str) -> str:
    """从 Pi 最终文本提取 JSON 串（供 call_llm 做 pydantic 校验）。失败抛 ValueError。"""
    return _json_from_text(text)


# 看门狗线程池预留（当前同步阻塞足够：单 worker + 逐生串行；并发化时再改造）
_lock = threading.Lock()

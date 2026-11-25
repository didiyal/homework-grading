"""雨课堂扫码中转（v0.2.0 Step 1，决策 D-2026-11-24-29）。

职责（v0.2.0 architecture §1）：
- 后台 daemon 线程起同步 Playwright 无头 Chromium（**独立临时 user-data-dir**，
  绝不碰系统浏览器 profile）→ 打开官方登录页 → 截二维码元素图（base64 png）
  → 轮询登录跳转（URL 离开登录页 / 出现登录态 Cookie = 成功）→
  ``context.cookies()`` 抓全量（含 httpOnly）→ 登录成功页面上抓 localStorage
  鉴权要素（Authorization 裸 JWT 等，真数据实测 2026-11-25）→ 组成**凭证
  bundle**（v1：cookies + auth_header + user_id + auth_key + x_client）→
  整体 Fernet 加密存库（既有 cookie_encrypted 列，列名/迁移不动）→ 浏览器销毁。
- 状态机：disconnected → connecting(携带 qr_image) → connected / failed(原因)。
- Fernet 加解密 helper：key 来自 settings.ykt_cookie_key；空则临时密钥 +
  logger.warning（重启需重连，.env.example 已注明）。

红线：只读（扫码登录本身之外零请求）、明文 cookie/JWT 零落盘零日志；
D 方案验证记录见 v0.2.0 architecture.md 末尾补记（含 2026-11-25 真数据实测修正：
鉴权 = Authorization JWT + Cookie 双要素，缺一 401 errcode 401002）。
"""
from __future__ import annotations

import base64
import json
import logging
import shutil
import tempfile
import threading
import time
from datetime import datetime
from urllib.parse import urlparse

from app.config import get_settings
from app.errors import AppError

logger = logging.getLogger("grading")

# —— 官方登录页（探查报告 §0：登录 = 微信/雨课堂 APP 扫码）——
LOGIN_URL = "https://changjiang.yuketang.cn/web?next=/v2/web/index&type=3"

# 扫码等待上限（老师从手机掏出到扫完的宽裕窗口）
LOGIN_TIMEOUT_SECONDS = 180
# 登录页加载 / 二维码元素等待
PAGE_LOAD_TIMEOUT_MS = 30_000
QR_WAIT_TIMEOUT_MS = 20_000

# 二维码元素候选选择器（D 方案探查 + 登录页改版兜底，按命中序取第一个可见者）
_QR_SELECTORS = (
    "img[src*='qrcode']",
    "img[src^='data:image/png']",
    "[class*='qrcode'] img",
    "[class*='qrcode'] canvas",
    "[id*='qr'] img",
    "[id*='qr'] canvas",
    "canvas",
)

# 登录态判定用的 Cookie 名（出现任一即视为已登录；主判定仍是 URL 离开登录页）。
# CDP 取证 2026-11-25（PM 登录态浏览器 Network.getAllCookies，只读）：
# - 真·登录态 cookie 名 = "sessionid"（无下划线，httpOnly，domain=
#   changjiang.yuketang.cn，persistent）；旧名单里的 "session_id"（带下划线）
#   根本不存在，_has_session_cookie 对 cookie 名做分隔符容错兼容该历史拼写；
# - "csrftoken" 是 Django 无条件下发（登录页一加载就有；未登录页 cookie =
#   {csrftoken, login_type, xtbz, platform_type, django_language}），绝不能作
#   登录判据——它曾让二维码刚出现就误判「已连接」（v0.2.0 误报 bug 根因）；
# - xtbz 同为无条件下发的平台标记，同样不能作判据。
_SESSION_COOKIE_HINTS = ("sessionid",)


# 凭证 bundle 存储版本（v0.2.0 真数据实测修正：Authorization JWT + Cookie 双要素）
BUNDLE_VERSION = 1

# bundle 的必备键（decrypt_cookies 以 auth_header 存在性区分新 bundle 与旧形状）
_BUNDLE_AUTH_HEADER_KEY = "auth_header"


# ======================================================================
# Fernet 加解密 helper（key 来自 settings；空 → 临时密钥 + warning）
# ======================================================================

_FERNET_LOCK = threading.Lock()
_EPHEMERAL_FERNET: "object | None" = None


def _reset_crypto_for_tests() -> None:
    """重置临时密钥单例（仅测试用：切换固定 key 注入后清缓存）。"""
    global _EPHEMERAL_FERNET
    with _FERNET_LOCK:
        _EPHEMERAL_FERNET = None


def _get_fernet():
    """取当前进程的 Fernet 实例。

    settings.ykt_cookie_key 非空 → 用之（稳定的跨重启密钥）；
    为空 → 进程内生成临时密钥（重启即失效，已存会话需重连），只 warning 一次。
    """
    global _EPHEMERAL_FERNET
    from cryptography.fernet import Fernet

    key = get_settings().ykt_cookie_key
    if key:
        return Fernet(key.encode())

    with _FERNET_LOCK:
        if _EPHEMERAL_FERNET is None:
            logger.warning(
                "YKT_COOKIE_KEY 未配置：雨课堂凭证改用临时加密密钥，"
                "服务重启后已存会话将解不开，需重新扫码连接"
            )
            _EPHEMERAL_FERNET = Fernet(Fernet.generate_key())
        return _EPHEMERAL_FERNET


def build_bundle(cookies: list[dict], auth_info: dict) -> dict:
    """凭证 bundle（v1）：全量 cookie 数组 + localStorage 鉴权要素。

    auth_info 来自 _capture_auth_bundle；auth_header = 裸 JWT（无 Bearer 前缀，
    实测契约），取不到的键留空串。
    """
    return {
        "v": BUNDLE_VERSION,
        "cookies": cookies,
        "auth_header": auth_info.get("auth_header") or "",
        "user_id": auth_info.get("user_id") or "",
        "auth_key": auth_info.get("auth_key") or "",
        "x_client": auth_info.get("x_client") or "",
    }


def encrypt_cookies(payload) -> str:
    """凭证 payload（v1 bundle dict）→ JSON → Fernet 密文（utf-8 str）。

    函数名沿用旧版（cookie_encrypted 列名不动）；v0.2.0 起内容形状为 bundle。
    """
    plaintext = json.dumps(payload, ensure_ascii=False)
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_cookies(token: str) -> dict:
    """库中密文 → 凭证 bundle（v1 dict）。

    密钥不符/密文损坏 → 401 过期码（需重扫）；解出旧形状（裸 cookie 数组）
    或缺 auth_header 的 dict（旧版会话）→ 同样按过期处理（提示重扫）。
    """
    from cryptography.fernet import InvalidToken

    try:
        plaintext = _get_fernet().decrypt(token.encode())
        data = json.loads(plaintext)
    except (InvalidToken, ValueError) as exc:  # 密钥更换 / 密文损坏
        raise AppError(
            "yuketang_session_expired",
            "雨课堂凭证解密失败（加密密钥已更换或服务重启），请重新扫码连接",
            status_code=401,
        ) from exc
    if not isinstance(data, dict) or not isinstance(
        data.get(_BUNDLE_AUTH_HEADER_KEY), str
    ):
        raise AppError(
            "yuketang_session_expired",
            "雨课堂凭证为旧版格式（仅 Cookie，无 Authorization），请重新扫码连接",
            status_code=401,
        )
    return data


# ======================================================================
# 会话状态机（模块级单例 + 锁；与 yuketang_sessions 表行双源合一）
# ======================================================================

_STATE_LOCK = threading.Lock()
_AUTH_STATE: dict = {
    "state": "disconnected",   # disconnected / connecting / connected / failed
    "qr_image": None,          # base64 png（connecting 阶段由中转浏览器截图）
    "connected_at": None,
    "wx_user_id": None,
    "failed_reason": None,
}


def _set_state(**fields) -> None:
    """线程安全地更新状态机（worker 线程与请求线程共用）。"""
    with _STATE_LOCK:
        _AUTH_STATE.update(fields)


def _reset_state() -> None:
    with _STATE_LOCK:
        _AUTH_STATE.clear()
        _AUTH_STATE.update(
            state="disconnected", qr_image=None, connected_at=None,
            wx_user_id=None, failed_reason=None,
        )


def _store_session(db, cookie_encrypted: str, wx_user_id: int | None = None) -> None:
    """把密文落库（单行语义：有行则覆盖）。worker 线程自己开短事务。

    wx_user_id 从 bundle.user_id 回填：新行直接写入；已有行若已有值则保持
    （现逻辑不覆盖），为 None 才补。
    """
    from app.models import YuketangSession

    now = datetime.now()
    row = db.query(YuketangSession).first()
    if row is None:
        row = YuketangSession(
            cookie_encrypted=cookie_encrypted, wx_user_id=wx_user_id, connected_at=now
        )
        db.add(row)
    else:
        row.cookie_encrypted = cookie_encrypted
        row.connected_at = now
        if wx_user_id and row.wx_user_id is None:
            row.wx_user_id = wx_user_id
    row.last_ok_at = now
    db.commit()


def get_state_snapshot(db) -> dict:
    """GET /session 的状态快照（**零凭证字段回传**）。

    **库行是「已连接」的权威真源**（2026-11-25 真数据实测修正）：库有行 →
    一律视为 connected（内存 failed/disconnected 只是扫码流程的过程态，
    过程态不得压过有效会话——实测案例：注入/早前会话有效，用户误点的
    扫码流程超时把内存打成 failed，页面误显「请重新连接」）；
    内存 connecting（二维码流程进行中）仅在**库无行**时展示——
    connect 门已保证「库有行 → 409 already_connected」，故 connecting + 有行
    属罕见竞态，以库为准自愈。库无行时内存 connected 拉回 disconnected（断开后残留）。
    wx_user_id 恒为库行值（None 可空）。
    """
    from app.models import YuketangSession

    row = db.query(YuketangSession).first()
    with _STATE_LOCK:
        snap = dict(_AUTH_STATE)
    if row is not None:
        snap["state"] = "connected"
        snap["failed_reason"] = None
        snap["connected_at"] = row.connected_at
        snap["wx_user_id"] = row.wx_user_id
    else:
        # 库行已被清（断开）但内存态残留 connected → 拉回
        if snap["state"] == "connected":
            snap["state"] = "disconnected"
            snap["connected_at"] = None
            snap["wx_user_id"] = None
    # qr_image 只在 connecting 态有意义
    if snap["state"] != "connecting":
        snap.pop("qr_image", None)
    return snap


def start_connect(db) -> None:
    """发起扫码中转（POST /connect）。

    已连接（库有行或内存 connected）→ 409 already_connected；
    connecting 中 → 409 connecting；否则置 connecting 并起 daemon 线程。
    """
    from app.models import YuketangSession

    with _STATE_LOCK:
        state = _AUTH_STATE["state"]
    if db.query(YuketangSession).first() is not None or state == "connected":
        raise AppError(
            "yuketang_already_connected", "雨课堂已连接，请先断开再重连", status_code=409
        )
    if state == "connecting":
        raise AppError(
            "yuketang_connecting", "雨课堂扫码连接进行中，请稍候", status_code=409
        )

    _set_state(
        state="connecting", qr_image=None, connected_at=None,
        wx_user_id=None, failed_reason=None,
    )
    _spawn_worker()


def _spawn_worker() -> None:
    """起扫码 worker 线程（独立函数便于测试注入 fake）。"""
    t = threading.Thread(target=_connect_worker, name="yuketang-connect", daemon=True)
    t.start()


def delete_session(db) -> None:
    """断开连接（DELETE /session）：清库行 + 复位状态机。"""
    from app.models import YuketangSession

    db.query(YuketangSession).delete()
    db.commit()
    _reset_state()


# ======================================================================
# 扫码 worker（后台 daemon 线程）
# ======================================================================

def _is_logged_in_url(url: str) -> bool:
    """URL 离开登录页 = 成功：路径进入 /v2/web/*（登录页本身路径是 /web）。"""
    path = urlparse(url).path
    return path.startswith("/v2/web")


def _has_session_cookie(cookies: list[dict]) -> bool:
    """辅助判定：抓到的 cookie 里出现登录态特征名（探查报告 §0：会话=同域 Cookie）。

    cookie 名比对做分隔符容错（去下划线/连字符再比）：判据是真实存在的
    "sessionid"；历史名单拼写 "session_id"（带下划线，实测不存在）归一化后
    同样命中。未登录 cookie 集（csrftoken/login_type/xtbz/platform_type/
    django_language）归一化后无一命中，不引入误报。
    """
    normalized = {
        c.get("name", "").lower().replace("_", "").replace("-", "")
        for c in cookies
    }
    return any(hint in normalized for hint in _SESSION_COOKIE_HINTS)


def _capture_qr(page) -> str | None:
    """截二维码元素图 → base64 png；找不到候选元素返回 None（下轮轮询重试）。"""
    for selector in _QR_SELECTORS:
        try:
            el = page.query_selector(selector)
            if el is None or not el.is_visible():
                continue
            png = el.screenshot(type="png")
            return base64.b64encode(png).decode()
        except Exception:  # noqa: BLE001  单个候选失败继续试下一个（改版兜底）
            continue
    return None


# localStorage 鉴权要素抓取（只读 evaluate，真数据实测 2026-11-25）：
# Authorization=裸 JWT / UserID=雨课堂 user_id / Auth=36 位 key / x-client='web'
_AUTH_LOCALSTORAGE_JS = (
    "() => ({"
    "auth: localStorage.getItem('Authorization'),"
    "user_id: localStorage.getItem('UserID'),"
    "auth_key: localStorage.getItem('Auth'),"
    "x_client: localStorage.getItem('x-client')"
    "})"
)


def _capture_auth_bundle(page) -> dict:
    """登录成功页面上抓 localStorage 鉴权要素（取不到的键留空串）。

    只读 evaluate，不触发任何请求；页面跳转中等异常收敛为全空（由调用方重试）。
    """
    try:
        raw = page.evaluate(_AUTH_LOCALSTORAGE_JS)
    except Exception:  # noqa: BLE001  evaluate 失败（SPA 跳转中）→ 全空
        raw = None
    raw = raw or {}
    return {
        "auth_header": raw.get("auth") or "",
        "user_id": raw.get("user_id") or "",
        "auth_key": raw.get("auth_key") or "",
        "x_client": raw.get("x_client") or "",
    }


def _parse_user_id(value) -> int | None:
    """bundle.user_id → int（localStorage 为字符串；解析失败返回 None）。"""
    if value in (None, ""):
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _finalize_login(
    db, cookies: list[dict], auth_info: dict, via_aux_cookie: bool
) -> dict | None:
    """登录命中后的收尾：组 bundle 加密入库 + 置 connected，返回 bundle。

    JWT 缺失（重试后仍无 auth_header）时两个命中分支语义不同
    （2026-11-25 误报修复）：
    - 辅助判定分支（via_aux_cookie=True，仅凭 sessionid 出现判定登录）：
      localStorage 始终抓不到 Authorization ⇒ 页面异常（SPA 未写 JWT），此时
      静默入库空 JWT 会造出「没扫码却显示已连接」的假连接 → 置 failed（原因
      透出、可重试）且**不写库**，返回 None。
    - 主判定分支（URL 已离开登录页）：官方跳转本身已证实登录成功，JWT 缺失
      属 SPA 异步迟到 → 留空入库（现状保持），由 client 过期提示兜底重扫。
    辅助判定分支重试后抓到 JWT 的正常路径同样走入库。
    """
    if via_aux_cookie and not auth_info.get("auth_header"):
        logger.warning(
            "雨课堂登录态 Cookie 已出现但未抓到 Authorization（页面异常），本次连接不入库"
        )
        _set_state(
            state="failed",
            failed_reason="登录态已确认但未抓到 Authorization（页面异常），请重试连接",
        )
        return None
    bundle = build_bundle(cookies, auth_info)
    token = encrypt_cookies(bundle)
    _store_session(db, token, wx_user_id=_parse_user_id(bundle.get("user_id")))
    _set_state(
        state="connected", qr_image=None, failed_reason=None,
        connected_at=datetime.now(),
    )
    return bundle


def _connect_worker() -> None:
    """扫码中转主流程（daemon 线程）：临时 profile 无头浏览器 → 二维码 → 抓凭证 bundle。

    独立临时 user-data-dir（launch_persistent_context）：绝不碰系统浏览器 profile；
    任何异常都收敛为 failed 状态 + 原因，浏览器与临时目录必定销毁。
    """
    from app.db import SessionLocal

    user_data_dir = tempfile.mkdtemp(prefix="ykt_qr_")
    pw = None
    ctx = None
    try:
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir,
            headless=True,
            viewport={"width": 1280, "height": 800},
            args=["--no-first-run", "--no-default-browser-check"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=PAGE_LOAD_TIMEOUT_MS)

        # 二维码：先等一帧再截（官方页自行生成并轮询刷新）
        qr_image = None
        try:
            page.wait_for_selector(",".join(_QR_SELECTORS), timeout=QR_WAIT_TIMEOUT_MS)
        except Exception:  # noqa: BLE001  等不到也继续——轮询里还有截图机会
            pass
        qr_image = _capture_qr(page)
        if qr_image:
            _set_state(qr_image=qr_image)

        deadline = time.time() + LOGIN_TIMEOUT_SECONDS
        cookies: list[dict] = []
        auth_info: dict = {}
        logged_in = False       # 是否出现过任一成功信号（两分支共用，超时判据）
        via_aux_cookie = False  # 是否由辅助判定（sessionid 出现）命中成功
        while time.time() < deadline:
            # 主判定：URL 离开登录页 = 登录成功
            if _is_logged_in_url(page.url):
                logged_in = True
                cookies = ctx.cookies()
                auth_info = _capture_auth_bundle(page)
                break
            if not qr_image:
                qr_image = _capture_qr(page)
                if qr_image:
                    _set_state(qr_image=qr_image)
            page.wait_for_timeout(1000)
            # 辅助判定：SPA 可能不换 URL 只种登录态 Cookie（改版兜底）
            try:
                cookies = ctx.cookies()
            except Exception:  # noqa: BLE001
                cookies = []
            if cookies and _has_session_cookie(cookies):
                logged_in = True
                via_aux_cookie = True
                auth_info = _capture_auth_bundle(page)
                break

        if not logged_in:
            # 超时判据必须是「从未出现成功信号」而非 cookies 是否非空：未登录页
            # 也有 csrftoken 等无条件下发 cookie，每轮轮询都能取到非空 cookies，
            # 拿它判超时会把「扫码超时」漏成「留空入库假连接」（误报 bug 延迟形态）。
            _set_state(
                state="failed",
                failed_reason=f"扫码超时（{LOGIN_TIMEOUT_SECONDS} 秒内未检测到登录）",
            )
            return

        # Authorization 可能比登录跳转晚一拍（SPA 异步写 localStorage）：
        # 短暂重试抓取（两分支共用）；重试后是否够格入库由 _finalize_login
        # 按命中分支裁决——辅助判定分支 JWT 仍缺 → failed 不写库，
        # 主判定分支 JWT 仍缺 → 留空入库（差异见 _finalize_login docstring）。
        for _ in range(5):
            if auth_info.get("auth_header"):
                break
            page.wait_for_timeout(500)
            auth_info = _capture_auth_bundle(page)

        with SessionLocal() as db:
            bundle = _finalize_login(db, cookies, auth_info, via_aux_cookie)
        if bundle is None:
            # 辅助判定命中但 JWT 缺失：已置 failed，不入库（不静默造假连接）
            return
        logger.info(
            "雨课堂扫码连接成功（凭证 bundle 已加密入库：cookie %d 条，Authorization %s）",
            len(cookies), "已抓取" if bundle.get("auth_header") else "未取到",
        )
    except Exception as exc:  # noqa: BLE001  worker 内任何异常收敛为 failed
        logger.exception("雨课堂扫码中转失败：%s", type(exc).__name__)
        _set_state(state="failed", failed_reason=str(exc)[:300])
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
        if pw is not None:
            try:
                pw.stop()
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(user_data_dir, ignore_errors=True)

"""雨课堂会话客户端（v0.2.0 Step 2）。

- 从 yuketang_sessions 读密文 → auth.decrypt_cookies 解密出**凭证 bundle**
  （v1：cookies + auth_header 裸 JWT 等）→ httpx.Client（同域 base_url +
  ``Authorization: <裸 JWT>`` 请求头 + Cookie 注入**双要素**，缺一 401——
  真数据实测 2026-11-25，errcode 401002）→ ``get_json`` 统一 GET（调用间
  固定 0.3s 小间隔，串行、无重试风暴——对雨课堂的最小足迹）；
- 统一失效检测：HTTP 401 / 重定向到登录页 / errcode 登录态类错误 →
  ``AppError("yuketang_session_expired", ..., 401)``；
- bundle 旧形状（裸 cookie 数组 / 缺 auth_header）→ 视为失效走同一过期码
  （向后兼容：老会话直接提示重扫）；
- 无会话行 → ``AppError("yuketang_not_connected", ..., 400)`` 提示先连接；
- 日志脱敏：cookie/session/token 类键值过 ``CookieRedactFilter`` 后才出日志。
"""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import urlparse

import httpx

from app.errors import AppError
from app.integrations.yuketang.auth import decrypt_cookies

logger = logging.getLogger("grading")

# 同域 base_url（探查报告 §0：教师端 SPA 与业务接口同域）
BASE_URL = "https://changjiang.yuketang.cn"

# 请求间固定小间隔（秒）：克制策略，串行 + 无重试
REQUEST_INTERVAL_SECONDS = 0.3

# 单次请求超时
REQUEST_TIMEOUT_SECONDS = 15.0

# 登录页 URL 特征：重定向到这些路径 = 会话失效（探查报告 §0 登录入口）
_LOGIN_PATH_MARKERS = ("/web", "/login", "/passport", "/auth")


class CookieRedactFilter(logging.Filter):
    """日志脱敏 filter：把消息里 cookie/session/token 类键值对遮成 ***。

    纵深防御：正常代码路径根本不日志凭证，此 filter 兜底「意外把
    cookie/header 打进日志」（含异常消息透传）的场景。
    实现取渲染期遮蔽：包一层 record.getMessage()，msg 与 % 参数拼接后的
    最终文本统一过正则—— secret 藏在 msg 还是 args 里都逃不掉，
    也不会因遮蔽后丢失 % 占位符而炸 msg % args。
    """

    _PATTERN = re.compile(
        r"(?i)\b((?:cookie|set-cookie|session[_-]?id|sessionid|csrf[_-]?token|"
        r"access[_-]?token|token|authorization)[a-z0-9_'\"\-]*)"
        r"(\s*[:=]\s*)"
        r"[^\s;,']*"
    )
    _REPL = r"\1\2***"

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        try:
            original_get_message = record.getMessage

            def _masked_get_message() -> str:
                return self._PATTERN.sub(self._REPL, original_get_message())

            record.getMessage = _masked_get_message  # type: ignore[method-assign]
        except Exception:  # noqa: BLE001  脱敏失败宁可放过也不影响业务
            pass
        return True


_FILTER_INSTALLED = False


def install_cookie_redact_filter() -> None:
    """把脱敏 filter 挂到根 logger 的全部 handler + grading logger（幂等）。

    注：logging 的 filter 不随 propagation 传播，所以双挂——handler 级覆盖
    所有冒泡到根 handler 的记录，logger 级兜底无 handler 场景（测试）。
    """
    global _FILTER_INSTALLED
    if _FILTER_INSTALLED:
        return
    flt = CookieRedactFilter()
    root = logging.getLogger()
    for handler in root.handlers:
        handler.addFilter(flt)
    logging.getLogger("grading").addFilter(flt)
    _FILTER_INSTALLED = True


class YuketangClient:
    """同域双要素 GET 客户端：一个实例对应一次会话生命周期。

    双要素（真数据实测 2026-11-25）：``Authorization`` 请求头（bundle 里裸 JWT，
    无 Bearer 前缀）+ Cookie 注入，缺一即 401 errcode 401002。
    用完即弃（with 或直接丢给 GC）；每次请求间隔 0.3s（模块常量，测试可清零）。
    """

    def __init__(self, db) -> None:
        """从库行解密凭证 bundle 构建客户端；无行 → 400 yuketang_not_connected。"""
        from app.models import YuketangSession

        row = db.query(YuketangSession).first()
        if row is None:
            raise AppError(
                "yuketang_not_connected", "尚未连接雨课堂，请先扫码连接", status_code=400
            )

        bundle = decrypt_cookies(row.cookie_encrypted)
        self._session_row_id = row.id
        self._last_ok_at = row.last_ok_at
        self._db = db  # 构造时的请求级会话：last_ok_at 去抖刷新复用它，避免另开引擎

        # 双要素之 Authorization：旧形状 bundle（无 auth_header/为空）→ 视为失效
        # 提示重扫（向后兼容：老会话与抓取不完整都不再走「仅 Cookie」通道）
        auth_header = bundle.get("auth_header") or ""
        if not auth_header:
            raise AppError(
                "yuketang_session_expired",
                "雨课堂凭证缺少 Authorization（旧版会话或抓取不完整），请重新扫码连接",
                status_code=401,
            )
        self._auth_header = auth_header

        jar = httpx.Cookies()
        for c in bundle.get("cookies") or []:
            name = c.get("name")
            value = c.get("value")
            if not name or value is None:
                continue
            jar.set(
                name,
                value,
                domain=c.get("domain") or "changjiang.yuketang.cn",
                path=c.get("path") or "/",
            )

        self._http = httpx.Client(
            base_url=BASE_URL,
            headers={"Authorization": auth_header},  # 裸 JWT 原样，无 Bearer 前缀
            cookies=jar,
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,  # 重定向显式暴露给失效检测，不自动跟随
        )
        install_cookie_redact_filter()

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "YuketangClient":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ------------------------------------------------------------------
    # 统一 GET
    # ------------------------------------------------------------------

    def get_json(self, path: str, **params) -> dict:
        """统一 GET：间隔 → 请求 → 失效检测 → JSON。失败不自动重试。"""
        time.sleep(REQUEST_INTERVAL_SECONDS)
        try:
            resp = self._http.get(path, params=params or None)
        except httpx.HTTPError as exc:
            raise AppError(
                "yuketang_request_failed",
                f"雨课堂请求失败: {type(exc).__name__}",
                status_code=502,
            ) from exc
        self._check_response(resp)
        try:
            payload = resp.json()
        except ValueError as exc:
            raise AppError(
                "yuketang_request_failed",
                "雨课堂响应不是合法 JSON（可能已改版）",
                status_code=502,
            ) from exc
        self._check_payload(payload)
        self._touch_last_ok()
        return payload

    def get_data(self, path: str, **params):
        """GET 并取响应包络里的 data 字段（雨课堂业务接口统一形状）。"""
        payload = self.get_json(path, **params)
        if not isinstance(payload, dict) or "data" not in payload:
            raise AppError(
                "yuketang_request_failed",
                f"雨课堂响应缺少 data 字段: {path}",
                status_code=502,
            )
        return payload["data"]

    # ------------------------------------------------------------------
    # 失效检测
    # ------------------------------------------------------------------

    @staticmethod
    def _looks_like_login(url: str) -> bool:
        path = urlparse(url).path.lower()
        return any(path.startswith(m) or m in path for m in _LOGIN_PATH_MARKERS)

    def _check_response(self, resp: httpx.Response) -> None:
        """HTTP 层失效检测：401 / 重定向到登录页 → 401 过期码。"""
        if resp.status_code == 401:
            raise AppError(
                "yuketang_session_expired",
                "雨课堂登录态已失效，请重新扫码连接",
                status_code=401,
            )
        if 300 <= resp.status_code < 400:
            location = resp.headers.get("location", "")
            if self._looks_like_login(location):
                raise AppError(
                    "yuketang_session_expired",
                    "雨课堂会话被重定向到登录页，请重新扫码连接",
                    status_code=401,
                )
            raise AppError(
                "yuketang_request_failed",
                f"雨课堂响应异常重定向: {resp.status_code}",
                status_code=502,
            )
        if resp.status_code >= 400:
            raise AppError(
                "yuketang_request_failed",
                f"雨课堂接口返回 {resp.status_code}: {path_tail(resp.request.url)}",
                status_code=502,
            )

    def _check_payload(self, payload) -> None:
        """业务层失效检测：errcode 登录态类错误 → 401 过期码。"""
        if not isinstance(payload, dict):
            return
        errcode = payload.get("errcode", payload.get("code"))
        if errcode in (0, None):
            return
        errmsg = str(payload.get("errmsg") or payload.get("msg") or payload.get("message") or "")
        lowered = errmsg.lower()
        login_like = (
            any(kw in errmsg for kw in ("登录", "登陆", "鉴权", "权限"))
            or any(kw in lowered for kw in ("login", "auth", "permission", "unauthorized"))
        )
        if login_like or errcode in (401, 40001, 40002):
            raise AppError(
                "yuketang_session_expired",
                "雨课堂登录态已失效，请重新扫码连接",
                status_code=401,
            )
        raise AppError(
            "yuketang_request_failed",
            f"雨课堂接口业务错误 errcode={errcode}: {errmsg[:120]}",
            status_code=502,
        )

    def _touch_last_ok(self) -> None:
        """成功调用后刷新 last_ok_at（60s 去抖；复用请求级会话，独立小提交）。

        副作用评估（P-021 配方）：只 UPDATE yuketang_sessions 单行，
        与批改线程写的表无交集，不存在并发唯一键冲突面。
        """
        from datetime import datetime, timedelta

        from app.models import YuketangSession

        now = datetime.now()
        if self._last_ok_at and now - self._last_ok_at < timedelta(seconds=60):
            return
        try:
            row = self._db.get(YuketangSession, self._session_row_id)
            if row is not None:
                row.last_ok_at = now
                self._db.commit()
            self._last_ok_at = now
        except Exception:  # noqa: BLE001  统计性字段，失败不影响业务
            logger.debug("yuketang last_ok_at 更新失败（忽略）", exc_info=True)


def path_tail(url) -> str:
    """取 URL 的 path+query 尾段用于日志/错误消息（不带 host，避免凭证误伤面扩大）。"""
    text = str(url)
    parsed = urlparse(text)
    return f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path

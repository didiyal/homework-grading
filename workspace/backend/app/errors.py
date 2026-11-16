"""业务异常定义（从 main.py 拆出，避免 routers → main 的循环导入）。

统一响应约定：失败 {"ok": false, "code": .., "message": ..}，由 main.py 全局处理器序列化。
"""
from __future__ import annotations


class AppError(Exception):
    """业务异常：携带稳定 code 与人读 message，由全局处理器统一序列化。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

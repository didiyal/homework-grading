"""长江雨课堂集成（v0.2.0，探查报告 docs/development/v0.2.0/yuketang-api-recon.md）。

包内约定：
- 所有对外请求走 client.YuketangClient（同域 Cookie GET + 统一失效检测）；
- 接口事实以探查报告实测结构为准，未实测的接口在注释里显式标注；
- cookie 明文零落盘、零日志、零 API 回传。
"""

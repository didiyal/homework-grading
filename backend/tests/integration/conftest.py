"""集成测试公共夹具：实现已上移至 tests/conftest.py（client / db）。

保留此文件维持 tests/integration 包结构（pytest 目录级 conftest 链），内容为
re-import 转发，行为与原实现完全一致（隔离 data 目录 + SQLite 内存库）。
"""
from tests.conftest import client, db  # noqa: F401  re-export 供 integration 目录测试使用

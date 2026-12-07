"""集中配置：DB 连接、数据目录、LLM Provider。

纪律：key/连接串不入库、不进 Git，只从 backend/.env（或环境变量）读取。
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ 目录锚点：.env 与 data/ 都以它为基准，不受启动时工作目录影响
BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"


class Settings(BaseSettings):
    """pydantic-settings 配置类：字段名与 .env 键一一对应。"""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",  # .env 里的多余键不报错
    )

    # —— 数据库（MySQL 5.7 + PyMySQL，注意 5.7 不支持 CHECK 强制/函数默认值）——
    database_url: str = "mysql+pymysql://localhost/grading?charset=utf8mb4"

    # —— 数据目录：文件本体落盘（uploads/outputs），路径才入库 ——
    data_dir: str = "./data"

    # —— LLM Provider（OpenAI 兼容端点，GLM）——
    llm_provider: str = "glm"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    # 思考链开关（决策 D-19 复测发现：Ark coding 模型的思考 token 计入 max_completion_tokens
    # 预算，会把结构化输出 JSON 截断 ⇒ 需在请求体 extra_body 里显式关闭；GLM/Ark 均认此参数）
    llm_disable_thinking: bool = False

    # —— Pi Coding Agent 子进程（v0.3.0 加壳架构，D-35）——
    # LLM 判断内核 = Pi 子进程（--mode json headless）；模型/端点走 ~/.pi/agent/models.json
    # 自定义 provider（Ark plan/v3 openai-completions）。key 不在本仓，Pi 配置文件自持。
    pi_bin: str = ""           # pi 可执行文件路径；空 = 用 PATH 上的 pi
    pi_provider: str = "ark-coding"   # models.json 里的 provider 名
    pi_model: str = "ark-code-latest"  # 模型 id；空 = 用 provider 默认
    pi_timeout: float = 180.0  # 单次调用墙钟超时（看门狗；Pi 无内置超时）
    pi_timeout_vision: float = 240.0  # 多模态读图放宽（多图分批每批 ≤4 张）

    # —— 雨课堂会话凭证加密（v0.2.0，Fernet key）——
    # cookie 明文不出库：扫码抓到的全量 cookie 以 Fernet 加密落库，key 只从环境读取。
    # 空 = 每次启动自动生成临时密钥（重启后旧密文解不开 → 需重新扫码连接）。
    ykt_cookie_key: str = ""


@lru_cache
def get_settings() -> Settings:
    """全局单例配置（进程内只读一次 .env）。"""
    return Settings()


def data_root(settings: Settings | None = None) -> Path:
    """data_dir 绝对化单源：相对路径锚定 backend/（= BASE_DIR，与启动目录无关）。

    storage.py 的三处 `Path(get_settings().data_dir)` + 三层 parent 推导与
    ensure_data_dirs 的 `BASE_DIR / root` 实际等价（BASE_DIR = app/.. = backend/；
    从 services/ 数三层 parent 同样是 backend/）——此处统一为一个函数，
    路径基准不变（测试靠 patch data_dir 隔离数据，基准算歪会失去隔离）。

    settings 参数供调用方传自己命名空间里（可被测试 monkeypatch 的）settings
    实例；不传则用全局单例。
    """
    s = settings if settings is not None else get_settings()
    root = Path(s.data_dir)
    return root if root.is_absolute() else BASE_DIR / root


def ensure_data_dirs() -> None:
    """启动时自动创建 data/uploads 与 data/outputs（相对路径锚定 backend/）。"""
    root = data_root()
    (root / "uploads").mkdir(parents=True, exist_ok=True)
    (root / "outputs").mkdir(parents=True, exist_ok=True)

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def configuration_values(path: Path | None = None) -> dict[str, str]:
    """本地配置与进程环境共用一个入口，进程环境优先。"""
    values = {}
    config = path or ROOT / ".env.local"
    if config.exists():
        for line in config.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    values.update({k: v for k, v in os.environ.items() if k.startswith("PATHWAY_")})
    return values


def configuration_value(name: str) -> str | None:
    return configuration_values().get(name)


@dataclass(frozen=True)
class Settings:
    api_base_url: str
    api_key: str
    model: str
    database: Path
    max_concurrency: int = 3
    api_timeout: float = 300
    demo_access_username: str = ""
    demo_access_password: str = ""
    # 第二个模型：独立复核第一个模型对每条事实的类别、时间状态、否定和是否以前的情况；空值表示不复核。
    second_model: str = ""
    # 患者页内容翻译单独用的模型；空值表示和主模型相同。译文缓存按这个模型名区分。
    translation_model: str = ""

    def __post_init__(self):
        if not self.translation_model:
            object.__setattr__(self, "translation_model", self.model)

    @classmethod
    def load(cls, path: Path | None = None):
        values = configuration_values(path)
        database = Path(values.get("PATHWAY_DATABASE", ".runtime/pathway.sqlite3"))
        if not database.is_absolute():
            database = ROOT / database
        return cls(values.get("PATHWAY_API_BASE_URL", ""), values.get("PATHWAY_API_KEY", ""),
                   values.get("PATHWAY_MODEL", "gpt-6.1-sol"), database,
                   max(1, min(8, int(values.get("PATHWAY_MAX_CONCURRENCY", "3")))),
                   float(values.get("PATHWAY_API_TIMEOUT", "300")),
                   values.get("PATHWAY_DEMO_ACCESS_USERNAME", ""),
                   values.get("PATHWAY_DEMO_ACCESS_PASSWORD", ""),
                   values.get("PATHWAY_SECOND_MODEL", ""),
                   values.get("PATHWAY_TRANSLATION_MODEL", ""))

    def redact(self, value: str) -> str:
        return value.replace(self.api_key, "[redacted]") if self.api_key else value

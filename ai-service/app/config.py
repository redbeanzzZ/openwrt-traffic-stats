"""集中读取模型、内部 API 与会话配置，不将密钥暴露给前端。"""

from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 无论从哪个目录启动，都读取 ai-service/.env；容器环境变量优先。
ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(ENV_PATH)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = ""
    node_api_base_url: str = "http://127.0.0.1:3100"
    ai_request_timeout_sec: int = Field(default=180, ge=30, le=600)
    ai_session_ttl_sec: int = Field(default=7200, ge=60)
    ai_max_sessions: int = Field(default=100, ge=1, le=1000)
    ai_max_tool_rounds: int = Field(default=6, ge=1, le=10)
    wan_upload_mbps: float | None = Field(default=None, gt=0)
    wan_download_mbps: float | None = Field(default=None, gt=0)

    @field_validator("wan_upload_mbps", "wan_download_mbps", mode="before")
    @classmethod
    def empty_capacity(cls, value: object) -> object:
        """允许未配置的可选带宽保留空字符串。"""
        return None if value == "" else value

    @property
    def model_configured(self) -> bool:
        """服务可以无 Key 启动，聊天时再返回明确配置提示。"""
        return bool(
            self.anthropic_api_key.get_secret_value() and self.anthropic_model.strip()
        )


settings = Settings()

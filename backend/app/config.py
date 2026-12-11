from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TMB_",
        env_file=ROOT / ".env",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    api_id: int | None = None
    api_hash: SecretStr | None = None
    data_dir: Path = ROOT / "data"
    static_dir: Path = ROOT / "frontend" / "dist"
    port: int = 4173
    cache_mb: int = 512
    allowed_hosts: str = ""

    def prepare(self) -> None:
        for folder in ("", "sessions", "thumbnails", "chunks", "downloads"):
            path = self.data_dir / folder
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.chmod(0o700)

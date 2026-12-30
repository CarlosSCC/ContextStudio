from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict


class AppConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8080
    max_upload_mb: int = 50
    session_secret_key: str = ""
    cookie_secure: bool = False
    templates_dir: str = "templates"


class DatabaseConfig(BaseModel):
    sqlite_path: str = "./data/contextstudio.db"


class LocalAuthConfig(BaseModel):
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str = ""
    default_tenant_id: str = "default"
    session_ttl_hours: int = 24


class OidcAuthConfig(BaseModel):
    issuer_url: str = ""
    client_id: str = ""
    client_secret: str = ""


class AuthConfig(BaseModel):
    provider: Literal["disabled", "local", "oidc"] = "disabled"
    local: LocalAuthConfig = LocalAuthConfig()
    oidc: OidcAuthConfig = OidcAuthConfig()


class StorageConfig(BaseModel):
    endpoint_url: str = "http://localhost:9000"
    access_key: str = ""
    secret_key: str = ""
    bucket_name: str = "contextstudio-vault"


class VectorStoreConfig(BaseModel):
    host: str = "localhost"
    port: int = 8000


class EmbeddingsConfig(BaseModel):
    provider: Literal["local", "openai_compatible"] = "local"
    model_name: str = "all-MiniLM-L6-v2"
    dimensions: int = 384
    api_base_url: str = ""
    api_key: str = ""


class YamlConfigSource(PydanticBaseSettingsSource):
    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        import os

        config_path = Path(os.getenv("CONTEXTSTUDIO_CONFIG_PATH", "config.yaml"))
        if not config_path.exists():
            return {}
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CONTEXTSTUDIO_",
        env_nested_delimiter="__",
        extra="ignore",
    )

    app: AppConfig = AppConfig()
    database: DatabaseConfig = DatabaseConfig()
    auth: AuthConfig = AuthConfig()
    storage: StorageConfig = StorageConfig()
    vector_store: VectorStoreConfig = VectorStoreConfig()
    embeddings: EmbeddingsConfig = EmbeddingsConfig()

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            YamlConfigSource(settings_cls),
        )


def get_settings() -> Settings:
    return Settings()

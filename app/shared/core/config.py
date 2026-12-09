from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # .env에 모르는 키가 있어도 띄운다 — .env에 남은 옛 키 때문에 서버가 안 뜨면 안 된다.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "S.LSI 예산관리 플랫폼 API"
    database_url: str = "postgresql+psycopg://slsi:slsi@localhost:5432/slsi"
    cors_origins: list[str] = ["http://localhost:5173"]
    # 모델 키 · 모델 이름은 app/shared/core/llm_client.py가 .env에서 직접 읽는다.
    ds_api_base_url: str = ""
    ds_credential_key: str = ""
    ds_user_id: str = ""
    ds_system_name: str = ""
    ds_model: str = "Gemma4-ß261026"

settings = Settings()

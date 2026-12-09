from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # .env에 모르는 키가 있어도 띄운다 — .env에 남은 옛 키 때문에 서버가 안 뜨면 안 된다.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "S.LSI 예산관리 플랫폼 API"
    database_url: str = "postgresql+psycopg://slsi:slsi@localhost:5432/slsi"
    cors_origins: list[str] = ["http://localhost:5173"]
    # 쓰지 않는 공급자 설정 — 되살릴 때 chat.py · reason_translate.py의 주석 블록 + .env의 키를 같이 푼다.
    # anthropic_api_key: str = ""
    # anthropic_model: str = "claude-sonnet-5"
    chat_provider: str = "gemini"
    # ollama_base_url: str = "http://localhost:11434"
    # ollama_model: str = "gemma4:26b"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

settings = Settings()

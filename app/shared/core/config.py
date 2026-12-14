from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # .env에 모르는 키가 있어도 띄운다 — .env에 남은 옛 키 때문에 서버가 안 뜨면 안 된다.
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "S.LSI 예산관리 플랫폼 API"
    # dev(개발) | prod(운영). dev에서는 업로드 반영 시 전실행 잠금을 걸지도, 읽지도 않는다 — 같은 달을 거듭 올려
    # 시험할 수 있게. 빠뜨리면 prod다(운영에서 잠금이 빠지는 쪽이 더 위험하다).
    app_mode: Literal["dev", "prod"] = "prod"
    database_url: str = "postgresql+psycopg://slsi:slsi@localhost:5432/slsi"
    cors_origins: list[str] = ["http://localhost:5173"]
    # 사내 모델 서버. 주소가 있으면 app/shared/core/llm_client.py가 챗봇 · 번역 모두 이 서버로 보낸다.
    ds_api_base_url: str = ""
    ds_credential_key: str = ""
    ds_user_id: str = ""
    ds_system_name: str = ""
    ds_model: str = "Gemma4-261026"
    # 가공용 코드 실행(app/shared/core/sandbox.py). off면 실행하지 않는다 — 격리 수단을 고른 서버에서만 켠다.
    # seatbelt: macOS 개발용 · container: docker/podman(운영용, sandbox_image 필요).
    sandbox_backend: Literal["off", "seatbelt", "container"] = "off"
    # seatbelt에서 쓸 인터프리터(가공용 라이브러리를 깐 가상환경의 bin/python). 비우면 표준 라이브러리만 쓴다.
    sandbox_python: str = ""
    sandbox_runtime: str = "docker"
    sandbox_image: str = ""
    # 스킬 폴더(app/shared/core/skills.py). 상대 경로는 backend/ 기준이다.
    skills_dir: str = "skills"

settings = Settings()

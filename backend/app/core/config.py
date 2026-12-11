from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]  # C:\zzap-monitor\backend
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"      # загруженные прайсы
RESULTS_DIR = DATA_DIR / "results"     # результаты проверок
PROGRESS_DIR = DATA_DIR / "progress"   # промежуточный прогресс
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"
FIXTURES_DIR = BASE_DIR / "tests" / "fixtures"


class Settings(BaseSettings):
    # utf-8-sig: Блокнот иногда пишет в начало файла невидимый символ BOM
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env", env_file_encoding="utf-8-sig", extra="ignore"
    )

    zzap_api_key: str = ""
    zzap_region: int = 1
    zzap_type_request: int = 4
    request_pause: float = 3.05       # пауза между запросами, секунд
    retry_429_wait: float = 12.0      # пауза после ответа "слишком часто"
    max_retries: int = 5
    exclude_sellers: str = ""         # несколько продавцов через ;
    max_days: int | None = None       # срок по умолчанию; None = любой срок

    @property
    def excluded(self) -> set[str]:
        return {s.strip().lower() for s in self.exclude_sellers.split(";") if s.strip()}


settings = Settings()

for _folder in (DATA_DIR, UPLOAD_DIR, RESULTS_DIR, PROGRESS_DIR,
                STATIC_DIR, TEMPLATES_DIR, FIXTURES_DIR):
    _folder.mkdir(parents=True, exist_ok=True)
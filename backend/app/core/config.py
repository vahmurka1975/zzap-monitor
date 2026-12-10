from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    zzap_api_key: str = ""
    zzap_region: int = 1
    request_pause: float = 3.05
    retry_429_wait: float = 12.0
    max_retries: int = 5
    exclude_sellers: str = ""

    @property
    def excluded(self) -> set[str]:
        return {s.strip().lower() for s in self.exclude_sellers.split(";") if s.strip()}


settings = Settings()

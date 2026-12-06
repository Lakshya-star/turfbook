from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables (.env)."""

    APP_NAME: str = "TurfBook"
    APP_ENV: str = "development"
    DEBUG: bool = True

    DATABASE_URL: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/turfbook"

    # Auth settings (used in Phase 2)
    JWT_SECRET_KEY: str = "change-me-in-env"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 60

    # Pricing rules (used in Phase 3)
    APP_TIMEZONE: str = "Asia/Kolkata"
    PEAK_PRICE_MULTIPLIER: float = 1.30
    PEAK_WEEKDAY_START_HOUR: int = 18
    PEAK_WEEKDAY_END_HOUR: int = 22
    # Python weekday(): 5 = Saturday, 6 = Sunday
    PEAK_WEEKEND_DAYS: tuple[int, ...] = (5, 6)

    # Hold rules (used in Phase 4)
    HOLD_DURATION_MINUTES: int = 10
    MAX_ACTIVE_HOLDS_PER_USER: int = 2

    # Cashfree sandbox settings (used in Phase 5)
    CASHFREE_ENV: str = "SANDBOX"
    CASHFREE_APP_ID: str = ""
    CASHFREE_SECRET_KEY: str = ""
    CASHFREE_WEBHOOK_SECRET: str = ""
    FRONTEND_BASE_URL: str = "http://127.0.0.1:8000"

    # Refund policy (used in Phase 6)
    REFUND_FULL_HOURS: int = 24
    REFUND_PARTIAL_HOURS: int = 2
    REFUND_PARTIAL_PERCENT: int = 50

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def sqlalchemy_database_url(self) -> str:
        # Render and some Postgres hosts provide "postgres://", which SQLAlchemy 2 rejects.
        if self.DATABASE_URL.startswith("postgres://"):
            return self.DATABASE_URL.replace("postgres://", "postgresql+psycopg2://", 1)
        if self.DATABASE_URL.startswith("postgresql://") and "+psycopg2" not in self.DATABASE_URL:
            return self.DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://", 1)
        return self.DATABASE_URL


settings = Settings()

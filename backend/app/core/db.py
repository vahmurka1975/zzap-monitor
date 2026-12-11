import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import ForeignKey, String, UniqueConstraint, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR.parent / ".env")

DATABASE_URL = os.getenv("DATABASE_URL") or f"sqlite:///{(BACKEND_DIR / 'data' / 'monitor.db').as_posix()}"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
if engine.url.get_backend_name() == "sqlite" and engine.url.database:
    Path(engine.url.database).parent.mkdir(parents=True, exist_ok=True)

Session = sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Item(Base):
    """Позиция прайса: артикул + бренд."""
    __tablename__ = "items"
    __table_args__ = (UniqueConstraint("article", "brand"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    article: Mapped[str] = mapped_column(String(100), index=True)
    brand: Mapped[str] = mapped_column(String(100))
    qty: Mapped[int | None]
    price_own: Mapped[float | None]


class Check(Base):
    """Одна проверка позиции на ZZap."""
    __tablename__ = "checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    checked_at: Mapped[datetime] = mapped_column(default=datetime.now)
    status: Mapped[str] = mapped_column(String(20))
    n_offers: Mapped[int] = mapped_column(default=0)
    n_sellers: Mapped[int] = mapped_column(default=0)
    market_min: Mapped[float | None]
    market_median: Mapped[float | None]
    min_days: Mapped[int | None]
    cheapest_seller: Mapped[str] = mapped_column(String(200), default="")
    truncated: Mapped[bool] = mapped_column(default=False)
    offers: Mapped[list["OfferRow"]] = relationship(cascade="all, delete-orphan")


class OfferRow(Base):
    """Все предложения из ответа ZZap, без фильтра по сроку."""
    __tablename__ = "offers"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("checks.id"), index=True)
    price: Mapped[float | None]
    seller: Mapped[str] = mapped_column(String(200), default="")
    days: Mapped[int | None]
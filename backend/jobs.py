import asyncio
import io
import math
from datetime import datetime

import pandas as pd
from sqlalchemy import ForeignKey, String, func, select, update
from sqlalchemy.orm import Mapped, mapped_column, relationship

from config import settings
from db import Base, Check, Item, OfferRow, Session
from pricing import API_PAGE_LIMIT, analyze
from zzap import parse_price

# Номера колонок прайса, считая с нуля
COL_ART, COL_BRAND, COL_NAME, COL_QTY, COL_PRICE = 0, 1, 2, 3, 4

STATES = {"new": "в очереди", "running": "идёт проверка", "paused": "остановлено", "done": "готово"}


class Job(Base):
    """Одна загрузка прайса."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(default=datetime.now)
    max_days: Mapped[int | None]
    state: Mapped[str] = mapped_column(String(20), default="new")
    rows: Mapped[list["JobRow"]] = relationship(cascade="all, delete-orphan")


class JobRow(Base):
    """Строка прайса в задании и её результат."""
    __tablename__ = "job_rows"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    name: Mapped[str] = mapped_column(String(300), default="")
    check_id: Mapped[int | None] = mapped_column(ForeignKey("checks.id"))
    error: Mapped[str | None] = mapped_column(String(300))
    item: Mapped[Item] = relationship()
    check: Mapped[Check | None] = relationship()


# ---------- импорт прайса ----------

def _cell(v) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return str(v).strip()


def read_price(content: bytes) -> list[dict]:
    df = pd.read_excel(io.BytesIO(content), header=None, dtype=str)
    if df.shape[1] <= COL_PRICE:
        raise ValueError(f"в файле {df.shape[1]} колонок, ожидается не меньше {COL_PRICE + 1}")
    rows = []
    for r in df.itertuples(index=False):
        art, brand = _cell(r[COL_ART]), _cell(r[COL_BRAND])
        price = parse_price(_cell(r[COL_PRICE]))
        if not art or not brand or price is None:
            continue  # заголовок и пустые строки
        qty = parse_price(_cell(r[COL_QTY]))
        rows.append({
            "art": art, "brand": brand, "name": _cell(r[COL_NAME]),
            "qty": int(qty) if qty else None, "price": price,
        })
    return rows


def create_job(filename: str, rows: list[dict], max_days: int | None) -> int:
    with Session() as s, s.begin():
        job = Job(filename=filename, max_days=max_days)
        s.add(job)
        for r in rows:
            item = s.scalar(select(Item).where(Item.article == r["art"], Item.brand == r["brand"]))
            if item is None:
                item = Item(article=r["art"], brand=r["brand"])
                s.add(item)
            item.qty, item.price_own = r["qty"], r["price"]
            job.rows.append(JobRow(item=item, name=r["name"]))
        s.flush()
        return job.id


# ---------- фоновая проверка ----------

_tasks: dict[int, asyncio.Task] = {}


def _set_state(job_id: int, state: str):
    with Session() as s, s.begin():
        s.get(Job, job_id).state = state


def is_running(job_id: int) -> bool:
    t = _tasks.get(job_id)
    return t is not None and not t.done()


def start(job_id: int, client):
    if not is_running(job_id):
        _tasks[job_id] = asyncio.create_task(_run(job_id, client))


def stop(job_id: int):
    if is_running(job_id):
        _tasks[job_id].cancel()


def pause_running():
    """После перезапуска сервера задач в памяти нет, помечаем их остановленными."""
    with Session() as s, s.begin():
        s.execute(update(Job).where(Job.state == "running").values(state="paused"))


def retry_errors(job_id: int):
    with Session() as s, s.begin():
        s.execute(update(JobRow).where(JobRow.job_id == job_id, JobRow.error.is_not(None))
                  .values(error=None))


def _save(row_id: int, offers, max_days: int | None):
    if max_days is not None:
        filtered = [o for o in offers if o.days is not None and o.days <= max_days]
    else:
        filtered = offers
    st = analyze(filtered, settings.excluded)
    st.truncated = len(offers) >= API_PAGE_LIMIT  # считаем по полному ответу
    with Session() as s, s.begin():
        jr = s.get(JobRow, row_id)
        check = Check(item_id=jr.item_id, status="ok" if st.n_offers else "no_offers", **vars(st))
        check.offers = [OfferRow(price=o.price, seller=o.seller, days=o.days) for o in offers]
        s.add(check)
        s.flush()
        jr.check_id = check.id


async def _run(job_id: int, client):
    _set_state(job_id, "running")
    with Session() as s:
        max_days = s.get(Job, job_id).max_days
    try:
        while True:
            with Session() as s:
                jr = s.scalar(select(JobRow).where(
                    JobRow.job_id == job_id, JobRow.check_id.is_(None), JobRow.error.is_(None)
                ).order_by(JobRow.id).limit(1))
                if jr is None:
                    break
                row_id, art, brand = jr.id, jr.item.article, jr.item.brand
            try:
                _, offers = await client.search(art, brand)
                _save(row_id, offers, max_days)
            except Exception as e:
                with Session() as s, s.begin():
                    s.get(JobRow, row_id).error = f"{type(e).__name__}: {e}"[:300]
        _set_state(job_id, "done")
    except asyncio.CancelledError:
        _set_state(job_id, "paused")
        raise


# ---------- прогресс и отчёт ----------

def progress(job_id: int) -> dict | None:
    with Session() as s:
        job = s.get(Job, job_id)
        if job is None:
            return None
        base = select(func.count()).select_from(JobRow).where(JobRow.job_id == job_id)
        return {
            "id": job.id, "filename": job.filename, "created_at": job.created_at,
            "max_days": job.max_days, "state": job.state,
            "total": s.scalar(base),
            "done": s.scalar(base.where(JobRow.check_id.is_not(None))),
            "errors": s.scalar(base.where(JobRow.error.is_not(None))),
        }


def list_jobs() -> list[dict]:
    with Session() as s:
        ids = s.scalars(select(Job.id).order_by(Job.id.desc())).all()
    return [progress(i) for i in ids]


def verdict(price_own, qty, market_min) -> tuple[str, float]:
    if market_min is None:
        return "нет предложений", 0
    if price_own is None:
        return "нет вашей цены", 0
    if price_own <= market_min:
        return "самая низкая цена", 0
    pct = round((price_own / market_min - 1) * 100)
    return f"дороже рынка на {pct}%", round((price_own - market_min) * (qty or 1))


def report_rows(job_id: int) -> list[dict]:
    out = []
    with Session() as s:
        for jr in s.scalars(select(JobRow).where(JobRow.job_id == job_id).order_by(JobRow.id)):
            it, ch = jr.item, jr.check
            if ch:
                status, loss = verdict(it.price_own, it.qty, ch.market_min)
            else:
                status, loss = ("сбой" if jr.error else "не проверено"), 0
            out.append({
                "Артикул": it.article, "Бренд": it.brand, "Наименование": jr.name,
                "Кол-во": it.qty, "Ваша цена": it.price_own,
                "Предложений": ch.n_offers if ch else None,
                "Продавцов": ch.n_sellers if ch else None,
                "Мин. цена": ch.market_min if ch else None,
                "Медиана": ch.market_median if ch else None,
                "Мин. срок": ch.min_days if ch else None,
                "Дешевле всех": ch.cheapest_seller if ch else "",
                "Статус": status, "Потери": loss,
                "Ответ обрезан": ("да" if ch.truncated else "") if ch else "",
                "Ошибка": jr.error or "",
                "Проверено": ch.checked_at.strftime("%d.%m.%Y %H:%M") if ch else "",
            })
    return out


def export_xlsx(job_id: int) -> bytes:
    df = pd.DataFrame(report_rows(job_id)).sort_values("Потери", ascending=False)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="Отчёт")
        ws = w.sheets["Отчёт"]
        ws.freeze_panes = "A2"
        for col in ws.columns:
            width = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(width + 2, 50)
    return buf.getvalue()

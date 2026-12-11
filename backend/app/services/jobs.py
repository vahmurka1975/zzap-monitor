"""Проверка целого прайса в фоне: задания, прогресс, отчёт."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import pandas as pd
from sqlalchemy import select

from app.core.config import settings
from app.core.db import Check, Item, OfferRow, Session
from app.services.pricing.analysis import analyze, filter_by_days
from app.services.zzap.parser import ZzapError

# Номера колонок в прайсе. Счёт с нуля: 0=A, 1=B, ...
COL_ART = 0
COL_BRAND = 1
COL_NAME = 2
COL_QTY = 3
COL_PRICE = 4
COL_COST = 5  # F — закупочная цена (необязательная)

REQUEST_PAUSE = 3      # пауза между запросами к ZZap, сек
MAX_ERRORS_IN_ROW = 5  # после N сбоев подряд останавливаем проверку

# Папка с заданиями
JOBS_DIR = Path(__file__).resolve().parent / "jobs_data"

ST_NONE = "нет предложений"
ST_EXPENSIVE = "дороже рынка"
ST_OK = "не дороже рынка"

FIELDS = [
    "idx", "art", "brand", "name", "qty", "price_own", "n_offers", "n_sellers",
    "market_min", "market_median", "market_avg_top3", "min_days",
    "cheapest_seller", "status", "loss",
]

TITLES = {
    "art": "Артикул",
    "brand": "Бренд",
    "name": "Наименование",
    "qty": "Количество",
    "price_own": "Ваша цена",
    "n_offers": "Предложений",
    "n_sellers": "Продавцов",
    "market_min": "Минимум рынка",
    "market_median": "Медиана рынка",
    "market_avg_top3": "Средняя цена 3 самых дешёвых продавцов",
    "min_days": "Мин. срок, дн.",
    "cheapest_seller": "Дешевле всех",
    "status": "Статус",
    "loss": "Разница с минимумом × кол-во",
}

NUMERIC = [
    "qty", "price_own", "n_offers", "n_sellers",
    "market_min", "market_median", "market_avg_top3", "min_days", "loss",
]

_ID_RE = re.compile(r"[0-9a-f]{32}")
_tasks: dict[str, asyncio.Task] = {}


# --- служебное ---

def _parse_created(value):
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    s = str(value).strip()
    try:
        return datetime.fromisoformat(s)
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except Exception:
            continue
    return None


def _state_for_save(state: dict) -> dict:
    out = dict(state)
    for k in ("created", "created_at"):
        v = out.get(k)
        if isinstance(v, datetime):
            out[k] = v.replace(microsecond=0).isoformat(sep=" ")
    return out


def _safe_int(v, default=0):
    try:
        return int(v)
    except Exception:
        return default


def _safe_float(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default


# --- БД (история проверок) ---

def save_check(art, brand, offers):
    # В БД пишем полный ответ без фильтра по срокам, для сопоставимой истории
    st_all = analyze(offers, settings.excluded)
    with Session() as s, s.begin():
        item = s.scalar(select(Item).where(Item.article == art, Item.brand == brand))
        if item is None:
            item = Item(article=art, brand=brand)
            s.add(item)
        # Определяем реальные внешние ключи из локальных моделей, а не имя relationship.
        from sqlalchemy import inspect
        def parent_key(child, parent):
            target = inspect(type(parent))
            mapper = inspect(child)
            pairs = [(prop.key, target.get_property_by_column(fk.column).key)
                     for prop in mapper.column_attrs for col in prop.columns
                     for fk in col.foreign_keys if fk.column.table is target.local_table]
            if len(pairs) != 1:
                raise ValueError(f"Неоднозначная связь {child.__name__} → {type(parent).__name__}; нужен app/core/db.py")
            dest, source = pairs[0]
            return {dest: getattr(parent, source)}
        s.flush()
        summary = dict(vars(st_all), status="ok" if st_all.n_offers else "no_offers")
        check = Check(**parent_key(Check, item), **{k: v for k, v in summary.items() if k in inspect(Check).column_attrs})
        s.add(check)
        s.flush()
        for o in offers:
            s.add(OfferRow(**parent_key(OfferRow, check), price=o.price, seller=o.seller, days=o.days))
    return st_all


# --- чтение прайса ---

def _to_text(v):
    if pd.isna(v):
        return ""
    s = str(v).strip()
    if re.fullmatch(r"\d+\.0", s):  # Excel иногда даёт 12345 как 12345.0
        s = s[:-2]
    return s


def _to_number(v):
    s = str(v).replace(" ", "").replace("\xa0", "").replace(",", ".")
    try:
        x = float(s)
    except ValueError:
        return None
    return None if x != x else x  # NaN -> None


def read_price(path: Path) -> list[dict]:
    if path.suffix.lower() == ".csv":
        try:
            df = pd.read_csv(
                path,
                header=None,
                sep=None,
                engine="python",
                dtype=str,
                encoding="utf-8-sig",
            )
        except UnicodeDecodeError:
            df = pd.read_csv(
                path,
                header=None,
                sep=None,
                engine="python",
                dtype=str,
                encoding="cp1251",
            )
    else:
        df = pd.read_excel(path, header=None, dtype=str)

    if df.shape[1] <= max(COL_ART, COL_BRAND, COL_QTY, COL_PRICE):
        return []

    items = []
    for row in df.itertuples(index=False):
        art = _to_text(row[COL_ART])
        brand = _to_text(row[COL_BRAND])
        price = _to_number(row[COL_PRICE])
        qty = _to_number(row[COL_QTY])

        if not art or not brand or price is None:
            continue  # заголовок/пустая строка

        name = _to_text(row[COL_NAME]) if df.shape[1] > COL_NAME else ""
        cost = _to_number(row[COL_COST]) if len(row) > COL_COST else None

        items.append({
            "art": art,
            "brand": brand,
            "name": name,
            "qty": int(qty or 0),
            "price": price,
            "cost": cost,
        })
    return items


# --- хранение заданий ---

def _dir(job_id: str) -> Path:
    if not _ID_RE.fullmatch(job_id or ""):
        raise ValueError("Неверный номер задания")
    return JOBS_DIR / job_id


def load_state(job_id: str):
    try:
        path = _dir(job_id) / "state.json"
    except ValueError:
        return None
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_state(state: dict):
    state = _state_for_save(state)
    path = _dir(state["id"]) / "state.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _update(job_id: str, **changes):
    state = load_state(job_id)
    if not state:
        raise ValueError("Задание не найдено")
    state.update(changes)
    save_state(state)
    return state


def load_results(job_id: str) -> list[dict]:
    path = _dir(job_id) / "results.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _append_result(job_id: str, row: dict):
    path = _dir(job_id) / "results.csv"
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def _rewrite_results(job_id: str, rows: list[dict]):
    path = _dir(job_id) / "results.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow(r)


def list_jobs() -> list[dict]:
    if not JOBS_DIR.exists():
        return []

    out = []
    for p in JOBS_DIR.iterdir():
        if not p.is_dir():
            continue
        s = load_state(p.name)
        if not s:
            continue

        # Нормализация ключей под шаблоны/UI
        s["id"] = s.get("id") or p.name
        s["state"] = s.get("status") or s.get("state") or "stopped"
        s["done"] = len(load_results(s["id"]))

        created_raw = s.get("created_at") or s.get("created")
        created_dt = _parse_created(created_raw)
        s["created_at"] = created_dt or datetime.fromtimestamp(0)

        out.append(s)

    return sorted(out, key=lambda x: x["created_at"], reverse=True)


def create_job(filename: str, content: bytes, max_days):
    suffix = Path(filename).suffix.lower()
    if suffix not in (".xlsx", ".csv"):
        raise ValueError("Нужен файл .xlsx или .csv")

    job_id = uuid.uuid4().hex
    d = JOBS_DIR / job_id
    d.mkdir(parents=True, exist_ok=False)

    price_path = d / f"price{suffix}"
    price_path.write_bytes(content)

    try:
        items = read_price(price_path)
    except Exception as e:
        shutil.rmtree(d, ignore_errors=True)
        raise ValueError(f"Не удалось прочитать файл: {type(e).__name__}: {e}") from e

    if not items:
        shutil.rmtree(d, ignore_errors=True)
        raise ValueError("В файле не нашлось ни одной позиции. Проверьте номера колонок в начале jobs.py")

    (d / "items.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")

    created = datetime.now().replace(microsecond=0).isoformat(sep=" ")
    state = {
        "id": job_id,
        "filename": Path(filename).name,
        "created": created,      # совместимость
        "created_at": created,   # новый ключ
        "max_days": max_days,
        "total": len(items),
        "status": "stopped",
        "errors": 0,
        "message": "",
    }
    save_state(state)
    return state


# --- фоновая проверка ---

def _make_row(idx, it, stat):
    price = it["price"]
    qty = it["qty"]
    m = stat.market_min

    if not stat.n_offers or m is None:
        status, loss = ST_NONE, 0
    elif price > m:
        status, loss = ST_EXPENSIVE, round((price - m) * qty, 2)
    else:
        status, loss = ST_OK, 0

    return {
        "idx": idx,
        "art": it["art"],
        "brand": it["brand"],
        "name": it["name"],
        "qty": qty,
        "price_own": price,
        "n_offers": stat.n_offers,
        "n_sellers": stat.n_sellers,
        "market_min": m,
        "market_median": stat.market_median,
        "market_avg_top3": stat.market_avg_top3,
        "min_days": stat.min_days,
        "cheapest_seller": stat.cheapest_seller,
        "status": status,
        "loss": loss,
    }


def _make_error_row(idx, it, err_text: str):
    err = (err_text or "").strip().replace("\n", " ")
    if len(err) > 240:
        err = err[:240] + "..."
    return {
        "idx": idx,
        "art": it.get("art", ""),
        "brand": it.get("brand", ""),
        "name": it.get("name", ""),
        "qty": it.get("qty", 0),
        "price_own": it.get("price", 0),
        "n_offers": 0,
        "n_sellers": 0,
        "market_min": "",
        "market_median": "",
        "market_avg_top3": "",
        "min_days": "",
        "cheapest_seller": "",
        "status": f"ошибка: {err}" if err else "ошибка",
        "loss": 0,
    }


async def _run(job_id: str, client):
    state = load_state(job_id)
    if not state:
        return

    items_path = _dir(job_id) / "items.json"
    items = json.loads(items_path.read_text(encoding="utf-8"))

    done = set()
    for r in load_results(job_id):
        try:
            done.add(int(r.get("idx", -1)))
        except Exception:
            continue

    max_days = state.get("max_days")
    errors = 0
    errors_in_row = 0

    try:
        for idx, it in enumerate(items):
            if idx in done:
                continue

            try:
                _raw, offers = await asyncio.wait_for(client.search(it["art"], it["brand"]), timeout=60)
            except (ZzapError, httpx.HTTPError, asyncio.TimeoutError) as e:
                errors += 1
                errors_in_row += 1

                _append_result(job_id, _make_error_row(idx, it, str(e)))
                _update(job_id, errors=errors, message=f"Сбой по {it['art']} {it['brand']}: {e}")

                if errors_in_row >= MAX_ERRORS_IN_ROW:
                    _update(
                        job_id,
                        status="error",
                        message=f"{errors_in_row} сбоев подряд, проверка остановлена. Последний: {e}",
                    )
                    return

                await asyncio.sleep(1)
                continue

            errors_in_row = 0

            await asyncio.to_thread(save_check, it["art"], it["brand"], offers)
            stat = analyze(filter_by_days(offers, max_days), settings.excluded)
            _append_result(job_id, _make_row(idx, it, stat))

            await asyncio.sleep(REQUEST_PAUSE)

    except asyncio.CancelledError:
        # статус проставляет stop()
        return
    except NotImplementedError as e:
        _update(job_id, status="error", message=str(e))
        return
    except Exception as e:
        _update(job_id, status="error", message=f"{type(e).__name__}: {e}")
        return

    left = len(items) - len(load_results(job_id))
    if left == 0:
        _update(job_id, status="done", message="")
    else:
        _update(
            job_id,
            status="stopped",
            message=f"Не удалось проверить {left} поз. Нажмите «Продолжить», чтобы повторить.",
        )


def is_running(job_id: str) -> bool:
    t = _tasks.get(job_id)
    return t is not None and not t.done()


def start(job_id: str, client):
    if is_running(job_id):
        return
    if not load_state(job_id):
        return
    _update(job_id, status="running", errors=0, message="")
    _tasks[job_id] = asyncio.create_task(_run(job_id, client))


def stop(job_id: str, message="Остановлено вручную"):
    task = _tasks.pop(job_id, None)
    if task and not task.done():
        task.cancel()

    s = load_state(job_id)
    if s and s.get("status") == "running":
        _update(job_id, status="stopped", message=message)


async def stop_all():
    # Вызывается при остановке сервера (Ctrl+C)
    running = [t for t in _tasks.values() if not t.done()]
    for job_id in list(_tasks):
        stop(job_id, "Сервер был остановлен. Нажмите «Продолжить».")
    await asyncio.gather(*running, return_exceptions=True)


def mark_interrupted():
    # Вызывается при старте сервера: running -> stopped после аварийного рестарта
    for s in list_jobs():
        if (s.get("status") or s.get("state")) == "running":
            s["status"] = "stopped"
            s["state"] = "stopped"
            s["message"] = "Сервер был перезапущен. Нажмите «Продолжить»."
            save_state(s)


# --- отчёт ---

def build_report(job_id: str) -> bytes:
    rows = sorted(load_results(job_id), key=lambda r: _safe_int(r.get("idx", 0)))
    df = pd.DataFrame(rows, columns=FIELDS).drop(columns=["idx"], errors="ignore")

    for col in NUMERIC:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.rename(columns=TITLES)

    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    return buf.getvalue()


# --- совместимость со старым main.py ---

STATES = {
    "running": "В работе",
    "stopped": "Остановлено",
    "done": "Готово",
    "error": "Ошибка",
}


def pause_running():
    mark_interrupted()


def progress(job_id: str):
    s = load_state(job_id)
    if s is None:
        return None

    done = len(load_results(job_id))
    out = dict(s)
    out["state"] = out.get("status") or out.get("state") or "stopped"
    out["done"] = done
    out["left"] = max(out.get("total", 0) - done, 0)
    return out


def report_rows(job_id: str):
    rows = []
    for r in load_results(job_id):
        rows.append({
            "Артикул": r.get("art", ""),
            "Бренд": r.get("brand", ""),
            "Наименование": r.get("name", ""),
            "Количество": int(_safe_float(r.get("qty", 0), 0)),
            "Ваша цена": _safe_float(r.get("price_own", 0)),
            "Мин. цена": _safe_float(r.get("market_min"), default=None),
            "Дешевле всех": r.get("cheapest_seller") or "—",
            "Медиана рынка": _safe_float(r.get("market_median", 0)),
            TITLES["market_avg_top3"]: _safe_float(
                r.get("market_avg_top3"), default=None
            ),
            "Потери": _safe_float(r.get("loss", 0)),
            "Статус": r.get("status", ""),
        })
    return rows


def retry_errors(job_id: str):
    # Удаляем строки с ошибками, чтобы _run обработал их повторно (по idx)
    rows = load_results(job_id)
    def is_error_row(row):
        status = str(row.get("status", "")).strip().lower()
        return status == "ошибка" or status.startswith("ошибка:")

    keep = [r for r in rows if not is_error_row(r)]
    if len(keep) != len(rows):
        _rewrite_results(job_id, keep)

    s = load_state(job_id)
    if s:
        _update(job_id, status="stopped", errors=0, message="")


# Если где-то в старом коде ещё вызывается export_xlsx:
def export_xlsx(job_id: str) -> bytes:
    return build_report(job_id)
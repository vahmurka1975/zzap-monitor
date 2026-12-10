from pathlib import Path
import io
import os

import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")

app = FastAPI(title="ZZap Мониторинг")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# Какие названия колонок в прайсе мы понимаем
COLUMN_ALIASES = {
    "art": ["art", "артикул", "номер", "код"],
    "brand": ["brand", "бренд", "производитель"],
    "price": ["price", "цена"],
    "qty": ["qty", "количество", "кол-во", "остаток", "наличие"],
}


def read_price(content: bytes, filename: str) -> pd.DataFrame:
    name = filename.lower()
    if name.endswith(".xlsx"):
        df = pd.read_excel(io.BytesIO(content))
    elif name.endswith(".csv"):
        try:
            df = pd.read_csv(io.BytesIO(content), sep=None, engine="python", encoding="utf-8-sig")
        except UnicodeDecodeError:
            df = pd.read_csv(io.BytesIO(content), sep=None, engine="python", encoding="cp1251")
    else:
        raise ValueError("Поддерживаются только файлы .xlsx и .csv")

    rename = {}
    for col in df.columns:
        low = str(col).strip().lower()
        for key, aliases in COLUMN_ALIASES.items():
            if low in aliases and key not in rename.values():
                rename[col] = key
    df = df.rename(columns=rename)

    missing = [k for k in COLUMN_ALIASES if k not in df.columns]
    if missing:
        found = ", ".join(map(str, df.columns))
        raise ValueError(f"Не найдены колонки: {', '.join(missing)}. В файле есть: {found}")

    df = df[list(COLUMN_ALIASES)].dropna(subset=["art", "brand"])
    df["art"] = df["art"].astype(str).str.strip()
    df["brand"] = df["brand"].astype(str).str.strip()
    for col in ("price", "qty"):
        df[col] = pd.to_numeric(
            df[col].astype(str).str.replace(r"[\s\u00a0]", "", regex=True).str.replace(",", "."),
            errors="coerce",
        )
    return df


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    has_key = bool(os.getenv("ZZAP_API_KEY"))
    return templates.TemplateResponse(request, "index.html", {"has_key": has_key})


@app.post("/upload", response_class=HTMLResponse)
async def upload(request: Request, file: UploadFile = File(...)):
    content = await file.read()
    try:
        df = read_price(content, file.filename or "")
    except Exception as e:
        return templates.TemplateResponse(request, "_preview.html", {"error": str(e)})
    return templates.TemplateResponse(
        request,
        "_preview.html",
        {"total": len(df), "rows": df.head(20).to_dict("records")},
    )


@app.get("/health")
def health():
    return {"status": "ok"}

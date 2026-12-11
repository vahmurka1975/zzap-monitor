import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.core.db import Base, engine
from app.services import jobs
from app.services.zzap.client import ZzapClient

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
client: ZzapClient | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global client
    Base.metadata.create_all(engine)
    jobs.mark_interrupted()  # после перезапуска помечаем "running" как остановленные
    client = ZzapClient()
    try:
        yield
    finally:
        await jobs.stop_all()
        if client is not None:
            await client.aclose()


app = FastAPI(title="ZZap Мониторинг", lifespan=lifespan)


def _require_client() -> ZzapClient:
    if client is None:
        raise HTTPException(status_code=503, detail="Клиент ZZap не инициализирован")
    return client


def _job_or_404(job_id: str) -> dict:
    p = jobs.progress(job_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Проверка не найдена")
    return p


def _index(request: Request, error: str | None = None):
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "has_key": bool(os.getenv("ZZAP_API_KEY")),
            "jobs": jobs.list_jobs(),
            "states": jobs.STATES,
            "error": error,
        },
    )


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return _index(request)


@app.post("/jobs")
async def create(request: Request, file: UploadFile = File(...), max_days: str = Form("")):
    filename = (file.filename or "").strip()
    if not filename.lower().endswith((".xlsx", ".csv")):
        return _index(request, "Нужен файл .xlsx или .csv")

    content = await file.read()
    try:
        state = jobs.create_job(filename, content, int(max_days) if max_days else None)
    except Exception as e:
        return _index(request, f"Не удалось прочитать прайс: {e}")

    job_id = state["id"]
    jobs.start(job_id, _require_client())
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str):
    return templates.TemplateResponse(request, "job.html", {"p": _job_or_404(job_id)})


@app.get("/jobs/{job_id}/progress", response_class=HTMLResponse)
def job_progress(request: Request, job_id: str):
    p = _job_or_404(job_id)
    running = jobs.is_running(job_id)
    rows = sorted(jobs.report_rows(job_id), key=lambda r: r["Потери"], reverse=True)

    resp = templates.TemplateResponse(
        request,
        "_progress.html",
        {
            "p": p,
            "running": running,
            "states": jobs.STATES,
            "rows": [r for r in rows if r["Потери"] > 0][:20],
        },
    )

    if not running:
        resp.status_code = 286  # HTMX: прекратить опрос
    return resp


@app.post("/jobs/{job_id}/start")
async def job_start(job_id: str):
    _job_or_404(job_id)
    jobs.start(job_id, _require_client())
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/stop")
async def job_stop(job_id: str):
    jobs.stop(job_id)
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


@app.post("/jobs/{job_id}/retry")
async def job_retry(job_id: str):
    _job_or_404(job_id)
    jobs.retry_errors(job_id)
    jobs.start(job_id, _require_client())
    return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)


@app.get("/jobs/{job_id}/report.xlsx")
def job_report(job_id: str):
    _job_or_404(job_id)
    return Response(
        jobs.build_report(job_id),  # если нужно, можно заменить на jobs.export_xlsx(job_id)
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="report_{job_id}.xlsx"'},
    )


@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/single", response_class=HTMLResponse)
def single_form(request: Request):
    return templates.TemplateResponse(request, "zz_single_fix.html", {})


@app.post("/single", response_class=HTMLResponse)
async def single_price(request: Request, article: str = Form(...), brand: str = Form(...), max_days: str = Form("")):
    import httpx
    from app.core.config import settings
    from app.services.pricing.analysis import analyze, filter_by_days
    from app.services.zzap.parser import ZzapError
    ctx = dict(article=article.strip(), brand=brand.strip(), max_days=max_days)
    try:
        if not ctx['article'] or not ctx['brand']:
            raise ValueError('Введите артикул и бренд')
        days = int(max_days) if max_days.strip() else None
        if days is not None and days < 0:
            raise ValueError('Срок должен быть неотрицательным')
        _, offers = await _require_client().search(ctx['article'], ctx['brand'])
        ctx['stat'] = analyze(filter_by_days(offers, days), settings.excluded)
    except (ValueError, httpx.HTTPError, ZzapError) as e:
        ctx['error'] = str(e)
    return templates.TemplateResponse(request, "zz_single_fix.html", ctx)

"""REST API FinGuard Antifraud.

Встраивание в существующий контроллер (controller/MainController.py):
    from antifraud.api import router as antifraud_router
    app.include_router(antifraud_router)
Интерфейс встроен в главную страницу (вкладка «Комплексная проверка» в блоке «Анализ»),
адрес /antifraud перенаправляет туда. Swagger — в общем /docs.

Отдельный запуск:
    uvicorn antifraud.api:app --port 8002
"""
from __future__ import annotations

from pathlib import Path

from typing import List, Optional

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from .engine import analyze
from .express import final_decision, run_express_many
from .intake import intake
from .loader import InputError, load_workbook

HERE = Path(__file__).resolve().parent
DEMO_DIR = HERE / "demo"
MAX_MB = 20
DEMO_TITLES = {"1": "Честная компания", "2": "Запрос выше ПОС", "3": "Завышенная выручка",
               "4": "Скрытый займ", "5": "Займ МФО как выручка", "6": "Нарисованная отчётность"}

router = APIRouter(prefix="/antifraud", tags=["FinGuard Antifraud"])


def _demo_files():
    return sorted(DEMO_DIR.glob("FinGuard_demo_*.xlsx"))


@router.get("", include_in_schema=False)
def page():
    """На основном сайте комплексная проверка встроена в главную страницу (блок «Анализ»)."""
    return RedirectResponse("/#analysis")


def standalone_page():
    """Отдельная страница модуля — для запуска без основного сайта (uvicorn antifraud.api:app)."""
    return HTMLResponse((HERE / "static" / "index.html").read_text(encoding="utf-8"))


@router.post("/api/analyze", summary="Проверить заявку (Excel по шаблону FinGuard)")
async def analyze_upload(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(400, "Ожидается Excel-файл .xlsx по шаблону FinGuard.")
    data = await file.read()
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(400, f"Файл больше {MAX_MB} МБ.")
    try:
        result = analyze(load_workbook(data))
    except InputError as exc:
        raise HTTPException(400, str(exc)) from exc
    result["source_file"] = file.filename
    return result


INPUT_NAMES = {"template": "Полный пакет документов (шаблон FinGuard)", "excel": "Excel с основными показателями",
               "table": "Таблица по компаниям", "pdf": "PDF-отчётность"}


async def _complex(items, input_type: str, source: str, requested_tenge: Optional[float] = None):
    """Единый процесс по каждой компании: шаг 1 — достоверность, шаг 2 — кредитный риск, итоговое решение."""
    step1 = []
    for d in items:
        a = analyze(d)
        a["source_file"] = source
        step1.append(a)
    to_score = [d for d, a in zip(items, step1) if a["verdict"] != "stop"]
    if requested_tenge is None:
        req = next((d.app.requested for d in items if d.app.requested), None)
        requested_tenge = req * 1000 if req else 60_000_000
    scored = iter(await run_express_many(to_score, requested_tenge))
    companies = []
    for d, a in zip(items, step1):
        if a["verdict"] == "stop":
            s2 = {"available": False, "skipped": True,
                  "message": "Не запускалась: отчётность не прошла проверку достоверности."}
        else:
            s2 = next(scored)
        companies.append({"step1": a, "step2": s2, "decision": final_decision(a, s2)})
    summary = {k: sum(1 for c in companies if c["decision"]["status"] == k) for k in ("proceed", "review", "stop")}
    return {"input_type": input_type, "input_name": INPUT_NAMES.get(input_type, input_type), "source": source,
            "count": len(companies), "summary": summary, "companies": companies}


@router.post("/api/complex", summary="Единый процесс: проверка достоверности + оценка кредитного риска")
async def complex_upload(files: List[UploadFile] = File(...), requested_limit: Optional[float] = Form(None),
                         purpose: str = Form("")):
    """Принимает полный шаблон FinGuard, простой Excel, CSV/Excel по нескольким компаниям или PDF (один или несколько)."""
    payload = []
    for f in files:
        data = await f.read()
        if len(data) > MAX_MB * 1024 * 1024:
            raise HTTPException(400, f"Файл {f.filename} больше {MAX_MB} МБ.")
        payload.append((f.filename or "file", data))
    requested_k = requested_limit / 1000 if requested_limit else None
    try:
        # распознавание PDF может идти минуты — выполняем в отдельном потоке, чтобы не блокировать сайт
        input_type, items = await run_in_threadpool(intake, payload, purpose, requested_k)
    except InputError as exc:
        raise HTTPException(400, str(exc)) from exc
    names = ", ".join(n for n, _ in payload)
    req_tenge = requested_limit if (requested_limit and input_type != "template") else None
    return await _complex(items, input_type, names, req_tenge)


@router.get("/api/demo/{case_id}/complex", summary="Единый процесс для демонстрационной заявки")
async def demo_complex(case_id: int):
    p = _demo_path(case_id)
    d = load_workbook(p.read_bytes())
    d.extra = {"ebitda": {}, "source": "template"}
    return await _complex([d], "template", p.name)


@router.get("/api/demo", summary="Список демонстрационных заявок")
def demo_list():
    return [{"id": i + 1, "file": p.name, "title": DEMO_TITLES.get(p.stem.split("_")[2], p.stem)}
            for i, p in enumerate(_demo_files())]


def _demo_path(case_id: int) -> Path:
    files = _demo_files()
    if not 1 <= case_id <= len(files):
        raise HTTPException(404, "Нет такой демонстрационной заявки.")
    return files[case_id - 1]


@router.get("/api/demo/{case_id}", summary="Проверить демонстрационную заявку")
def demo_case(case_id: int):
    p = _demo_path(case_id)
    result = analyze(load_workbook(p.read_bytes()))
    result["source_file"] = p.name
    return result


@router.get("/api/demo/{case_id}/file", summary="Скачать Excel демонстрационной заявки")
def demo_file(case_id: int):
    p = _demo_path(case_id)
    return FileResponse(p, filename=p.name)


@router.get("/api/template", summary="Скачать пустой шаблон заявки")
def template():
    p = DEMO_DIR / "FinGuard_template.xlsx"
    return FileResponse(p, filename=p.name)


app = FastAPI(title="FinGuard Antifraud",
              description="Проверка отчётности заёмщика МСБ на признаки фальсификации: 27 проверок, расчёт ПОС, "
                          "риск 0–100 и вердикт. Все демо-данные обезличены.",
              version="1.0")
app.include_router(router)


@app.get("/", include_in_schema=False)
def root():
    return standalone_page()

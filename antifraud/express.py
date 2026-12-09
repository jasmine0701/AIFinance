"""Шаг 2 единого процесса: оценка кредитного риска существующей ML-моделью FinGuard.

Модуль ничего не меняет в текущем анализе: он собирает из загруженной отчётности
Excel в том формате, который уже принимает ExcelService (колонки «Год, Выручка, …»),
и передаёт его в тот же ExcelService.process_upload, что и форма на главной странице.
Если сервис или ML-сервер недоступны, шаг 2 возвращает понятное сообщение, а шаг 1
(проверка достоверности) и расчёт ПОС продолжают работать.
"""
from __future__ import annotations

import io
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional

from openpyxl import Workbook

from .loader import AnalysisInput

EXPRESS_COLUMNS = ["Год", "Выручка", "EBITDA / операционная прибыль", "Чистая прибыль", "Долг", "Деньги",
                   "Краткосрочные активы", "Краткосрочные обязательства", "Дебиторская задолженность",
                   "Кредиторская задолженность", "Капитал", "Активы всего"]


def _z(v: Optional[float]) -> float:
    return 0.0 if v is None else float(v)


def express_rows(d: AnalysisInput):
    rows = []
    given = (getattr(d, "extra", None) or {}).get("ebitda", {})
    for y in d.years:
        v = lambda c: d.v(y, c)
        ebitda = given.get(y)
        if ebitda is None:
            ebitda = _z(v("net_profit")) + _z(v("income_tax")) + _z(v("finance_exp")) + _z(v("depreciation"))
        debt = _z(v("bank_loans_st")) + _z(v("other_fin_liab_st")) + _z(v("long_term_debt"))
        rows.append([y, v("revenue"), ebitda, v("net_profit"), debt, v("cash"), v("current_assets"),
                     v("current_liabilities"), v("receivables"), v("payables"), v("equity"), v("total_assets")])
    return rows


def build_express_workbook(d, *more: AnalysisInput) -> bytes:
    """Excel в формате текущего анализа FinGuard: лист на компанию, суммы в тыс. тенге."""
    wb = Workbook()
    wb.remove(wb.active)
    for i, item in enumerate((d,) + more, start=1):
        ws = wb.create_sheet(f"Компания {i}")
        name = (item.app.company or f"Компания {i}").replace("—", "-")
        ws.append([f"{name} — финансовая отчётность (тыс. тенге)"])
        ws.append(EXPRESS_COLUMNS)
        for row in express_rows(item):
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def run_express_many(items, requested_tenge: float):
    """Шаг 2 для одной или нескольких компаний.

    Используются те же функции существующего ExcelService (разбор листа process_sheet, адрес ML-сервера,
    формат запроса), но временный файл создаёт и удаляет сам модуль. Так шаг 2 работает и на Windows,
    где ExcelService.process_upload не может удалить ещё открытый файл (WinError 32).
    """
    if not items:
        return []
    try:
        import httpx
        from service.ExcelService import ML_SERVER_URL, ExcelService  # существующий сервис FinGuard, без изменений
    except Exception as exc:
        msg = f"Сервис оценки кредитного риска не подключён ({exc.__class__.__name__})."
        return [{"available": False, "message": msg} for _ in items]

    tmp_dir = tempfile.mkdtemp(prefix="finguard_")
    path = Path(tmp_dir) / "FinGuard_complex.xlsx"
    try:
        path.write_bytes(build_express_workbook(*items))
        sheets = []
        for i, _ in enumerate(items, start=1):
            try:
                sheets.append(ExcelService.process_sheet(path, f"Компания {i}"))
            except Exception as exc:  # noqa: BLE001
                sheets.append({"error": f"Не удалось подготовить данные для модели: {exc}"})
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    out = []
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            for sheet in sheets:
                if "error" in sheet:
                    out.append({"available": False, "message": sheet["error"]})
                    continue
                records = sorted(sheet["records"], key=lambda r: r["year"])
                try:
                    resp = await client.post(ML_SERVER_URL, json={
                        "filename": "FinGuard_complex.xlsx", "records_count": len(records),
                        "data": records, "requested_limit": requested_tenge})
                except httpx.RequestError as exc:
                    out.append({"available": False,
                                "message": f"Оценка кредитного риска сейчас недоступна: ML-сервер не отвечает ({exc.__class__.__name__})."})
                    continue
                if resp.status_code != 200:
                    out.append({"available": False,
                                "message": f"Оценка кредитного риска сейчас недоступна: ML-сервер ответил {resp.status_code}."})
                    continue
                ml = resp.json()
                if isinstance(ml, dict) and "error" in ml:
                    out.append({"available": False, "message": f"Модель не смогла оценить компанию: {ml['error']}"})
                else:
                    out.append({"available": True, "result": ml})
    except Exception as exc:  # noqa: BLE001
        out += [{"available": False, "message": f"Оценка кредитного риска сейчас недоступна: {exc}"}
                for _ in range(len(sheets) - len(out))]
    return out


async def run_express(d: AnalysisInput, requested_tenge: float) -> Dict[str, Any]:
    try:
        from fastapi import HTTPException
        from starlette.datastructures import UploadFile
        from service.ExcelService import ExcelService  # существующий сервис FinGuard, без изменений
    except Exception as exc:  # модуль запущен отдельно от основного сайта
        return {"available": False, "message": f"Сервис оценки кредитного риска не подключён ({exc.__class__.__name__})."}
    upload = UploadFile(file=io.BytesIO(build_express_workbook(d)), filename="FinGuard_complex.xlsx")
    try:
        resp = await ExcelService.process_upload(upload, requested_tenge)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else (exc.detail or {}).get("message", str(exc.detail))
        return {"available": False, "message": f"Оценка кредитного риска сейчас недоступна: {detail}"}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "message": f"Оценка кредитного риска сейчас недоступна: {exc}"}
    ml = resp.get("ml_result", resp)
    if isinstance(ml, dict) and isinstance(ml.get("result"), dict):
        ml = ml["result"]
    return {"available": True, "result": ml}


def final_decision(af: Dict[str, Any], step2: Dict[str, Any]) -> Dict[str, Any]:
    """Итог: лимит выдаётся только по отчётности, прошедшей проверку достоверности."""
    verdict = af["verdict"]
    own_limit_tenge = (af["limit"]["value"] or 0) * 1000  # тыс. тенге -> тенге
    ml = step2.get("result") if step2.get("available") else None
    ml_limit = ml.get("recommended_credit_limit") if isinstance(ml, dict) else None

    if verdict == "stop":
        return {"status": "stop", "title": "Отказать до проверки документов", "limit_tenge": 0,
                "basis": "Отчётность не прошла проверку достоверности, поэтому оценка кредитного риска "
                         "и лимит не рассчитываются: модель посчитала бы риск по недостоверным цифрам."}
    limits = [own_limit_tenge]
    own_basis = af["limit"]["basis"].split(" Предварительно")[0]
    parts = [f"по расчёту FinGuard — {own_limit_tenge:,.0f} ₸ ({own_basis.rstrip('.')})".replace(",", " ")]
    if isinstance(ml_limit, (int, float)):
        limits.append(float(ml_limit))
        parts.append(f"по модели кредитного риска — {float(ml_limit):,.0f} ₸".replace(",", " "))
    limit = min(limits)
    basis = "Лимит — меньшее из: " + "; ".join(parts) + "."
    if not step2.get("available"):
        basis += " Оценка кредитного риска недоступна, лимит рассчитан только по ПОС."
    if verdict == "review":
        title = ("Нужны документы для полной проверки" if af.get("missing_documents") and af["risk_score"] < 25
                 else "Предварительное одобрение после получения документов")
        if limit <= 0:
            basis += " Новый лимит не рекомендован без дополнительного обеспечения."
        return {"status": "review", "title": title, "limit_tenge": round(limit), "basis": basis}
    ml_high = isinstance(ml, dict) and str(ml.get("risk_level", "")).upper() == "HIGH"
    if ml_high:
        return {"status": "review", "title": "Отчётность достоверна, но кредитный риск высокий",
                "limit_tenge": round(limit), "basis": basis + " Рекомендуется решение кредитного комитета."}
    return {"status": "proceed", "title": "Можно рассматривать на кредитном комитете",
            "limit_tenge": round(limit), "basis": basis}

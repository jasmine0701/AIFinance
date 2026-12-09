"""Приём документов для комплексной проверки: всё, что принимал экспресс-анализ, и полный шаблон.

Поддерживаемые входы (тип определяется автоматически):
  • полный шаблон FinGuard (.xlsx с листом «Отчётность»)          -> все 27 проверок;
  • простой Excel экспресс-анализа (листы с колонками «Год, Выручка…») -> по каждой компании-листу;
  • таблица по компаниям: CSV или Excel (company_id, period, revenue … либо 11 базовых колонок),
    квартальные периоды сводятся в годы: остатки — на конец года, обороты — сумма за год;
  • один или несколько PDF с отчётностью — через существующий IntelligentFinancialParser FinGuard.
Каждая компания превращается в AnalysisInput; проверки, которым не хватает данных, получают SKIP,
а недостающие документы перечисляются в результате.
"""
from __future__ import annotations

import io
import os
import re
import tempfile
from collections import OrderedDict
from datetime import date
from typing import Dict, List, Optional, Tuple

import pandas as pd

from .loader import AnalysisInput, Application, InputError, load_workbook

# Колонки экспресс-анализа (рус.) -> коды модуля
SIMPLE_RU = {
    "Выручка": "revenue", "Чистая прибыль": "net_profit", "Долг": "bank_loans_st", "Деньги": "cash",
    "Краткосрочные активы": "current_assets", "Краткосрочные обязательства": "current_liabilities",
    "Дебиторская задолженность": "receivables", "Кредиторская задолженность": "payables",
    "Капитал": "equity", "Активы всего": "total_assets",
}
# Колонки таблиц ML (англ.) -> коды модуля
TABLE_EN = {
    "revenue": "revenue", "cogs": "cogs", "net_profit": "net_profit", "cash": "cash",
    "receivables": "receivables", "inventory": "inventory", "current_assets": "current_assets",
    "assets": "total_assets", "payables": "payables", "short_term_debt": "bank_loans_st",
    "debt": "bank_loans_st", "long_term_debt": "long_term_debt", "current_liabilities": "current_liabilities",
    "total_liabilities": "total_liabilities", "equity": "equity", "retained_earnings": "retained_earnings",
    "cash_from_customers": "cf_customers", "payments_to_suppliers": "cf_suppliers",
    "operating_cash_flow": "cf_operating", "investing_cash_flow": "cf_investing",
    "financing_cash_flow": "cf_financing", "dividends": "cf_dividends", "new_borrowings": "cf_borrowings",
    "debt_repayments": "cf_repayments",
}
BALANCE_CODES = {"cash", "receivables", "inventory", "current_assets", "total_assets", "payables",
                 "bank_loans_st", "long_term_debt", "current_liabilities", "total_liabilities", "equity",
                 "retained_earnings"}


def _num(x) -> Optional[float]:
    try:
        f = float(str(x).replace(" ", "").replace(" ", "").replace(",", ".")) if isinstance(x, str) else float(x)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _make(company: str, per_year: "OrderedDict[int, Dict[str, Optional[float]]]", ebitda: Dict[int, float],
          purpose: str, requested_k: Optional[float], source: str) -> AnalysisInput:
    years = sorted(per_year)
    st = {y: {k: v for k, v in per_year[y].items() if v is not None} for y in years}
    # денежные средства на начало = остаток прошлого года (для сверки «ДС на начало + потоки = ДС на конец»)
    for i, y in enumerate(years):
        if "cf_operating" in st[y] and "cash" in st[y]:
            st[y]["cash_end"] = st[y]["cash"]
            if i > 0 and "cash" in st[years[i - 1]]:
                st[y]["cash_begin"] = st[years[i - 1]]["cash"] + st[y].pop("_fx", 0.0)
        st[y].pop("_fx", None)
    app = Application(company=company, purpose=purpose, requested=requested_k)
    d = AnalysisInput(app=app, years=years, st=st)
    d.extra = {"ebitda": ebitda, "source": source}
    return d


# ------------------------------------------------------------------ простой Excel
def _simple_sheets(book: Dict[str, pd.DataFrame]) -> List[Tuple[str, pd.DataFrame, str]]:
    out = []
    for name, raw in book.items():
        for i in range(min(10, len(raw))):
            if "Год" in [str(v).strip() for v in raw.iloc[i].tolist()]:
                title = str(raw.iat[0, 0]).strip() if i > 0 and not pd.isna(raw.iat[0, 0]) else ""
                df = raw.iloc[i + 1:].copy()
                df.columns = [str(c).strip() for c in raw.iloc[i]]
                out.append((name, df.dropna(how="all"), title))
                break
    return out


def _company_from_sheet(sheet: str, title: str) -> str:
    m = re.match(r"(.+?)\s+20\d{2}-20\d{2}", sheet.strip())
    if m:
        return m.group(1).strip()
    if title:
        return title.split("—")[0].split("(")[0].strip() or sheet
    return sheet


def from_simple(book, purpose, requested_k, source) -> List[AnalysisInput]:
    res = []
    for sheet, df, title in _simple_sheets(book):
        per_year, ebitda = OrderedDict(), {}
        for _, row in df.iterrows():
            y = _num(row.get("Год"))
            if not y:
                continue
            y = int(y)
            per_year[y] = {code: _num(row.get(col)) for col, code in SIMPLE_RU.items() if col in df.columns}
            e = _num(row.get("EBITDA / операционная прибыль"))
            if e is not None:
                ebitda[y] = e
        if per_year:
            res.append(_make(_company_from_sheet(sheet, title), per_year, ebitda, purpose, requested_k, source))
    return res


# ------------------------------------------------------------------ таблица по компаниям (CSV / DATA)
def from_table(df: pd.DataFrame, purpose, requested_k, source) -> List[AnalysisInput]:
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    if "revenue" not in df.columns:
        raise InputError("В таблице нет колонки revenue. Ожидаются колонки как в шаблоне FinGuard "
                         "(company_id, period, revenue, net_profit, cash, …).")
    if "company_id" not in df.columns:
        df["company_id"] = "Компания"
    if "period" in df.columns:
        df["_date"] = pd.to_datetime(df["period"], errors="coerce")
    else:
        df["_date"] = pd.NaT
    res = []
    for cid, grp in df.groupby("company_id", sort=False):
        grp = grp.copy()
        if grp["_date"].notna().all():
            grp = grp.sort_values("_date")
            grp["_year"] = grp["_date"].dt.year
        else:  # без периодов: последние строки — последние годы
            grp["_year"] = [date.today().year - (len(grp) - 1 - i) for i in range(len(grp))]
        counts = grp.groupby("_year").size()
        full = counts.max()
        per_year, ebitda = OrderedDict(), {}
        for y, part in grp.groupby("_year", sort=True):
            if full > 1 and len(part) < full:   # неполный год (например, только 1-й квартал) не сравниваем
                continue
            vals = {}
            for col, code in TABLE_EN.items():
                if col not in part.columns:
                    continue
                series = pd.to_numeric(part[col], errors="coerce")
                if series.isna().all():
                    continue
                vals[code] = float(series.iloc[-1] if code in BALANCE_CODES else series.sum())
            if "fx_effect" in part.columns:
                vals["_fx"] = float(pd.to_numeric(part["fx_effect"], errors="coerce").fillna(0).sum())
            if "ebitda" in part.columns:
                e = pd.to_numeric(part["ebitda"], errors="coerce")
                if not e.isna().all():
                    ebitda[int(y)] = float(e.sum())
            per_year[int(y)] = vals
        if per_year:
            res.append(_make(str(cid), per_year, ebitda, purpose, requested_k, source))
    if not res:
        raise InputError("В таблице не найдено данных по компаниям.")
    return res


# ------------------------------------------------------------------ PDF
def from_pdfs(pdfs: List[Tuple[str, bytes]], purpose, requested_k) -> List[AnalysisInput]:
    try:
        import pymupdf as fitz
        from service.pdf_parser.financial_parser import IntelligentFinancialParser  # парсер FinGuard
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"Распознавание PDF недоступно на этом сервере ({exc.__class__.__name__}).") from exc
    merged = fitz.Document()
    for name, data in pdfs:
        doc = fitz.Document(stream=data, filetype="pdf")
        merged.insert_pdf(doc)
        doc.close()
    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    try:
        merged.save(path)
        merged.close()
        result = IntelligentFinancialParser(filepath=path).parse()
    finally:
        if os.path.exists(path):
            os.remove(path)
    if not result.periods:
        raise InputError("Парсер не смог найти финансовые показатели в этих PDF.")
    per_year, ebitda = OrderedDict(), {}
    for p in sorted(result.periods, key=lambda x: x.year):
        per_year[int(p.year)] = {"revenue": p.revenue, "net_profit": p.net_profit, "bank_loans_st": p.debt,
                                 "cash": p.cash, "current_assets": p.current_assets,
                                 "current_liabilities": p.current_liabilities, "receivables": p.receivables,
                                 "payables": p.payables, "equity": p.equity, "total_assets": p.assets}
        if p.ebitda is not None:
            ebitda[int(p.year)] = p.ebitda
    name = os.path.splitext(pdfs[0][0])[0]
    return [_make(name, per_year, ebitda, purpose, requested_k, "pdf")]


# ------------------------------------------------------------------ точка входа
def intake(files: List[Tuple[str, bytes]], purpose: str = "", requested_k: Optional[float] = None
           ) -> Tuple[str, List[AnalysisInput]]:
    """Возвращает (тип входа, список заявок по компаниям)."""
    if not files:
        raise InputError("Файлы не выбраны.")
    exts = {os.path.splitext(n)[1].lower() for n, _ in files}
    if exts == {".pdf"}:
        return "pdf", from_pdfs(files, purpose, requested_k)
    if len(files) > 1:
        raise InputError("Несколько файлов можно загрузить только для PDF. Для Excel и CSV — один файл.")
    name, data = files[0]
    ext = os.path.splitext(name)[1].lower()
    if ext == ".csv":
        try:
            df = pd.read_csv(io.BytesIO(data))
        except Exception as exc:  # noqa: BLE001
            raise InputError(f"Не удалось прочитать CSV: {exc}") from exc
        return "table", from_table(df, purpose, requested_k, "csv")
    if ext not in (".xlsx", ".xls"):
        raise InputError("Поддерживаются .xlsx, .xls, .csv и .pdf.")
    try:
        book = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None)
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"Не удалось прочитать Excel-файл: {exc}") from exc
    if any(k.strip().lower() == "отчётность" for k in book):
        d = load_workbook(data)
        if d.app.requested is None and requested_k is not None:
            d.app.requested = requested_k
        if not d.app.purpose and purpose:
            d.app.purpose = purpose
        d.extra = {"ebitda": {}, "source": "template"}
        return "template", [d]
    simple = from_simple(book, purpose, requested_k, "excel")
    if simple:
        return "excel", simple
    for _, raw in book.items():   # лист вида DATA: заголовки в первой строке
        hdr = [str(v).strip() for v in raw.iloc[0].tolist()] if len(raw) else []
        if "revenue" in hdr:
            df = raw.iloc[1:].copy()
            df.columns = hdr
            return "table", from_table(df.dropna(how="all"), purpose, requested_k, "excel")
    raise InputError("Не удалось распознать файл. Используйте шаблон FinGuard, Excel с колонками «Год, Выручка…», "
                     "CSV по компаниям или PDF с отчётностью.")

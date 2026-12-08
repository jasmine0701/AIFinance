"""Чтение заявки из Excel-шаблона FinGuard Antifraud.

Листы шаблона:
  «Заявка»      — параметры кредита и выручка по декларации КПН;
  «Отчётность»  — Баланс, ОПиУ, ОДДС по годам (тыс. тенге), строки по кодам;
  «Выписка»     — банковская выписка за последний год (тенге);
  «ОСВ»         — оборотно-сальдовая ведомость за последний год (тенге);
  «Расшифровки» — ОСВ по контрагентам / номенклатуре (1210, 3310, 1330...);
  «Карточки счетов» — проводки по счетам (1030, 6010 и др.) из 1С (тенге);
  «Реестр контрактов» — договоры клиента: выполнено и оплачено по годам (тенге).
Обязательны только «Заявка» и «Отчётность», остальные листы можно не заполнять:
проверки, которым не хватает данных, получают статус SKIP.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import pandas as pd

from .schema import APPLICATION_FIELDS, STATEMENT_ITEMS


class InputError(ValueError):
    """Ошибка структуры файла — показывается пользователю как есть."""


@dataclass
class Application:
    company: str = "Компания"
    purpose: str = ""
    requested: Optional[float] = None
    term_months: Optional[float] = None
    decl_revenue: Optional[float] = None

    @property
    def is_working_capital(self) -> bool:
        p = (self.purpose or "").lower()
        return "пос" in p or "оборот" in p


@dataclass
class AnalysisInput:
    app: Application
    years: List[int]
    st: Dict[int, Dict[str, Optional[float]]]
    bank: Optional[pd.DataFrame] = None
    osv: Optional[pd.DataFrame] = None
    breakdown: Optional[pd.DataFrame] = None
    cards: Optional[pd.DataFrame] = None
    contracts: Optional[pd.DataFrame] = None
    extra: Dict[str, Any] = field(default_factory=dict)   # ebitda из источника, тип входа
    warnings: List[str] = field(default_factory=list)

    def v(self, year: int, code: str) -> Optional[float]:
        return self.st.get(year, {}).get(code)

    @property
    def last(self) -> int:
        return self.years[-1]

    @property
    def prev(self) -> Optional[int]:
        return self.years[-2] if len(self.years) > 1 else None


def _num(x: Any) -> Optional[float]:
    if x is None:
        return None
    if isinstance(x, str):
        s = x.replace(" ", "").replace(" ", "").replace(",", ".").strip()
        if s in ("", "-", "—"):
            return None
        try:
            return float(s)
        except ValueError:
            return None
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def _find_header(raw: pd.DataFrame, first_cell: str) -> int:
    for i in range(min(15, len(raw))):
        if str(raw.iat[i, 0]).strip().lower() == first_cell.lower():
            return i
    raise InputError(f"Не найдена строка заголовков с колонкой «{first_cell}».")


def _sheet(book: Dict[str, pd.DataFrame], name: str) -> Optional[pd.DataFrame]:
    for k, df in book.items():
        if k.strip().lower() == name.lower():
            return df
    return None


def _read_application(raw: Optional[pd.DataFrame]) -> Application:
    app = Application()
    if raw is None:
        return app
    labels = {v.lower(): k for k, v in APPLICATION_FIELDS.items()}
    for _, row in raw.iterrows():
        key = str(row.iloc[0]).strip().lower()
        if key not in labels:
            continue
        attr, val = labels[key], row.iloc[1] if len(row) > 1 else None
        if attr in ("company", "purpose"):
            if val is not None and not (isinstance(val, float) and math.isnan(val)):
                setattr(app, attr, str(val).strip())
        else:
            setattr(app, attr, _num(val))
    return app


def _read_statements(raw: pd.DataFrame):
    h = _find_header(raw, "Код")
    header = list(raw.iloc[h])
    year_cols = {}
    for j, cell in enumerate(header[2:], start=2):
        y = _num(cell)
        if y and 1990 < y < 2100:
            year_cols[int(y)] = j
    if not year_cols:
        raise InputError("На листе «Отчётность» не найдены колонки с годами (например 2023, 2024).")
    st = {y: {} for y in year_cols}
    for i in range(h + 1, len(raw)):
        code = str(raw.iat[i, 0]).strip()
        if code not in STATEMENT_ITEMS:
            continue
        for y, j in year_cols.items():
            st[y][code] = _num(raw.iat[i, j])
    years = sorted(y for y in st if any(v is not None for v in st[y].values()))
    if not years:
        raise InputError("Лист «Отчётность» пустой: заполните хотя бы один год.")
    return years, {y: st[y] for y in years}


def _table(raw: Optional[pd.DataFrame], first: str, names: List[str]) -> Optional[pd.DataFrame]:
    if raw is None or raw.dropna(how="all").empty:
        return None
    h = _find_header(raw, first)
    df = raw.iloc[h + 1:].copy()
    df.columns = [str(c).strip() for c in raw.iloc[h]]
    df = df.dropna(how="all")
    missing = [c for c in names if c not in df.columns]
    if missing:
        raise InputError(f"На листе не хватает колонок: {', '.join(missing)}.")
    return df[names].reset_index(drop=True) if not df.empty else None


def load_workbook(data: bytes) -> AnalysisInput:
    try:
        book = pd.read_excel(io.BytesIO(data), sheet_name=None, header=None)
    except Exception as exc:  # noqa: BLE001
        raise InputError(f"Не удалось прочитать Excel-файл: {exc}") from exc

    rep = _sheet(book, "Отчётность")
    if rep is None:
        raise InputError("В файле нет листа «Отчётность». Скачайте шаблон FinGuard и заполните его.")
    years, st = _read_statements(rep)
    app = _read_application(_sheet(book, "Заявка"))

    bank = _table(_sheet(book, "Выписка"), "Дата",
                  ["Дата", "Приход", "Расход", "Контрагент", "Назначение платежа"])
    if bank is not None:
        bank = bank.rename(columns={"Дата": "date", "Приход": "inflow", "Расход": "outflow",
                                    "Контрагент": "counterparty", "Назначение платежа": "purpose"})
        bank["inflow"] = bank["inflow"].map(_num).fillna(0.0)
        bank["outflow"] = bank["outflow"].map(_num).fillna(0.0)
        bank["counterparty"] = bank["counterparty"].fillna("").astype(str)
        bank["purpose"] = bank["purpose"].fillna("").astype(str)

    osv = _table(_sheet(book, "ОСВ"), "Счёт",
                 ["Счёт", "Наименование", "Сальдо нач. Дт", "Сальдо нач. Кт",
                  "Оборот Дт", "Оборот Кт", "Сальдо кон. Дт", "Сальдо кон. Кт"])
    if osv is not None:
        osv.columns = ["account", "name", "sd_b", "sk_b", "td", "tk", "sd_e", "sk_e"]
        osv["account"] = osv["account"].map(lambda a: str(int(a)) if _num(a) is not None else str(a).strip())
        for c in ["sd_b", "sk_b", "td", "tk", "sd_e", "sk_e"]:
            osv[c] = osv[c].map(_num).fillna(0.0)

    br = _table(_sheet(book, "Расшифровки"), "Счёт",
                ["Счёт", "Контрагент / позиция", "Сальдо нач.", "Оборот Дт", "Оборот Кт", "Сальдо кон."])
    if br is not None:
        br.columns = ["account", "item", "s_b", "td", "tk", "s_e"]
        br["account"] = br["account"].map(lambda a: str(int(a)) if _num(a) is not None else str(a).strip())
        for c in ["s_b", "td", "tk", "s_e"]:
            br[c] = br[c].map(_num).fillna(0.0)

    cards = _table(_sheet(book, "Карточки счетов"), "Счёт",
                   ["Счёт", "Дата", "Документ", "Аналитика Дт", "Аналитика Кт", "Дебет", "Кредит"])
    if cards is not None:
        cards.columns = ["account", "date", "doc", "an_d", "an_k", "debit", "credit"]
        cards["account"] = cards["account"].map(lambda a: str(int(a)) if _num(a) is not None else str(a).strip())
        cards["an_d"] = cards["an_d"].fillna("").astype(str)
        cards["an_k"] = cards["an_k"].fillna("").astype(str)
        cards["debit"] = cards["debit"].map(_num).fillna(0.0)
        cards["credit"] = cards["credit"].map(_num).fillna(0.0)

    contracts = _table(_sheet(book, "Реестр контрактов"), "Контрагент",
                       ["Контрагент", "Договор", "Год", "Выполнено (без НДС)", "Оплачено (с НДС)"])
    if contracts is not None:
        contracts.columns = ["counterparty", "contract", "year", "done", "paid"]
        contracts["counterparty"] = contracts["counterparty"].fillna("").astype(str).str.strip()
        contracts["contract"] = contracts["contract"].fillna("").astype(str).str.strip()
        contracts["year"] = contracts["year"].map(_num)
        contracts["done"] = contracts["done"].map(_num).fillna(0.0)
        contracts["paid"] = contracts["paid"].map(_num).fillna(0.0)

    return AnalysisInput(app=app, years=years, st=st, bank=bank, osv=osv, breakdown=br,
                         cards=cards, contracts=contracts)

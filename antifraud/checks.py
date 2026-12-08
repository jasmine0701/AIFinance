"""27 объяснимых проверок отчётности заёмщика на признаки фальсификации.

Группы (по методике кросс-чекинга кредитного анализа):
  A. Связь трёх форм: Баланс ↔ ОПиУ ↔ ОДДС (8 проверок)
  B. Сверка с данными учёта: ОСВ, субсчета, расшифровки, карточки, реестр контрактов (9 проверок)
  C. Внешние источники: банковская выписка и декларация КПН (4 проверки)
  D. Признаки манипуляции прибылью (4 проверки)
  E. Признаки «нарисованных» цифр (2 проверки)

Каждая проверка возвращает статус PASS / WARN / FAIL / SKIP, объяснение с цифрами
и действие для кредитного специалиста (какой документ запросить).
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from .loader import AnalysisInput
from .schema import VAT

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"

GROUPS = {
    "A": "Связь трёх форм отчётности",
    "B": "Сверка с данными учёта: ОСВ, карточки счетов, реестр контрактов",
    "C": "Выписка банка и декларация КПН",
    "D": "Признаки манипуляции прибылью",
    "E": "Признаки «нарисованных» цифр",
    "F": "Расчёт потребности в оборотных средствах",
}


@dataclass
class CheckResult:
    id: str
    group: str
    title: str
    weight: float           # баллы риска при FAIL (при WARN — половина)
    critical: bool          # FAIL критичной проверки сразу поднимает риск до «остановить»
    status: str = SKIP
    message: str = ""
    details: List[str] = field(default_factory=list)
    action: str = ""

    @property
    def points(self) -> float:
        return {FAIL: self.weight, WARN: self.weight / 2}.get(self.status, 0.0)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["points"] = round(self.points, 1)
        d["group_name"] = GROUPS[self.group]
        return d


# ----------------------------------------------------------------- helpers
def fmt(x: Optional[float], digits: int = 0) -> str:
    if x is None:
        return "—"
    s = f"{x:,.{digits}f}".replace(",", " ")
    return s.replace(".", ",")


def pct(x: Optional[float], digits: int = 1) -> str:
    return "—" if x is None else f"{x * 100:.{digits}f}%".replace(".", ",")


def rel_gap(actual: float, expected: float) -> float:
    base = max(abs(expected), abs(actual), 1.0)
    return abs(actual - expected) / base


def grade(gap: float, warn: float, fail: float) -> str:
    return FAIL if gap > fail else WARN if gap > warn else PASS


def need(*vals) -> bool:
    return all(v is not None for v in vals)


def z(v: Optional[float]) -> float:
    return 0.0 if v is None else v


def tolerance_ok(actual: float, expected: float, abs_tol: float = 2.0) -> bool:
    """Расхождение в пределах округления (тыс. тенге)."""
    return abs(actual - expected) <= abs_tol


# --------------------------------------------------- классификация выписки
LOAN_IN = re.compile(r"займ|заем|заём|кредит|транш|микрокредит|финансовая помощь", re.I)
REPAY = re.compile(r"погашени", re.I)
INTEREST = re.compile(r"вознагражд|процент", re.I)
SALARY = re.compile(r"заработн|зарплат", re.I)
TAX = re.compile(r"налог|кпн|ндс|опв|осмс|бюджет|социальн", re.I)
RETURN = re.compile(r"возврат", re.I)


def classify_bank(bank: pd.DataFrame) -> pd.DataFrame:
    def cat(row) -> str:
        p = f"{row['purpose']} {row['counterparty']}"
        if row["inflow"] > 0:
            if LOAN_IN.search(p) and not REPAY.search(p):
                return "loan_in"
            if RETURN.search(p):
                return "other_in"
            return "revenue_in"
        if REPAY.search(p) and LOAN_IN.search(p):
            return "loan_repay"
        if INTEREST.search(p):
            return "interest"
        if SALARY.search(p):
            return "salary"
        if TAX.search(p):
            return "tax"
        return "supplier_or_other"

    b = bank.copy()
    b["category"] = b.apply(cat, axis=1)
    b["amount"] = b["inflow"] + b["outflow"]
    return b


def bank_sum(b: pd.DataFrame, category: str, col: str) -> float:
    return float(b.loc[b["category"] == category, col].sum()) / 1000.0  # -> тыс. тенге


# =========================================================== A. Три формы
def a1_balance_equation(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A1", "A", "Равенство баланса: Активы = Обязательства + Капитал", 25, True)
    rows, worst = [], 0.0
    for y in d.years:
        ta, tl, eq = d.v(y, "total_assets"), d.v(y, "total_liabilities"), d.v(y, "equity")
        if not need(ta, tl, eq):
            continue
        diff = ta - (tl + eq)
        worst = max(worst, 0 if tolerance_ok(ta, tl + eq) else rel_gap(ta, tl + eq))
        rows.append(f"{y}: активы {fmt(ta)} − (обязательства {fmt(tl)} + капитал {fmt(eq)}) = {fmt(diff)}")
    if not rows:
        r.message = "Нет итогов баланса."
        return r
    r.details = rows
    r.status = grade(worst, 0.0, 0.002)
    r.message = ("Баланс сходится во всех годах." if r.status == PASS
                 else "Баланс не сходится: отчётность составлена вручную или с ошибками.")
    r.action = "" if r.status == PASS else "Запросить отчётность, сданную в КГД, и ОСВ на ту же дату."
    return r


def a2_cash_link(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A2", "A", "Денежные средства: Баланс ↔ ОДДС", 25, True)
    rows, worst = [], 0.0
    for i, y in enumerate(d.years):
        cb, ce = d.v(y, "cash_begin"), d.v(y, "cash_end")
        op, inv, fin = d.v(y, "cf_operating"), d.v(y, "cf_investing"), d.v(y, "cf_financing")
        bs = d.v(y, "cash")
        if need(cb, ce, op):
            fx = z(d.v(y, "cf_fx_other"))
            calc = cb + op + z(inv) + z(fin) + fx
            g = 0 if tolerance_ok(calc, ce) else rel_gap(calc, ce)
            worst = max(worst, g)
            fx_txt = f" + курсовые и прочие {fmt(fx)}" if fx else ""
            rows.append(f"{y}: ДС на начало {fmt(cb)} + потоки {fmt(op + z(inv) + z(fin))}{fx_txt} = {fmt(calc)}; "
                        f"в ОДДС на конец {fmt(ce)}")
        if need(ce, bs):
            g = 0 if tolerance_ok(ce, bs) else rel_gap(ce, bs)
            worst = max(worst, g)
            rows.append(f"{y}: ДС на конец по ОДДС {fmt(ce)}, по балансу {fmt(bs)}")
        if i > 0 and need(cb, d.v(d.years[i - 1], "cash")):
            pb = d.v(d.years[i - 1], "cash")
            g = 0 if tolerance_ok(cb, pb) else rel_gap(cb, pb)
            worst = max(worst, g)
            rows.append(f"{y}: ДС на начало по ОДДС {fmt(cb)}, по балансу прошлого года {fmt(pb)}")
    if not rows:
        r.message = "Нет данных ОДДС о денежных средствах."
        return r
    r.details = rows
    r.status = grade(worst, 0.0, 0.01)
    r.message = ("ОДДС выводит на остаток денег в балансе." if r.status == PASS
                 else "ОДДС не выводит на остаток денег в балансе: один из отчётов подогнан.")
    r.action = "" if r.status == PASS else "Запросить выписки по всем банковским счетам и кассовую книгу на отчётные даты."
    return r


def a3_retained_earnings(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A3", "A", "Чистая прибыль ↔ нераспределённая прибыль", 15, False)
    rows, worst = [], 0.0
    for p, y in zip(d.years, d.years[1:]):
        re0, re1, np_ = d.v(p, "retained_earnings"), d.v(y, "retained_earnings"), d.v(y, "net_profit")
        if not need(re0, re1, np_):
            continue
        div = z(d.v(y, "cf_dividends"))
        exp = re0 + np_ - div
        g = 0 if tolerance_ok(re1, exp) else abs(re1 - exp) / max(abs(np_), abs(re1), 1)
        worst = max(worst, g)
        rows.append(f"{y}: НП на начало {fmt(re0)} + ЧП {fmt(np_)} − дивиденды {fmt(div)} = {fmt(exp)}; "
                    f"в балансе {fmt(re1)} (разница {fmt(re1 - exp)})")
    if not rows:
        r.message = "Нужны два баланса подряд и ОПиУ."
        return r
    r.details = rows
    r.status = grade(worst, 0.02, 0.10)
    r.message = {PASS: "Прибыль из ОПиУ полностью отражена в нераспределённой прибыли.",
                 WARN: "Небольшое расхождение прибыли и нераспределённой прибыли.",
                 FAIL: "Прибыль в ОПиУ не совпадает с приростом нераспределённой прибыли."}[r.status]
    r.action = "" if r.status == PASS else ("Запросить решение о дивидендах, пояснение по корректировкам прошлых лет "
                                            "и ОСВ по счёту 5500.")
    return r


def a4_equity_change(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A4", "A", "Изменение собственного капитала: факт ↔ ожидание", 10, False)
    rows, worst = [], 0.0
    for p, y in zip(d.years, d.years[1:]):
        e0, e1, np_ = d.v(p, "equity"), d.v(y, "equity"), d.v(y, "net_profit")
        if not need(e0, e1, np_):
            continue
        div = z(d.v(y, "cf_dividends"))
        sc0, sc1 = d.v(p, "share_capital"), d.v(y, "share_capital")
        issue = (sc1 - sc0) if need(sc0, sc1) else 0.0      # выпуск акций / взносы учредителей
        exp = e0 + np_ - div + issue
        diff = e1 - exp
        g = 0 if tolerance_ok(e1, exp) else abs(diff) / max(abs(e1), 1)
        worst = max(worst, g)
        issue_txt = f" + рост уставного капитала {fmt(issue)}" if issue else ""
        rows.append(f"{y}: СК ожидаемый {fmt(e0)} + ЧП {fmt(np_)} − дивиденды {fmt(div)}{issue_txt} = {fmt(exp)}; "
                    f"фактический {fmt(e1)}; разница {fmt(diff)}")
    if not rows:
        r.message = "Нужны два баланса подряд и ОПиУ."
        return r
    r.details = rows
    r.status = grade(worst, 0.05, 0.10)  # порог существенности 5–10 % СК
    r.message = {PASS: "Капитал вырос ровно на заработанную прибыль.",
                 WARN: "Капитал отличается от ожидаемого на 5–10 %: нужно пояснение.",
                 FAIL: "Капитал вырос не так, как позволяет прибыль: прибыль завышена, "
                       "деньги выводились или в капитал перенесены обязательства."}[r.status]
    r.action = "" if r.status == PASS else "Запросить пояснение по движению капитала, решения учредителей, ОСВ по 5000–5500."
    return r


def a5_interest(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A5", "A", "Проценты: начислено (ОПиУ) ↔ выплачено (ОДДС)", 10, False)
    rows, worst = [], 0.0
    for y in d.years:
        fe, paid = d.v(y, "finance_exp"), d.v(y, "cf_interest_paid")
        if not need(fe, paid) or (fe == 0 and paid == 0):
            continue
        g = 0 if tolerance_ok(fe, paid) else rel_gap(paid, fe)
        worst = max(worst, g)
        rows.append(f"{y}: начислено {fmt(fe)}, выплачено {fmt(paid)}")
    y = d.last
    debt_now = z(d.v(y, "bank_loans_st")) + z(d.v(y, "other_fin_liab_st")) + z(d.v(y, "long_term_debt"))
    if d.prev is not None and d.v(y, "finance_exp"):
        debt_prev = (z(d.v(d.prev, "bank_loans_st")) + z(d.v(d.prev, "other_fin_liab_st"))
                     + z(d.v(d.prev, "long_term_debt")))
        avg = (debt_now + debt_prev) / 2
        if avg > 0:
            rate = d.v(y, "finance_exp") / avg
            rows.append(f"{y}: средняя ставка {fmt(d.v(y, 'finance_exp'))} / средний долг {fmt(avg)} = {pct(rate)}")
            if rate > 0.30:
                worst = max(worst, 0.2)
                rows.append("Ставка выше 30 %: в отчётности, вероятно, показаны не все займы.")
        elif d.v(y, "finance_exp") > 0:
            worst = max(worst, 0.2)
            rows.append("Есть расходы на проценты, но займов в балансе нет — скрытые обязательства.")
    if not rows:
        r.message = "Нет процентных расходов — проверка не применима."
        return r
    r.details = rows
    r.status = grade(worst, 0.05, 0.15)
    r.message = {PASS: "Начисленные и выплаченные проценты совпадают, ставка правдоподобна.",
                 WARN: "Проценты расходятся: возможна просрочка или неполный список займов.",
                 FAIL: "Проценты не сходятся с займами: вероятны скрытые обязательства или просрочка."}[r.status]
    r.action = "" if r.status == PASS else "Запросить кредитный отчёт ПКБ, договоры займов и ОСВ по счёту 3380."
    return r


def a6_debt(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A6", "A", "Займы: Баланс ↔ ОДДС (получено и погашено)", 20, True)
    rows, worst, notes = [], 0.0, []
    for p, y in zip(d.years, d.years[1:]):
        b0 = z(d.v(p, "bank_loans_st")) + z(d.v(p, "long_term_debt"))
        b1 = z(d.v(y, "bank_loans_st")) + z(d.v(y, "long_term_debt"))
        got, rep = d.v(y, "cf_borrowings"), d.v(y, "cf_repayments")
        if not need(got, rep):
            continue
        exp = b0 + got - rep
        g = 0 if tolerance_ok(b1, exp) else abs(b1 - exp) / max(b1, exp, got, 1)
        worst = max(worst, g)
        rows.append(f"{y}: займы на начало {fmt(b0)} + получено {fmt(got)} − погашено {fmt(rep)} = {fmt(exp)}; "
                    f"в балансе {fmt(b1)}")
        o0, o1 = d.v(p, "other_fin_liab_st"), d.v(y, "other_fin_liab_st")
        if need(o0, o1) and abs(o1 - o0) > max(0.05 * max(o0, o1), 2):
            notes.append(f"{y}: прочие финансовые обязательства {fmt(o0)} → {fmt(o1)} "
                         f"({fmt(o1 - o0)}), а в ОДДС такого движения нет.")
    if not rows:
        r.message = "Нужны два баланса и потоки по займам в ОДДС."
        return r
    r.details = rows + notes
    r.status = grade(worst, 0.02, 0.05)
    if r.status == PASS and notes:
        r.status = WARN
    r.message = {PASS: "Изменение займов полностью объясняется движением денег.",
                 WARN: "Банковские займы сходятся, но прочие финансовые обязательства изменились без движения денег.",
                 FAIL: "Займы в балансе не объясняются движением денег: долг скрыт или погашен зачётом."}[r.status]
    r.action = "" if r.status == PASS else ("Запросить договоры займов, акты сверки с кредиторами и документ "
                                            "о погашении/списании обязательства.")
    return r


def a7_revenue_receipts(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A7", "A", "Выручка (ОПиУ) ↔ поступления от покупателей (ОДДС)", 15, False)
    rows, worst = [], 0.0
    for p, y in zip(d.years, d.years[1:]):
        rev, cfc = d.v(y, "revenue"), d.v(y, "cf_customers")
        ar0, ar1 = d.v(p, "receivables"), d.v(y, "receivables")
        if not need(rev, cfc, ar0, ar1):
            continue
        dadv = z(d.v(y, "advances_received")) - z(d.v(p, "advances_received"))
        exp = rev * VAT - (ar1 - ar0) + dadv
        g = rel_gap(cfc, exp)
        worst = max(worst, g)
        rows.append(f"{y}: выручка {fmt(rev)} × 1,12 = {fmt(rev * VAT)} − Δ ДЗ {fmt(ar1 - ar0)} "
                    f"+ Δ авансов полученных {fmt(dadv)} = {fmt(exp)}; в ОДДС {fmt(cfc)} "
                    f"(расхождение {pct(g)})")
    if not rows:
        r.message = "Нужны два баланса, выручка и поступления от покупателей."
        return r
    r.details = rows
    r.status = grade(worst, 0.05, 0.15)
    r.message = {PASS: "Поступления от покупателей подтверждают выручку.",
                 WARN: "Поступления расходятся с выручкой на 5–15 %.",
                 FAIL: "Поступлений заметно меньше выручки: выручка завышена или есть бартер/взаимозачёты."}[r.status]
    r.action = "" if r.status == PASS else "Запросить ОСВ по 1210 в разрезе покупателей и акты сверки с крупнейшими."
    return r


def a8_cogs_payments(d: AnalysisInput) -> CheckResult:
    r = CheckResult("A8", "A", "Себестоимость (ОПиУ) ↔ платежи поставщикам (ОДДС)", 8, False)
    rows, worst = [], 0.0
    for p, y in zip(d.years, d.years[1:]):
        cogs, paid = d.v(y, "cogs"), d.v(y, "cf_suppliers")
        if not need(cogs, paid, d.v(p, "payables"), d.v(y, "payables"), d.v(p, "inventory"), d.v(y, "inventory")):
            continue
        dap = d.v(y, "payables") - d.v(p, "payables")
        dinv = d.v(y, "inventory") - d.v(p, "inventory")
        dadv = z(d.v(y, "advances_paid")) - z(d.v(p, "advances_paid"))
        exp = cogs * VAT - dap + dinv + dadv
        g = rel_gap(paid, exp)
        rows.append(f"{y}: себестоимость {fmt(cogs)} × 1,12 = {fmt(cogs * VAT)} − Δ КЗ {fmt(dap)} + Δ ТМЗ {fmt(dinv)} "
                    f"+ Δ авансов выданных {fmt(dadv)} = {fmt(exp)}; в ОДДС {fmt(paid)} (расхождение {pct(g)})")
        sal = d.v(y, "cf_salary")
        if g > 0.05 and sal:
            # У производителя в себестоимость входит зарплата цеха: сверяем вместе с выплатами работникам
            g2 = rel_gap(paid + sal, exp)
            rows.append(f"{y}: с учётом выплат работникам (зарплата производства в себестоимости): "
                        f"{fmt(paid)} + {fmt(sal)} = {fmt(paid + sal)} (расхождение {pct(g2)})")
            g = min(g, g2)
        worst = max(worst, g)
    if not rows:
        r.message = "Нужны два баланса, себестоимость и платежи поставщикам."
        return r
    r.details = rows
    r.status = grade(worst, 0.05, 0.25)
    r.message = {PASS: "Платежи поставщикам соответствуют закупкам.",
                 WARN: "Платежи поставщикам расходятся с расчётом: возможно, часть оплат в «прочих выплатах» "
                       "или были взаимозачёты.",
                 FAIL: "Платежи поставщикам сильно расходятся с закупками: скрытая закупка или вывод денег."}[r.status]
    r.action = "" if r.status == PASS else "Спросить клиента о взаимозачётах и составе «прочих выплат», запросить ОСВ по 3310."
    return r


# ====================================================== B. Данные учёта (ОСВ)
def _osv_row(d: AnalysisInput, acc: str) -> Optional[pd.Series]:
    if d.osv is None:
        return None
    m = d.osv[d.osv["account"] == acc]
    return None if m.empty else m.iloc[0]


def _osv_end(row: pd.Series, side: str) -> float:
    """Конечное сальдо в тыс. тенге (D — дебетовое, K — кредитовое, со знаком)."""
    val = row["sd_e"] - row["sk_e"] if side == "D" else row["sk_e"] - row["sd_e"]
    return val / 1000.0


def _subaccounts(d: AnalysisInput, acc: str) -> pd.DataFrame:
    prefix = acc[:2]
    m = d.osv[(d.osv["account"].str.startswith(prefix)) & (d.osv["account"] != acc)
              & (d.osv["account"].str.len() == 4) & (d.osv["account"].str[2:] != "00")]
    return m[m["account"].str[3] == "0"] if acc.endswith("00") else m.iloc[0:0]


def _balance_vs_osv(cid, title, acc, codes, label, side, weight, critical, action) -> Callable:
    codes = codes if isinstance(codes, tuple) else (codes,)

    def run(d: AnalysisInput) -> CheckResult:
        r = CheckResult(cid, "B", title, weight, critical)
        row = _osv_row(d, acc)
        bal = [d.v(d.last, c) for c in codes]
        if row is None or any(b is None for b in bal):
            r.message = f"ОСВ по счёту {acc} не предоставлена." if row is None else "Нет статьи в балансе."
            return r
        b = sum(bal)
        o = _osv_end(row, side)
        rows = [f"{d.last}: «{label}» в балансе {fmt(b)} тыс.; сальдо счёта {acc} в ОСВ {fmt(o * 1000)} тенге "
                f"= {fmt(o)} тыс."]
        worst = 0 if tolerance_ok(b, o) else rel_gap(b, o)
        subs = _subaccounts(d, acc)
        if not subs.empty:
            s = sum(_osv_end(sr, side) for _, sr in subs.iterrows())
            parts = " + ".join(f"{sr['account']} {fmt(_osv_end(sr, side) * 1000)}" for _, sr in subs.iterrows())
            rows.append(f"Субсчета: {parts} = {fmt(s * 1000)} тенге")
            if not tolerance_ok(s, o):
                worst = max(worst, min(0.04, rel_gap(s, o)))
                rows.append("Сумма субсчетов не равна счёту: ОСВ неполная или отредактирована.")
        r.details = rows
        r.status = grade(worst, 0.003, 0.03)
        r.message = {PASS: f"Статья «{label}» подтверждается учётом (ОСВ).",
                     WARN: f"Статья «{label}» отличается от ОСВ сверх округления.",
                     FAIL: f"Статья «{label}» в отчётности не совпадает с учётом: отчётность составлена "
                           f"не из учётной базы («для банка»)."}[r.status]
        r.action = "" if r.status == PASS else action
        return r
    return run


b1_cash = _balance_vs_osv("B1", "Денежные средства: Баланс ↔ ОСВ 1000 ↔ субсчета", "1000", "cash",
                          "Денежные средства", "D", 15, False,
                          "Запросить выписки банка на отчётную дату и карточки счетов 1010/1030.")
b2_receivables = _balance_vs_osv("B2", "Дебиторская задолженность: Баланс ↔ ОСВ 1200", "1200", "receivables",
                                 "Дебиторская задолженность", "D", 15, False,
                                 "Запросить ОСВ по 1210 в разрезе покупателей, акты сверки и договоры.")
b3_inventory = _balance_vs_osv("B3", "Запасы: Баланс ↔ ОСВ 1300 ↔ субсчета", "1300", "inventory",
                               "Запасы", "D", 12, False,
                               "Запросить ОСВ по 1330 по номенклатуре и провести осмотр склада.")
b4_payables = _balance_vs_osv("B4", "Кредиторская задолженность: Баланс ↔ ОСВ 3300", "3300", "payables",
                              "Кредиторская задолженность", "K", 12, False,
                              "Запросить ОСВ по 3310 по поставщикам и акты сверки с основным поставщиком.")
b5_loans = _balance_vs_osv("B5", "Финансовые обязательства: Баланс ↔ ОСВ 3000", "3000",
                           ("bank_loans_st", "other_fin_liab_st"), "Краткосрочные финансовые обязательства",
                           "K", 20, True,
                           "Займы в учёте больше, чем в отчётности: запросить ПКБ, договоры займов и акты сверки "
                           "с кредиторами (включая МФО и связанных лиц).")


def b6_revenue_osv(d: AnalysisInput) -> CheckResult:
    r = CheckResult("B6", "B", "Выручка: ОПиУ ↔ оборот счёта 6000/6010 в ОСВ", 25, True)
    row = _osv_row(d, "6000") if d.osv is not None else None
    if row is None and d.osv is not None:
        row = _osv_row(d, "6010")
    rev = d.v(d.last, "revenue")
    if row is None or rev is None:
        r.message = "ОСВ по счёту 6000 не предоставлена."
        return r
    o = row["tk"] / 1000.0
    g = 0 if tolerance_ok(rev, o) else rel_gap(rev, o)
    r.details = [f"{d.last}: выручка в ОПиУ {fmt(rev)} тыс.; кредитовый оборот счёта {row['account']} "
                 f"{fmt(row['tk'])} тенге = {fmt(o)} тыс. (расхождение {pct(g)})"]
    r.status = grade(g, 0.003, 0.02)
    r.message = {PASS: "Выручка в отчётности равна выручке в бухгалтерском учёте.",
                 WARN: "Выручка немного отличается от учёта.",
                 FAIL: "Выручка в отчётности для банка больше, чем в учёте: выручка «нарисована»."}[r.status]
    r.action = "" if r.status == PASS else "Запросить карточку счёта 6010 и реестр договоров с покупателями."
    return r


def b7_breakdowns(d: AnalysisInput) -> CheckResult:
    r = CheckResult("B7", "B", "Расшифровки по контрагентам и номенклатуре", 8, False)
    if d.breakdown is None or d.osv is None:
        r.message = "Расшифровки (ОСВ по контрагентам) не предоставлены."
        return r
    rows, worst, flags = [], 0.0, []
    for acc, grp in d.breakdown.groupby("account"):
        orow = _osv_row(d, acc)
        total = grp["s_e"].sum()
        if orow is not None:
            o = abs(orow["sd_e"] - orow["sk_e"])
            ok = abs(total - o) <= 1000
            worst = max(worst, 0 if ok else min(0.2, rel_gap(total, o)))
            rows.append(f"Счёт {acc}: сумма по расшифровке {fmt(total)} тенге, в ОСВ {fmt(o)} тенге "
                        f"{'✔' if ok else '✘'}")
        dormant = grp[(grp["td"] == 0) & (grp["tk"] == 0) & (grp["s_e"] > 0)]
        for _, x in dormant.iterrows():
            flags.append(f"{acc} · {x['item']}: остаток {fmt(x['s_e'])} тенге без движения за год — "
                         f"кандидат в сомнительную задолженность.")
        neg = grp[grp["s_e"] < 0]
        for _, x in neg.iterrows():
            flags.append(f"{acc} · {x['item']}: отрицательное сальдо {fmt(x['s_e'])} тенге (переплата / аванс).")
        if total > 0:
            top = grp.loc[grp["s_e"].idxmax()]
            share = top["s_e"] / total
            if share > 0.5 and len(grp) > 1:
                flags.append(f"{acc} · {top['item']}: {pct(share, 0)} остатка — концентрация на одной позиции.")
    r.details = rows + flags
    if worst > 0.02:
        r.status = FAIL
    elif flags:
        r.status = WARN
    else:
        r.status = PASS
    r.message = {PASS: "Расшифровки сходятся с ОСВ, аномалий нет.",
                 WARN: "Расшифровки сходятся, но есть позиции, требующие пояснения.",
                 FAIL: "Расшифровки не сходятся с ОСВ."}[r.status]
    r.action = "" if r.status == PASS else "Запросить договоры и акты сверки по отмеченным контрагентам."
    return r


def b8_cards_vs_osv(d: AnalysisInput) -> CheckResult:
    r = CheckResult("B8", "B", "Карточки счетов ↔ ОСВ (обороты и остатки)", 12, False)
    if d.cards is None or d.osv is None:
        r.message = "Карточки счетов не предоставлены."
        return r
    rows, worst = [], 0.0
    for acc, grp in d.cards.groupby("account"):
        orow = _osv_row(d, acc)
        dt, kt = grp["debit"].sum(), grp["credit"].sum()
        if orow is None:
            rows.append(f"Карточка {acc}: такого счёта нет в ОСВ ✘")
            worst = max(worst, 1.0)
            continue
        g = max(rel_gap(dt, orow["td"]), rel_gap(kt, orow["tk"]))
        end_card = orow["sd_b"] - orow["sk_b"] + dt - kt
        end_osv = orow["sd_e"] - orow["sk_e"]
        g_end = 0 if abs(end_card - end_osv) <= 1 else rel_gap(end_card, end_osv)
        worst = max(worst, g, min(g_end, 1))
        ok = "✔" if max(g, g_end) <= 0.001 else "✘"
        rows.append(f"Карточка {acc}: оборот Дт {fmt(dt)} / Кт {fmt(kt)} тенге ({len(grp)} проводок); "
                    f"в ОСВ Дт {fmt(orow['td'])} / Кт {fmt(orow['tk'])}; сальдо на конец по карточке "
                    f"{fmt(end_card)}, в ОСВ {fmt(end_osv)} {ok}")
    r.details = rows
    r.status = grade(worst, 0.001, 0.02)
    r.message = {PASS: "Карточки счетов полностью совпадают с ОСВ: ОСВ собрана из реальных проводок.",
                 WARN: "Карточки немного расходятся с ОСВ.",
                 FAIL: "Карточки счетов не совпадают с ОСВ: ОСВ или карточки отредактированы вручную."}[r.status]
    r.action = "" if r.status == PASS else "Запросить выгрузку карточек и ОСВ из 1С в присутствии кредитного специалиста."
    return r


def _norm(s: str) -> str:
    return re.sub(r"[\s«»\"'.,№#]+", " ", str(s).lower()).strip()


def b9_contracts(d: AnalysisInput) -> CheckResult:
    r = CheckResult("B9", "B", "Реестр контрактов ↔ карточки 6010 (выполнено) и 1030 (оплачено)", 15, False)
    if d.contracts is None or d.cards is None:
        r.message = "Реестр контрактов или карточки счетов 6010/1030 не предоставлены."
        return r
    c = d.cards.copy()
    c["year"] = pd.to_datetime(c["date"], errors="coerce", dayfirst=True).dt.year
    c["an_d_n"], c["an_k_n"] = c["an_d"].map(_norm), c["an_k"].map(_norm)
    has6010 = (c["account"] == "6010").any()
    has1030 = (c["account"] == "1030").any()
    rows, worst, missing = [], 0.0, []
    for _, k in d.contracts.iterrows():
        party, num = _norm(k["counterparty"]), _norm(k["contract"])
        y = int(k["year"]) if k["year"] else None
        def match(col):
            m = c[col].str.contains(party, regex=False) & c[col].str.contains(num, regex=False)
            return m & (c["year"] == y) if y else m
        label = f"{k['counterparty']}, {k['contract']}" + (f", {y}" if y else "")
        found = False
        if has6010:
            done = c.loc[(c["account"] == "6010") & match("an_d_n"), "credit"].sum()
            found |= done > 0
            g = rel_gap(done, k["done"]) if k["done"] else 0
            worst = max(worst, g)
            rows.append(f"{label}: выполнено по реестру {fmt(k['done'])}, в карточке 6010 {fmt(done)} "
                        f"{'✔' if g <= 0.01 else '✘ (' + pct(g) + ')'}")
        if has1030:
            paid = c.loc[(c["account"] == "1030") & match("an_k_n"), "debit"].sum()
            found |= paid > 0
            g = rel_gap(paid, k["paid"]) if k["paid"] else 0
            worst = max(worst, g)
            rows.append(f"{label}: оплачено по реестру {fmt(k['paid'])}, в карточке 1030 {fmt(paid)} "
                        f"{'✔' if g <= 0.01 else '✘ (' + pct(g) + ')'}")
            if k["paid"] > k["done"] * VAT * 1.01:
                rows.append(f"{label}: оплачено больше выполнения — получен аванс, проверьте его в балансе.")
        if not found:
            missing.append(label)
    if missing:
        worst = 1.0
        rows += [f"Договор не найден в учёте (6010 и 1030): {m} — может быть фиктивным." for m in missing]
    r.details = rows
    r.status = grade(worst, 0.01, 0.05)
    r.message = {PASS: "Выполнение и оплата по договорам из реестра подтверждаются учётом.",
                 WARN: "Суммы по договорам немного расходятся с учётом.",
                 FAIL: "Реестр контрактов не подтверждается учётом: объём работ завышен, деньги не поступали "
                       "или договор фиктивный."}[r.status]
    r.action = "" if r.status == PASS else ("Запросить по отмеченным договорам акты выполненных работ, акты сверки "
                                            "взаиморасчётов и выписку по расчётному счёту.")
    return r


# ============================================ C. Выписка и декларация
def c1_revenue_by_bank(d: AnalysisInput) -> CheckResult:
    r = CheckResult("C1", "C", "Выручка подтверждена деньгами на банковском счёте", 25, True)
    rev = d.v(d.last, "revenue")
    if d.bank is None or rev is None:
        r.message = "Выписка банка не предоставлена."
        return r
    b = classify_bank(d.bank)
    got = bank_sum(b, "revenue_in", "inflow")
    # Сравниваем с выручкой с НДС без поправки на рост ДЗ: фиктивные продажи как раз «сидят» в ДЗ,
    # и поправка спрятала бы их. Рост ДЗ показываем отдельно как пояснение.
    expected = rev * VAT
    share = got / expected if expected > 0 else None
    r.details = [f"Поступления от покупателей по выписке: {fmt(got)} тыс. тенге "
                 f"({int((b['category'] == 'revenue_in').sum())} платежей)",
                 f"Выручка с НДС: {fmt(rev)} × 1,12 = {fmt(expected)} тыс.",
                 f"Подтверждено деньгами: {pct(share)}"]
    ar0 = d.v(d.prev, "receivables") if d.prev else None
    ar1 = d.v(d.last, "receivables")
    if need(ar0, ar1) and ar1 > ar0:
        r.details.append(f"Неоплаченная часть ушла в рост дебиторки на {fmt(ar1 - ar0)} тыс. — "
                         f"её реальность проверяется в B2 и D1.")
    gap = abs(1 - share) if share is not None else 1
    r.status = grade(gap, 0.05, 0.15)
    r.message = {PASS: "Выручка подтверждена поступлениями на счёт.",
                 WARN: "Выручка подтверждена деньгами частично (85–95 %).",
                 FAIL: f"Деньгами подтверждено только {pct(share)} выручки: выручка завышена "
                       f"или идёт через другие счета."}[r.status]
    r.action = "" if r.status == PASS else "Запросить выписки по ВСЕМ счетам компании во всех банках за 12 месяцев."
    return r


def c2_cf_vs_bank(d: AnalysisInput) -> CheckResult:
    r = CheckResult("C2", "C", "ОДДС ↔ выписка: поступления от покупателей", 15, False)
    cfc = d.v(d.last, "cf_customers")
    if d.bank is None or cfc is None:
        r.message = "Выписка банка не предоставлена."
        return r
    b = classify_bank(d.bank)
    got = bank_sum(b, "revenue_in", "inflow")
    g = rel_gap(got, cfc)
    r.details = [f"ОДДС «поступления от реализации» {fmt(cfc)} тыс.; по выписке от покупателей {fmt(got)} тыс. "
                 f"(расхождение {pct(g)})"]
    r.status = grade(g, 0.03, 0.10)
    r.message = {PASS: "ОДДС совпадает с фактическими поступлениями по выписке.",
                 WARN: "ОДДС немного отличается от выписки.",
                 FAIL: "В ОДДС поступлений от покупателей больше, чем в банке: в «выручку» могли записать "
                       "займы или ОДДС составлен вручную."}[r.status]
    r.action = "" if r.status == PASS else "Сверить ОДДС с выписками построчно, запросить карточку счёта 1030."
    return r


def c3_hidden_loans(d: AnalysisInput) -> CheckResult:
    r = CheckResult("C3", "C", "Займы в выписке, которых нет в отчётности", 25, True)
    if d.bank is None:
        r.message = "Выписка банка не предоставлена."
        return r
    b = classify_bank(d.bank)
    got = bank_sum(b, "loan_in", "inflow")
    cf = z(d.v(d.last, "cf_borrowings"))
    lenders = (b[b["category"] == "loan_in"].groupby("counterparty")["inflow"].sum() / 1000).sort_values(ascending=False)
    r.details = [f"Получено займов по выписке: {fmt(got)} тыс.; в ОДДС «получение займов»: {fmt(cf)} тыс."]
    r.details += [f"Кредитор: {name} — {fmt(v)} тыс." for name, v in lenders.head(5).items()]
    excess = got - cf
    g = excess / max(got, 1) if excess > 0 else 0
    r.status = grade(g, 0.03, 0.10)
    r.message = {PASS: "Все займы из выписки отражены в отчётности.",
                 WARN: "Займов в выписке немного больше, чем в ОДДС.",
                 FAIL: f"По выписке получено на {fmt(excess)} тыс. больше займов, чем показано: "
                       f"долг скрыт или показан как выручка."}[r.status]
    r.action = "" if r.status == PASS else "Запросить ПКБ, договоры с указанными кредиторами и график погашения."
    return r


def c4_tax_declaration(d: AnalysisInput) -> CheckResult:
    r = CheckResult("C4", "C", "Выручка: ОПиУ ↔ декларация по КПН (ф. 100.00)", 20, True)
    rev, decl = d.v(d.last, "revenue"), d.app.decl_revenue
    if not need(rev, decl):
        r.message = "Данные декларации по КПН не указаны."
        return r
    g = 0 if tolerance_ok(rev, decl) else (rev - decl) / max(decl, 1)
    r.details = [f"{d.last}: выручка в ОПиУ {fmt(rev)} тыс.; в декларации КПН {fmt(decl)} тыс. "
                 f"(ОПиУ больше на {pct(max(g, 0))})"]
    r.status = grade(max(g, 0), 0.01, 0.05)
    r.message = {PASS: "Выручка совпадает с декларацией, сданной в налоговую.",
                 WARN: "Выручка в ОПиУ немного больше, чем в декларации.",
                 FAIL: "Выручка для банка больше, чем для налоговой: отчётность «улучшена»."}[r.status]
    r.action = "" if r.status == PASS else "Запросить декларацию ф. 100.00 с отметкой КГД и пояснение расхождения."
    return r


# ============================================ D. Манипуляция прибылью
def _dso(d: AnalysisInput, y: int) -> Optional[float]:
    ar, rev = d.v(y, "receivables"), d.v(y, "revenue")
    return ar / VAT / rev * 365 if need(ar, rev) and rev > 0 else None


def d1_dso(d: AnalysisInput) -> CheckResult:
    r = CheckResult("D1", "D", "Оборачиваемость дебиторской задолженности (дни)", 12, False)
    if d.prev is None:
        r.message = "Нужны минимум два года."
        return r
    s0, s1 = _dso(d, d.prev), _dso(d, d.last)
    if not need(s0, s1):
        r.message = "Нет выручки или ДЗ."
        return r
    ratio = s1 / s0 if s0 > 0 else 1
    r.details = [f"Период оборота ДЗ: {d.prev} — {fmt(s0, 1)} дн., {d.last} — {fmt(s1, 1)} дн. (×{fmt(ratio, 2)})"]
    r.status = FAIL if ratio >= 1.8 else WARN if ratio >= 1.4 else PASS
    r.message = {PASS: "Покупатели платят в обычные сроки.",
                 WARN: "Покупатели стали платить заметно медленнее.",
                 FAIL: "Дебиторка растёт намного быстрее выручки: нужно подтвердить реальность продаж "
                       "(в схемах завышения выручки фиктивные продажи «сидят» в ДЗ)."}[r.status]
    r.action = "" if r.status == PASS else "Запросить реестр ДЗ по срокам (aging) и акты сверки с крупнейшими покупателями."
    return r


def d2_margin(d: AnalysisInput) -> CheckResult:
    r = CheckResult("D2", "D", "Скачок валовой маржи", 10, False)
    if d.prev is None:
        r.message = "Нужны минимум два года."
        return r
    def gm(y):
        rev, c = d.v(y, "revenue"), d.v(y, "cogs")
        return (rev - c) / rev if need(rev, c) and rev > 0 else None
    m0, m1 = gm(d.prev), gm(d.last)
    if not need(m0, m1):
        r.message = "Нет выручки или себестоимости."
        return r
    jump = m1 - m0
    r.details = [f"Валовая маржа: {d.prev} — {pct(m0)}, {d.last} — {pct(m1)} (изменение {pct(jump)} п.п.)"]
    r.status = FAIL if jump >= 0.10 else WARN if jump >= 0.05 else PASS
    r.message = {PASS: "Маржа стабильна.",
                 WARN: "Маржа выросла на 5–10 п.п. — нужно объяснение.",
                 FAIL: "Маржа выросла более чем на 10 п.п. за год — нетипично для бизнеса, "
                       "выручка или себестоимость подогнаны."}[r.status]
    r.action = "" if r.status == PASS else "Запросить расшифровку себестоимости и прайс-листы/договоры с поставщиками."
    return r


def d3_accruals(d: AnalysisInput) -> CheckResult:
    r = CheckResult("D3", "D", "Качество прибыли: прибыль без денег (Sloan)", 8, False)
    y = d.last
    np_, cfo = d.v(y, "net_profit"), d.v(y, "cf_operating")
    ta1 = d.v(y, "total_assets")
    ta0 = d.v(d.prev, "total_assets") if d.prev else None
    if not need(np_, cfo, ta1):
        r.message = "Нет прибыли, операционного потока или активов."
        return r
    avg = (ta1 + ta0) / 2 if ta0 else ta1
    acc = (np_ - cfo) / avg
    r.details = [f"{y}: (чистая прибыль {fmt(np_)} − операционный поток {fmt(cfo)}) / средние активы {fmt(avg)} "
                 f"= {pct(acc)}"]
    r.status = FAIL if acc > 0.12 else WARN if acc > 0.06 else PASS
    r.message = {PASS: "Прибыль подкреплена операционным денежным потоком.",
                 WARN: "Значительная часть прибыли не подкреплена деньгами.",
                 FAIL: "Прибыль существует только «на бумаге»: деньги не поступили."}[r.status]
    r.action = "" if r.status == PASS else "Разобрать с клиентом, где деньги от прибыли: ДЗ, запасы, авансы."
    return r


def d4_beneish(d: AnalysisInput) -> CheckResult:
    r = CheckResult("D4", "D", "Beneish M-Score (8 факторов)", 12, False)
    if d.prev is None:
        r.message = "Нужны минимум два года."
        return r
    p, y = d.prev, d.last
    g = lambda c, yy: d.v(yy, c)
    try:
        rev0, rev1 = g("revenue", p), g("revenue", y)
        ar0, ar1 = g("receivables", p), g("receivables", y)
        cg0, cg1 = g("cogs", p), g("cogs", y)
        ta0, ta1 = g("total_assets", p), g("total_assets", y)
        ca0, ca1 = g("current_assets", p), g("current_assets", y)
        pp0, pp1 = z(g("ppe", p)), z(g("ppe", y))
        if not need(rev0, rev1, ar0, ar1, cg0, cg1, ta0, ta1, ca0, ca1) or min(rev0, rev1, ta0, ta1) <= 0:
            r.message = "Недостаточно данных для M-Score."
            return r
        dsri = (ar1 / rev1) / (ar0 / rev0) if ar0 > 0 else 1
        gm0, gm1 = (rev0 - cg0) / rev0, (rev1 - cg1) / rev1
        gmi = gm0 / gm1 if gm1 > 0 and gm0 > 0 else 1
        aq0, aq1 = 1 - (ca0 + pp0) / ta0, 1 - (ca1 + pp1) / ta1
        aqi = aq1 / aq0 if aq0 > 0.01 and aq1 > 0.01 else 1
        sgi = rev1 / rev0
        dep0, dep1 = z(g("depreciation", p)), z(g("depreciation", y))
        depi = ((dep0 / (dep0 + pp0)) / (dep1 / (dep1 + pp1))) if dep0 > 0 and dep1 > 0 else 1
        sga0 = z(g("selling_exp", p)) + z(g("admin_exp", p))
        sga1 = z(g("selling_exp", y)) + z(g("admin_exp", y))
        sgai = (sga1 / rev1) / (sga0 / rev0) if sga0 > 0 else 1
        tl0, tl1 = g("total_liabilities", p), g("total_liabilities", y)
        lvgi = (tl1 / ta1) / (tl0 / ta0) if need(tl0, tl1) and tl0 > 0 else 1
        np_, cfo = g("net_profit", y), g("cf_operating", y)
        tata = (np_ - cfo) / ta1 if need(np_, cfo) else 0
    except ZeroDivisionError:
        r.message = "Недостаточно данных для M-Score."
        return r
    m = (-4.84 + 0.920 * dsri + 0.528 * gmi + 0.404 * aqi + 0.892 * sgi + 0.115 * depi
         - 0.172 * sgai + 4.679 * tata - 0.327 * lvgi)
    r.details = [f"DSRI {fmt(dsri, 2)} · GMI {fmt(gmi, 2)} · AQI {fmt(aqi, 2)} · SGI {fmt(sgi, 2)} · "
                 f"DEPI {fmt(depi, 2)} · SGAI {fmt(sgai, 2)} · TATA {fmt(tata, 3)} · LVGI {fmt(lvgi, 2)}",
                 f"M-Score = {fmt(m, 2)} (порог манипуляции −1,78; зона внимания от −2,22)"]
    r.status = FAIL if m > -1.78 else WARN if m > -2.22 else PASS
    r.message = {PASS: "Модель Beneish не видит признаков манипуляции прибылью.",
                 WARN: "M-Score в зоне внимания.",
                 FAIL: "M-Score выше порога: показатели похожи на профиль компаний, манипулировавших прибылью; "
                       "нужна углублённая проверка."}[r.status]
    r.action = "" if r.status == PASS else "Углублённая проверка выручки и ДЗ; модель обучена на компаниях США — только сигнал."
    return r


# ============================================ E. «Нарисованные» цифры
BENFORD = np.log10(1 + 1 / np.arange(1, 10))


def e1_benford(d: AnalysisInput) -> CheckResult:
    r = CheckResult("E1", "E", "Закон Бенфорда для сумм платежей в выписке", 15, False)
    if d.bank is None:
        r.message = "Выписка банка не предоставлена."
        return r
    amounts = (d.bank["inflow"] + d.bank["outflow"]).to_numpy()
    amounts = amounts[amounts >= 10]
    if len(amounts) < 100:
        r.message = f"Слишком мало платежей ({len(amounts)}) для теста Бенфорда — нужно от 100."
        return r
    first = np.array([int(str(int(a))[0]) for a in amounts])
    obs = np.array([(first == k).mean() for k in range(1, 10)])
    mad = float(np.mean(np.abs(obs - BENFORD)))
    n = len(amounts)
    chi2 = float(n * np.sum((obs - BENFORD) ** 2 / BENFORD))
    r.details = [f"Платежей: {n}. MAD = {fmt(mad, 4)} (норма до 0,012; несоответствие от 0,015, Nigrini 2012); "
                 f"χ² = {fmt(chi2, 1)} (критическое 15,5 при 8 ст. св.)",
                 "Первая цифра, факт / Бенфорд: " + ", ".join(
                     f"{k}: {pct(obs[k - 1], 0)}/{pct(BENFORD[k - 1], 0)}" for k in range(1, 10))]
    if mad > 0.015 and chi2 > 15.5:
        r.status = FAIL
    elif mad > 0.012:
        r.status = WARN
    else:
        r.status = PASS
    r.message = {PASS: "Распределение сумм платежей естественное.",
                 WARN: "Распределение первых цифр немного отклоняется от естественного.",
                 FAIL: "Суммы платежей не подчиняются закону Бенфорда: выписка или операции «сконструированы»."}[r.status]
    r.action = "" if r.status == PASS else "Запросить оригинал выписки напрямую из банка (через API или с печатью банка)."
    return r


def e2_round_and_copies(d: AnalysisInput) -> CheckResult:
    r = CheckResult("E2", "E", "Круглые суммы и строки, скопированные из прошлого года", 15, False)
    rows, score = [], 0
    vals = [v for y in d.years for v in d.st[y].values() if v not in (None, 0)]
    if vals:
        round_share = sum(1 for v in vals if abs(v) >= 1000 and v % 1000 == 0) / len(vals)
        rows.append(f"Круглые суммы в отчётности (кратные 1 000 тыс.): {pct(round_share, 0)} строк")
        score += 2 if round_share > 0.5 else 1 if round_share > 0.25 else 0
    if d.bank is not None and len(d.bank) >= 20:
        amt = (d.bank["inflow"] + d.bank["outflow"])
        amt = amt[amt > 0]
        bround = float((amt % 100000 == 0).mean())
        rows.append(f"Круглые платежи в выписке (кратные 100 000 тенге): {pct(bround, 0)}")
        score += 2 if bround > 0.30 else 1 if bround > 0.15 else 0
    copies = []
    flow_codes = [c for c in ("revenue", "cogs", "selling_exp", "admin_exp", "finance_exp", "other_income",
                              "other_exp", "cf_customers", "cf_suppliers", "cf_salary", "cf_other_out",
                              "cf_interest_paid", "receivables", "inventory", "payables")]
    for p, y in zip(d.years, d.years[1:]):
        for c in flow_codes:
            a, b = d.v(p, c), d.v(y, c)
            if need(a, b) and a != 0 and a == b:
                copies.append(f"{c} = {fmt(a)}")
    if copies:
        rows.append(f"Строки, повторяющиеся год к году один в один: {len(copies)} ({'; '.join(copies[:5])})")
    score += 2 if len(copies) >= 3 else 1 if copies else 0
    if not rows:
        r.message = "Недостаточно данных."
        return r
    r.details = rows
    r.status = FAIL if score >= 4 else WARN if score >= 2 else PASS
    r.message = {PASS: "Цифры выглядят как результат реального учёта.",
                 WARN: "Есть признаки ручного составления цифр.",
                 FAIL: "Много круглых сумм и повторов: отчётность, скорее всего, составлена вручную."}[r.status]
    r.action = "" if r.status == PASS else "Запросить выгрузку ОСВ и карточек счетов непосредственно из 1С."
    return r


ALL_CHECKS: List[Callable[[AnalysisInput], CheckResult]] = [
    a1_balance_equation, a2_cash_link, a3_retained_earnings, a4_equity_change,
    a5_interest, a6_debt, a7_revenue_receipts, a8_cogs_payments,
    b1_cash, b2_receivables, b3_inventory, b4_payables, b5_loans, b6_revenue_osv, b7_breakdowns,
    b8_cards_vs_osv, b9_contracts,
    c1_revenue_by_bank, c2_cf_vs_bank, c3_hidden_loans, c4_tax_declaration,
    d1_dso, d2_margin, d3_accruals, d4_beneish,
    e1_benford, e2_round_and_copies,
]
assert len(ALL_CHECKS) == 27

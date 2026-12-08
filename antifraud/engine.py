"""Движок FinGuard Antifraud: 27 проверок + расчёт ПОС -> риск 0–100, вердикт, лимит."""
from __future__ import annotations

import math
import time
from typing import Any, Dict, List

from .checks import ALL_CHECKS, FAIL, GROUPS, PASS, SKIP, WARN, CheckResult, fmt, pct
from .loader import AnalysisInput
from .schema import VAT

THRESHOLD_REVIEW = 25   # от 25 — дополнительная проверка
THRESHOLD_STOP = 55     # от 55 — остановить заявку
CRITICAL_FLOOR = 60     # провал критичной проверки поднимает риск минимум до этого уровня
SCALE = 75              # риск = 100 · (1 − e^(−баллы/75)): несколько сигналов складываются, но не превышают 100


def working_capital_need(d: AnalysisInput) -> Dict[str, Any]:
    """Потребность в оборотных средствах (ПОС) по последнему году.

    ПОС = Итоговые затраты / дни периода × Финансовый цикл − Собственный оборотный капитал
    Финансовый цикл = оборот ТМЗ + оборот ДЗ − оборот КЗ (в днях)
    СОК = Текущие активы − Текущие обязательства
    """
    y, days = d.last, 365
    v = lambda c: d.v(y, c)
    rev, cogs = v("revenue"), v("cogs")
    inv, ar, ap = v("inventory"), v("receivables"), v("payables")
    ca, cl = v("current_assets"), v("current_liabilities")
    if None in (rev, cogs, inv, ar, ap, ca, cl) or rev <= 0 or cogs <= 0:
        return {"available": False, "message": "Недостаточно данных для расчёта ПОС."}
    costs = cogs + (v("selling_exp") or 0) + (v("admin_exp") or 0)
    d_inv = inv / cogs * days
    d_ar = ar / VAT / rev * days
    d_ap = ap / VAT / costs * days
    fin_cycle = d_inv + d_ar - d_ap
    own_wc = ca - cl
    need = costs / days * fin_cycle - own_wc
    return {
        "available": True,
        "year": y,
        "days_inventory": round(d_inv, 1),
        "days_receivables": round(d_ar, 1),
        "days_payables": round(d_ap, 1),
        "operating_cycle": round(d_inv + d_ar, 1),
        "financial_cycle": round(fin_cycle, 1),
        "total_costs": round(costs, 1),
        "own_working_capital": round(own_wc, 1),
        "need": round(need, 1),
        "formula": (f"{fmt(costs)} / {days} × {fmt(fin_cycle, 1)} дн. − СОК {fmt(own_wc)} = {fmt(need)} тыс. тенге"),
        "cycle_formula": (f"ТМЗ {fmt(d_inv, 1)} + ДЗ {fmt(d_ar, 1)} − КЗ {fmt(d_ap, 1)} = {fmt(fin_cycle, 1)} дн."),
    }


def pos_check(d: AnalysisInput, pos: Dict[str, Any]) -> CheckResult:
    r = CheckResult("F1", "F", "Запрошенная сумма ↔ потребность в оборотных средствах", 20, False)
    if not d.app.is_working_capital:
        r.message = "Кредит не на пополнение оборотных средств — проверка не применяется."
        return r
    if not pos.get("available") or d.app.requested is None:
        r.message = pos.get("message", "Не указана запрошенная сумма.")
        return r
    req, need = d.app.requested, pos["need"]
    r.details = [f"Финансовый цикл: {pos['cycle_formula']}",
                 f"ПОС: {pos['formula']}",
                 f"Запрошено: {fmt(req)} тыс. тенге"]
    if need <= 0:
        r.status = FAIL
        r.message = "Собственного оборотного капитала достаточно: кредит на ПОС не обоснован расчётом."
    else:
        ratio = req / need
        r.details.append(f"Запрос / потребность = {fmt(ratio, 2)}")
        r.status = FAIL if ratio > 1.5 else WARN if ratio > 1.1 else PASS
        r.message = {PASS: "Запрошенная сумма в пределах расчётной потребности.",
                     WARN: "Запрос выше расчётной потребности на 10–50 %.",
                     FAIL: "Запрос значительно выше потребности в оборотных средствах: "
                           "деньги могут пойти не на оборот."}[r.status]
    r.action = "" if r.status == PASS else ("Запросить бюджет движения денег и обоснование суммы; лимит по ПОС "
                                            "ограничить расчётной потребностью.")
    return r


def recommend_limit(d: AnalysisInput, verdict: str, pos: Dict[str, Any]) -> Dict[str, Any]:
    req = d.app.requested
    if verdict == "stop":
        return {"value": 0, "basis": "Лимит не рассчитывается: отчётность не прошла проверку на достоверность."}
    if d.app.is_working_capital and pos.get("available"):
        cap = max(pos["need"], 0)
        value = min(req, cap) if req is not None else cap
        basis = f"Лимит по ПОС ограничен расчётной потребностью {fmt(cap)} тыс. тенге."
    else:
        y = d.last
        np_ = d.v(y, "net_profit") or 0
        ebitda = (d.extra or {}).get("ebitda", {}).get(y)
        if ebitda is None:
            ebitda = np_ + (d.v(y, "income_tax") or 0) + (d.v(y, "finance_exp") or 0) + (d.v(y, "depreciation") or 0)
        debt = sum((d.v(y, c) or 0) for c in ("bank_loans_st", "other_fin_liab_st", "long_term_debt"))
        cap = max(0.0, 3.0 * ebitda - debt)
        value = min(req, cap) if req is not None else cap
        basis = f"Долговая ёмкость: 3 × EBITDA {fmt(ebitda)} − текущий долг {fmt(debt)} = {fmt(cap)} тыс. тенге."
    if verdict == "review":
        basis += " Предварительно — после получения запрошенных документов."
    return {"value": round(value, 1), "basis": basis}


def analyze(d: AnalysisInput) -> Dict[str, Any]:
    t0 = time.perf_counter()
    results: List[CheckResult] = []
    for fn in ALL_CHECKS:
        try:
            results.append(fn(d))
        except Exception as exc:  # одна проверка не должна ронять весь анализ
            r = CheckResult(fn.__name__[:2].upper(), "A", fn.__name__, 0, False, SKIP,
                            f"Проверка не выполнена: {exc}")
            results.append(r)
    pos = working_capital_need(d)
    f1 = pos_check(d, pos)

    missing = []
    if d.osv is None:
        missing.append("ОСВ (оборотно-сальдовая ведомость)")
    if d.bank is None:
        missing.append("банковская выписка")
    if d.app.decl_revenue is None:
        missing.append("декларация по КПН")
    if all(d.v(y, "cf_operating") is None for y in d.years):
        missing.append("отчёт о движении денежных средств (ОДДС)")
    if all(d.v(y, "cogs") is None for y in d.years):
        missing.append("полный отчёт о прибылях и убытках (себестоимость и расходы)")
    all_checks = results + [f1]
    # Риск считается только по найденным признакам: отсутствие документа — не доказательство фальсификации.
    points = sum(r.points for r in all_checks)
    risk = 100 * (1 - math.exp(-points / SCALE))
    critical_fails = [r for r in all_checks if r.critical and r.status == FAIL]
    if critical_fails:
        risk = max(risk, CRITICAL_FLOOR)
    risk = round(min(risk, 100), 1)

    verdict = "stop" if risk >= THRESHOLD_STOP else "review" if risk >= THRESHOLD_REVIEW else "proceed"
    if verdict == "proceed" and missing:
        verdict = "review"   # неполный пакет: решение только после получения документов
    verdict_text = {"proceed": "Продолжать рассмотрение заявки",
                    "review": "Нужна дополнительная проверка",
                    "stop": "Остановить заявку до проверки документов"}[verdict]
    if verdict == "review" and missing and risk < THRESHOLD_REVIEW:
        verdict_text = "Нужны документы для полной проверки"

    actions = []
    for r in sorted(all_checks, key=lambda x: -x.points):
        if r.action and r.action not in actions and r.status in (WARN, FAIL):
            actions.append(r.action)
    actions = actions[:7]
    for m in missing:
        actions.append(f"Запросить у заёмщика: {m}.")

    counts = {s: sum(1 for r in results if r.status == s) for s in (PASS, WARN, FAIL, SKIP)}
    completeness = round(100 * (len(results) - counts[SKIP]) / len(results))
    return {
        "company": d.app.company,
        "input_type": (d.extra or {}).get("source", "template"),
        "years": d.years,
        "purpose": d.app.purpose,
        "requested": d.app.requested,
        "risk_score": risk,
        "verdict": verdict,
        "verdict_text": verdict_text,
        "points": round(points, 1),
        "critical_failures": [r.id for r in critical_fails],
        "counts": counts,
        "completeness": completeness,
        "checks_total": len(results),
        "checks": [r.to_dict() for r in results],
        "pos_check": f1.to_dict(),
        "working_capital": pos,
        "limit": recommend_limit(d, verdict, pos),
        "missing_documents": missing,
        "actions": actions,
        "groups": GROUPS,
        "thresholds": {"review": THRESHOLD_REVIEW, "stop": THRESHOLD_STOP},
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "disclaimer": "Система показывает сигналы и документы для проверки. Решение принимает кредитный специалист.",
    }

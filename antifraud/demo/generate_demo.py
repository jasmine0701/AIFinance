"""Генератор демонстрационных заявок и пустого шаблона FinGuard Antifraud.

Базовая компания — обезличенный пример оптовой торговли (сахар, крупы): Баланс, ОПиУ, ОДДС
за 2018–2019 гг. и ОСВ за 2019 г. Названия контрагентов вымышленные, выписка банка
синтетическая и согласована с ОДДС. Все данные обезличены, это не данные реального клиента.

Запуск:  python -m antifraud.demo.generate_demo
"""
from __future__ import annotations

import copy
from datetime import date, timedelta
from pathlib import Path

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from antifraud.schema import APPLICATION_FIELDS, STATEMENT_ITEMS

OUT = Path(__file__).resolve().parent

# ---------------------------------------------------------------- база (тыс. тенге)
BASE = {
    2018: dict(cash=4269, receivables=145437, inventory=17050, advances_paid=19064, tax_assets=2244,
               other_current_assets=7394, current_assets=195458, ppe=69, noncurrent_assets=69, total_assets=195527,
               bank_loans_st=117097, other_fin_liab_st=49717, tax_liab=22153, other_current_liab=54, payables=781,
               advances_received=0, current_liabilities=189802, long_term_debt=0, total_liabilities=189802,
               share_capital=200, retained_earnings=5525, equity=5725,
               revenue=759860, cogs=737489, gross_profit=22371, selling_exp=10737, admin_exp=9011, depreciation=0,
               finance_exp=12208, other_income=7293, other_exp=5536, profit_before_tax=-7828, income_tax=0,
               net_profit=-7828,
               cf_customers=638155, cf_other_in=62111, cf_suppliers=571525, cf_salary=1281, cf_interest_paid=12208,
               cf_income_tax=0, cf_other_out=177993, cf_operating=-62741, cf_investing=0, cf_borrowings=515769,
               cf_repayments=462580, cf_dividends=0, cf_financing=53189, cash_begin=13821, cash_end=4269),
    2019: dict(cash=14525, receivables=148315, inventory=61447, advances_paid=1576, tax_assets=9975,
               other_current_assets=2, current_assets=235840, ppe=69, noncurrent_assets=69, total_assets=235909,
               bank_loans_st=112838, other_fin_liab_st=12800, tax_liab=184, other_current_liab=93, payables=96182,
               advances_received=0, current_liabilities=222097, long_term_debt=0, total_liabilities=222097,
               share_capital=200, retained_earnings=13612, equity=13812,
               revenue=1418516, cogs=1361861, gross_profit=56655, selling_exp=10109, admin_exp=23913, depreciation=0,
               finance_exp=13645, other_income=77155, other_exp=76035, profit_before_tax=10108, income_tax=2022,
               net_profit=8086,
               cf_customers=1585951, cf_other_in=13054, cf_suppliers=1293369, cf_salary=7246, cf_interest_paid=13645,
               cf_income_tax=0, cf_other_out=270230, cf_operating=14515, cf_investing=0, cf_borrowings=220010,
               cf_repayments=224269, cf_dividends=0, cf_financing=-4259, cash_begin=4269, cash_end=14525),
}

# ОСВ за 2019 г., тенге: счёт, наименование, сальдо нач. Дт/Кт, обороты Дт/Кт, сальдо кон. Дт/Кт
OSV_BASE = [
    ("1000", "Денежные средства", 4269312, 0, 5110556723, 5100300839, 14525196, 0),
    ("1010", "Денежные средства в кассе", 20627, 0, 1295202245, 1295220641, 2231, 0),
    ("1020", "Денежные средства в пути", 0, 0, 1059751871, 1059751871, 0, 0),
    ("1030", "Денежные средства на текущих банковских счетах", 4248684, 0, 2755602608, 2745328327, 14522965, 0),
    ("1200", "Краткосрочная дебиторская задолженность", 145436711, 0, 2414445542, 2411566876, 148315377, 0),
    ("1210", "ДЗ покупателей и заказчиков", 160477268, 0, 2352130948, 2343017896, 169590320, 0),
    ("1250", "ДЗ работников", 0, 0, 59761594, 59761594, 0, 0),
    ("1280", "Прочая краткосрочная ДЗ", 0, 0, 2553000, 2553000, 0, 0),
    ("1290", "Резерв по сомнительным требованиям", 0, 15040557, 0, 6234386, 0, 21274943),
    ("1300", "Запасы", 17049693, 0, 1447416766, 1403019559, 61446900, 0),
    ("1310", "Сырьё и материалы", 40179, 0, 665058, 705237, 0, 0),
    ("1330", "Товары", 17009514, 0, 1446751708, 1402314323, 61446899, 0),
    ("1400", "Текущие налоговые активы", 2243749, 0, 160688534, 152956977, 9975306, 0),
    ("1600", "Прочие краткосрочные активы", 26458452, 0, 1596064, 26477581, 1576935, 0),
    ("2400", "Основные средства", 68759, 0, 6876, 6876, 68759, 0),
    ("3000", "Краткосрочные финансовые обязательства", 0, 166813676, 510375398, 469200000, 0, 125638278),
    ("3010", "Краткосрочные банковские займы", 0, 117097000, 224269000, 220010000, 0, 112838000),
    ("3050", "Прочие краткосрочные финансовые обязательства", 0, 49716676, 286106398, 249190000, 0, 12800278),
    ("3100", "Обязательства по налогам", 0, 22153413, 212336258, 190366675, 0, 183830),
    ("3200", "Обязательства по другим обязательным платежам", 0, 53770, 980300, 1019880, 0, 93350),
    ("3300", "Краткосрочная кредиторская задолженность", 0, 780693, 1558855226, 1654256042, 0, 96181509),
    ("3310", "КЗ поставщикам и подрядчикам", 0, 501251, 1538070943, 1632012580, 0, 94442888),
    ("3350", "Задолженность по оплате труда", 0, 259192, 6700682, 8180111, 0, 1738621),
    ("3380", "Вознаграждения к выплате", 0, 0, 13644864, 13644864, 0, 0),
    ("5000", "Уставный капитал", 0, 200000, 0, 0, 0, 200000),
    ("5500", "Нераспределённая прибыль (непокрытый убыток)", 0, 5525124, 0, 8086380, 0, 13611504),
    ("6000", "Доход от реализации продукции и оказания услуг", 0, 0, 1418515888, 1418515888, 0, 0),
    ("6010", "Доход от реализации продукции и оказания услуг", 0, 0, 1418515888, 1418515888, 0, 0),
    ("6200", "Прочие доходы", 0, 0, 77155492, 77155492, 0, 0),
    ("7000", "Себестоимость реализованной продукции", 0, 0, 1361861052, 1361861052, 0, 0),
    ("7100", "Расходы по реализации", 0, 0, 10109260, 10109260, 0, 0),
    ("7200", "Административные расходы", 0, 0, 23912509, 23912509, 0, 0),
    ("7300", "Расходы на финансирование", 0, 0, 13644864, 13644864, 0, 0),
    ("7400", "Прочие расходы", 0, 0, 76035720, 76035720, 0, 0),
    ("7700", "Расходы по КПН", 0, 0, 2021595, 2021595, 0, 0),
]

# Расшифровки, тенге (контрагенты вымышленные): счёт, позиция, сальдо нач., оборот Дт, оборот Кт, сальдо кон.
BREAKDOWN_BASE = [
    ("1210", "ТОО «Продторг Казахстан»", 61200000, 1180400000, 1143100000, 98500000),
    ("1210", "ТОО «Агро-Маркет»", 22500000, 512300000, 493600000, 41200000),
    ("1210", "ТОО «Green Retail»", 0, 50910000, 50910000, 0),
    ("1210", "ИП «Сулейменов»", 3150000, 35117000, 25917000, 12350000),
    ("1210", "Sugar Trade S.A. (экспорт)", 73123225.28, 569411833.06, 642521298.70, 13759.64),
    ("1210", "ТОО «Вектор-Импорт»", 844144, 0, 0, 844144),
    ("1210", "ТОО «Регион-Опт»", -340100.92, 3992114.80, -13030402.48, 16682416.36),
    ("3310", "ТОО «Сахар-Импорт»", 0, 1150000000, 1230000000, 80000000),
    ("3310", "АО «Зерновая компания»", 501251, 371560943, 384885248.26, 13825556.26),
    ("3310", "ТОО «Логистик-Сервис»", 0, 0, 673332, 673332),
    ("3310", "ТОО «Сервис-Плюс»", 0, 1934000, 1878000, -56000),
    ("3310", "АО «Казтелеком-Сервис»", 0, 30240, 30240, 0),
    ("1330", "Гречка", 0, 107812.49, 107812.49, 0),
    ("1330", "Крупа гречневая", 0, 6788281.24, 5709567.48, 1078713.76),
    ("1330", "Рис", 0, 3142857.15, 3142857.15, 0),
    ("1330", "Сахар 25 кг", 16697369.10, 551665884.11, 511610352.52, 56752900.69),
    ("1330", "Сахар 50 кг", 312145.16, 885046872.70, 881743732.91, 3615284.95),
]

CUSTOMERS = ["ТОО «Продторг Казахстан»", "ТОО «Агро-Маркет»", "ТОО «Green Retail»", "ИП «Сулейменов»",
             "Sugar Trade S.A.", "ТОО «Регион-Опт»", "ТОО «Бидай-Трейд»", "ТОО «Магнум-Опт»", "ИП «Жумабаева»"]
SUPPLIERS = ["ТОО «Сахар-Импорт»", "АО «Зерновая компания»", "ТОО «Логистик-Сервис»", "ТОО «Тара и упаковка»",
             "ТОО «Элеватор-Юг»"]


def _split(total_tenge: float, n: int, rng, sigma=1.35, round_to=None):
    """Разбить сумму на n платежей с естественным (логнормальным) распределением."""
    raw = rng.lognormal(mean=0, sigma=sigma, size=n)
    amounts = raw / raw.sum() * total_tenge
    if round_to:
        amounts = np.maximum(np.round(amounts / round_to) * round_to, round_to)
    else:
        amounts = np.round(amounts, 2)
    amounts[-1] = round(total_tenge - amounts[:-1].sum(), 2)
    if amounts[-1] <= 0:  # подстраховка
        amounts = np.full(n, round(total_tenge / n, 2))
        amounts[-1] = round(total_tenge - amounts[:-1].sum(), 2)
    return amounts


def _dates(n, year, rng):
    start = date(year, 1, 1)
    return sorted(start + timedelta(days=int(d)) for d in rng.integers(0, 365, size=n))


def bank_statement(year: int, flows: dict, rng, extra=None, round_mode=False):
    """flows: тыс. тенге по категориям ОДДС. Возвращает строки выписки в тенге."""
    spec = [
        ("cf_customers", "in", 620, CUSTOMERS, "Оплата за товар по договору поставки № {n}"),
        ("cf_other_in", "in", 25, ["ТОО «Элеватор-Юг»", "ТОО «Сахар-Импорт»"], "Возврат излишне перечисленной суммы, счёт № {n}"),
        ("cf_borrowings", "in", 14, ["АО «Банк-Кредитор»"], "Получение транша по кредитной линии, договор № КЛ-{n}"),
        ("cf_suppliers", "out", 480, SUPPLIERS, "Оплата за товар по счёту-фактуре № {n}"),
        ("cf_salary", "out", 24, ["Сотрудники (зарплатный проект)"], "Перечисление заработной платы, ведомость № {n}"),
        ("cf_interest_paid", "out", 12, ["АО «Банк-Кредитор»"], "Оплата вознаграждения по кредитной линии КЛ-{n}"),
        ("cf_other_out", "out", 260, ["ТОО «Аренда-Центр»", "ТОО «Транс-Логистик»", "ТОО «Охрана-Сервис»",
                                      "ИП «Калиев»", "ТОО «Энерго-Сбыт»"], "Оплата услуг по договору № {n}"),
        ("cf_repayments", "out", 14, ["АО «Банк-Кредитор»"], "Погашение основного долга по кредиту, КЛ-{n}"),
    ]
    rows = []
    for code, direction, n, parties, purpose in spec:
        total = flows.get(code) or 0
        if total <= 0:
            continue
        if round_mode:
            n = max(8, n // 5)
        amounts = _split(total * 1000, n, rng, round_to=1_000_000 if round_mode else None)
        for amt, dt in zip(amounts, _dates(n, year, rng)):
            party = parties[int(rng.integers(0, len(parties)))]
            rows.append([dt, amt if direction == "in" else None, amt if direction == "out" else None,
                         party, purpose.format(n=int(rng.integers(10, 999)))])
    for r in extra or []:
        rows.append(r)
    rows.sort(key=lambda r: r[0])
    return rows


CONTRACTS = [  # (покупатель, договор, доля выручки 2019)
    ("ТОО «Продторг Казахстан»", "Договор поставки № 12", 0.40),
    ("ТОО «Агро-Маркет»", "Договор поставки № 27", 0.25),
    ("Sugar Trade S.A.", "Контракт № ST-03", 0.20),
    ("ИП «Сулейменов»", "Договор поставки № 5", 0.06),
    ("ТОО «Регион-Опт»", "Договор поставки № 8", 0.05),
    ("ТОО «Green Retail»", "Договор поставки № 31", 0.04),
]
REGISTER_TOP = 3  # клиент приложил реестр по трём крупнейшим договорам


def account_cards(rng, year=2019):
    """Карточки 6010 и 1030 за год (тенге), согласованные с ОСВ, и реестр контрактов клиента."""
    osv = {r[0]: r for r in OSV_BASE}
    rev_total = osv["6010"][5]
    cards, register = [], []
    done_left, paid_sum = rev_total, 0.0
    for i, (party, contract, share) in enumerate(CONTRACTS):
        done = round(rev_total * share, 2) if i < len(CONTRACTS) - 1 else round(done_left, 2)
        done_left -= done
        n = 30
        for amt, dt in zip(_split(done, n, rng), _dates(n, year, rng)):
            cards.append(["6010", dt, f"Реализация № {int(rng.integers(100, 9999))}", f"{party}, {contract}", "1210",
                          None, float(amt)])
        paid = round(done * 1.12 * (0.995 if i else 0.99), 2)
        paid_sum += paid
        for amt, dt in zip(_split(paid, n, rng), _dates(n, year, rng)):
            cards.append(["1030", dt, f"Входящее ПП № {int(rng.integers(100, 9999))}", "", f"{party}, {contract}",
                          float(amt), None])
        if i < REGISTER_TOP:
            register.append([party, contract, year, done, paid])
    cards.append(["6010", date(year, 12, 31), "Закрытие периода", "5610", "", float(rev_total), None])
    # прочие поступления на счёт: транши кредита, конвертация, переводы между счетами
    other_in = osv["1030"][4] - paid_sum
    for amt, dt in zip(_split(other_in, 40, rng), _dates(40, year, rng)):
        cards.append(["1030", dt, f"Входящее ПП № {int(rng.integers(100, 9999))}", "", "АО «Банк-Кредитор» / 1020",
                      float(amt), None])
    for amt, dt in zip(_split(osv["1030"][5], 260, rng), _dates(260, year, rng)):
        party = SUPPLIERS[int(rng.integers(0, len(SUPPLIERS)))]
        cards.append(["1030", dt, f"Исходящее ПП № {int(rng.integers(100, 9999))}", party, "", None, float(amt)])
    cards.sort(key=lambda r: (r[0], r[1]))
    return cards, register


# ---------------------------------------------------------------- запись книги
HDR = Font(bold=True, color="FFFFFF")
HFILL = PatternFill("solid", fgColor="1F3A5F")
SECT = PatternFill("solid", fgColor="E8EEF6")


def _header(ws, row, values):
    for j, v in enumerate(values, start=1):
        c = ws.cell(row=row, column=j, value=v)
        c.font, c.fill = HDR, HFILL
        c.alignment = Alignment(wrap_text=True, vertical="center")


def write_workbook(path: Path, app: dict, st: dict, bank=None, osv=None, breakdown=None, note="",
                   cards=None, register=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "Заявка"
    ws["A1"] = "FinGuard Antifraud — заявка на кредит"
    ws["A1"].font = Font(bold=True, size=13)
    if note:
        ws["A2"] = note
        ws["A2"].alignment = Alignment(wrap_text=True)
    _header(ws, 4, ["Параметр", "Значение"])
    for i, (k, label) in enumerate(APPLICATION_FIELDS.items(), start=5):
        ws.cell(row=i, column=1, value=label)
        ws.cell(row=i, column=2, value=app.get(k))
    ws.column_dimensions["A"].width = 70
    ws.column_dimensions["B"].width = 34

    ws = wb.create_sheet("Отчётность")
    years = sorted(st)
    ws["A1"] = "Финансовая отчётность, тыс. тенге. Заполните колонки по годам (2–3 года). Коды не меняйте."
    ws["A1"].font = Font(bold=True)
    _header(ws, 3, ["Код", "Показатель"] + years)
    r, section = 4, None
    for code, (sec, label) in STATEMENT_ITEMS.items():
        if sec != section:
            ws.cell(row=r, column=1, value="")
            c = ws.cell(row=r, column=2, value={"Баланс": "БАЛАНС (на конец года)", "ОПиУ": "ОТЧЁТ О ПРИБЫЛЯХ И УБЫТКАХ",
                                                "ОДДС": "ОТЧЁТ О ДВИЖЕНИИ ДЕНЕЖНЫХ СРЕДСТВ (прямой метод)"}[sec])
            c.font, c.fill = Font(bold=True), SECT
            r += 1
            section = sec
        ws.cell(row=r, column=1, value=code)
        ws.cell(row=r, column=2, value=label)
        for j, y in enumerate(years, start=3):
            ws.cell(row=r, column=j, value=st[y].get(code)).number_format = "#,##0"
        r += 1
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 62
    for j in range(3, 3 + len(years)):
        ws.column_dimensions[chr(64 + j)].width = 16

    ws = wb.create_sheet("Выписка")
    ws["A1"] = "Банковская выписка за последний год, тенге (выгрузка из интернет-банка)"
    ws["A1"].font = Font(bold=True)
    _header(ws, 3, ["Дата", "Приход", "Расход", "Контрагент", "Назначение платежа"])
    for i, row in enumerate(bank or [], start=4):
        for j, v in enumerate(row, start=1):
            c = ws.cell(row=i, column=j, value=v)
            if j in (2, 3):
                c.number_format = "#,##0.00"
            if j == 1:
                c.number_format = "DD.MM.YYYY"
    for col, w in zip("ABCDE", (12, 18, 18, 32, 60)):
        ws.column_dimensions[col].width = w

    ws = wb.create_sheet("ОСВ")
    ws["A1"] = "Оборотно-сальдовая ведомость за последний год, тенге (выгрузка из 1С)"
    ws["A1"].font = Font(bold=True)
    _header(ws, 3, ["Счёт", "Наименование", "Сальдо нач. Дт", "Сальдо нач. Кт", "Оборот Дт", "Оборот Кт",
                    "Сальдо кон. Дт", "Сальдо кон. Кт"])
    for i, row in enumerate(osv or [], start=4):
        for j, v in enumerate(row, start=1):
            c = ws.cell(row=i, column=j, value=v)
            if j >= 3:
                c.number_format = "#,##0.00"
    for col, w in zip("ABCDEFGH", (8, 46, 16, 16, 18, 18, 16, 16)):
        ws.column_dimensions[col].width = w

    ws = wb.create_sheet("Расшифровки")
    ws["A1"] = "ОСВ по контрагентам и номенклатуре (1210 — покупатели, 3310 — поставщики, 1330 — товары), тенге"
    ws["A1"].font = Font(bold=True)
    _header(ws, 3, ["Счёт", "Контрагент / позиция", "Сальдо нач.", "Оборот Дт", "Оборот Кт", "Сальдо кон."])
    for i, row in enumerate(breakdown or [], start=4):
        for j, v in enumerate(row, start=1):
            c = ws.cell(row=i, column=j, value=v)
            if j >= 3:
                c.number_format = "#,##0.00"
    for col, w in zip("ABCDEF", (8, 36, 16, 18, 18, 16)):
        ws.column_dimensions[col].width = w

    ws = wb.create_sheet("Карточки счетов")
    ws["A1"] = "Карточки счетов за последний год, тенге (выгрузка из 1С): 1030 — банковский счёт, 6010 — доход"
    ws["A1"].font = Font(bold=True)
    _header(ws, 3, ["Счёт", "Дата", "Документ", "Аналитика Дт", "Аналитика Кт", "Дебет", "Кредит"])
    for i, row in enumerate(cards or [], start=4):
        for j, v in enumerate(row, start=1):
            c = ws.cell(row=i, column=j, value=v)
            if j >= 6:
                c.number_format = "#,##0.00"
            if j == 2:
                c.number_format = "DD.MM.YYYY"
    for col, w in zip("ABCDEFG", (8, 12, 26, 42, 42, 18, 18)):
        ws.column_dimensions[col].width = w

    ws = wb.create_sheet("Реестр контрактов")
    ws["A1"] = "Реестр контрактов клиента, тенге: выполнено (без НДС) и оплачено (с НДС) по годам"
    ws["A1"].font = Font(bold=True)
    _header(ws, 3, ["Контрагент", "Договор", "Год", "Выполнено (без НДС)", "Оплачено (с НДС)"])
    for i, row in enumerate(register or [], start=4):
        for j, v in enumerate(row, start=1):
            c = ws.cell(row=i, column=j, value=v)
            if j >= 4:
                c.number_format = "#,##0.00"
    for col, w in zip("ABCDE", (32, 26, 8, 20, 20)):
        ws.column_dimensions[col].width = w
    wb.save(path)


def _add(st, year, **delta):
    for k, v in delta.items():
        st[year][k] = (st[year].get(k) or 0) + v


def _osv_patch(osv, acc, **delta):
    out = []
    idx = {"sd_b": 2, "sk_b": 3, "td": 4, "tk": 5, "sd_e": 6, "sk_e": 7}
    for row in osv:
        row = list(row)
        if row[0] == acc:
            for k, v in delta.items():
                row[idx[k]] += v
        out.append(tuple(row))
    return out


def build_cases():
    rng = np.random.default_rng(2026)
    decl = 1418516
    base_bank = bank_statement(2019, BASE[2019], rng)
    cards, register = account_cards(np.random.default_rng(11))
    cases = []

    app = dict(company="ТОО «Демо-1» (честная компания)", purpose="ПОС", requested=90000, term_months=12,
               decl_revenue=decl)
    cases.append(("1_honest", app, copy.deepcopy(BASE), base_bank, OSV_BASE, BREAKDOWN_BASE,
                  "Отчётность, ОСВ и выписка согласованы. Ожидается: продолжать."))

    app = dict(app, company="ТОО «Демо-2» (запрос выше потребности)", requested=180000)
    cases.append(("2_request_above_need", app, copy.deepcopy(BASE), base_bank, OSV_BASE, BREAKDOWN_BASE,
                  "Та же честная отчётность, но запрошено 180 млн при расчётной ПОС ≈ 94 млн. "
                  "Ожидается: дополнительная проверка."))

    st = copy.deepcopy(BASE)
    x = round(st[2019]["revenue"] * 0.5)
    _add(st, 2019, revenue=x, gross_profit=x, profit_before_tax=x, net_profit=x, receivables=x,
         current_assets=x, total_assets=x, retained_earnings=x, equity=x)
    app = dict(company="ТОО «Демо-3» (завышенная выручка)", purpose="ПОС", requested=300000, term_months=12,
               decl_revenue=decl)
    fake_register = [list(r) for r in register]
    fake_register[0][3] = round(fake_register[0][3] * 1.5, 2)
    fake_register.append(["ТОО «Альфа-Трейд»", "Договор поставки № 99", 2019, 300_000_000.00, 336_000_000.00])
    cases.append(("3_inflated_revenue", app, st, base_bank, OSV_BASE, BREAKDOWN_BASE,
                  "Выручка 2019 г. завышена на 50 %, фиктивные продажи записаны в дебиторку; в реестр контрактов "
                  "добавлен несуществующий договор. Баланс сходится, ОДДС не тронут. Ожидается: остановить.",
                  fake_register))

    st = copy.deepcopy(BASE)
    h = 100000
    _add(st, 2019, bank_loans_st=-h, current_liabilities=-h, total_liabilities=-h, retained_earnings=h, equity=h)
    app = dict(company="ТОО «Демо-4» (скрытый займ)", purpose="ПОС", requested=90000, term_months=12,
               decl_revenue=decl)
    cases.append(("4_hidden_loan", app, st, base_bank, OSV_BASE, BREAKDOWN_BASE,
                  "Банковский займ 100 млн убран из обязательств и «спрятан» в нераспределённую прибыль. "
                  "Баланс сходится. Ожидается: остановить."))

    st = copy.deepcopy(BASE)
    loan, rev_add = 150000, round(150000 / 1.12)
    _add(st, 2019, revenue=rev_add, gross_profit=rev_add, profit_before_tax=rev_add, net_profit=rev_add,
         retained_earnings=rev_add, equity=rev_add, advances_paid=loan, current_assets=loan, total_assets=loan,
         tax_liab=loan - rev_add, current_liabilities=loan - rev_add, total_liabilities=loan - rev_add,
         cf_customers=loan, cf_suppliers=loan)
    extra = [[date(2019, 9, 17), 150_000_000.00, None, "ТОО «МФО Жылдам Қаржы»",
              "Выдача микрокредита по договору № МК-1709"],
             [date(2019, 9, 18), None, 150_000_000.00, "ТОО «Сахар-Импорт»",
              "Предоплата за товар по договору № П-44"]]
    bank5 = sorted(base_bank + extra, key=lambda r: r[0])
    osv5 = _osv_patch(OSV_BASE, "3000", tk=loan * 1000, sk_e=loan * 1000)
    osv5 = _osv_patch(osv5, "3050", tk=loan * 1000, sk_e=loan * 1000)
    osv5 = _osv_patch(osv5, "1600", td=loan * 1000, sd_e=loan * 1000)
    app = dict(company="ТОО «Демо-5» (займ МФО под видом выручки)", purpose="ПОС", requested=150000,
               term_months=12, decl_revenue=decl)
    cases.append(("5_mfo_loan_as_revenue", app, st, bank5, osv5, BREAKDOWN_BASE,
                  "Займ МФО 150 млн показан в отчётности как выручка от покупателей. Выписка и ОСВ показывают "
                  "займ. Ожидается: остановить."))

    drawn = {
        2018: dict(cash=30000, receivables=100000, inventory=80000, advances_paid=0, tax_assets=0,
                   other_current_assets=0, current_assets=210000, ppe=90000, noncurrent_assets=90000,
                   total_assets=300000, bank_loans_st=100000, other_fin_liab_st=0, tax_liab=0,
                   other_current_liab=0, payables=50000, advances_received=0, current_liabilities=150000,
                   long_term_debt=0, total_liabilities=150000, share_capital=50000, retained_earnings=100000,
                   equity=150000, revenue=500000, cogs=400000, gross_profit=100000, selling_exp=20000,
                   admin_exp=50000, depreciation=0, finance_exp=10000, other_income=0, other_exp=0,
                   profit_before_tax=20000, income_tax=4000, net_profit=16000, cf_customers=540000,
                   cf_other_in=0, cf_suppliers=440000, cf_salary=30000, cf_interest_paid=10000,
                   cf_income_tax=4000, cf_other_out=46000, cf_operating=10000, cf_investing=0,
                   cf_borrowings=50000, cf_repayments=50000, cf_dividends=0, cf_financing=0,
                   cash_begin=20000, cash_end=30000),
        2019: dict(cash=92000, receivables=120000, inventory=100000, advances_paid=0, tax_assets=0,
                   other_current_assets=0, current_assets=312000, ppe=90000, noncurrent_assets=90000,
                   total_assets=402000, bank_loans_st=100000, other_fin_liab_st=0, tax_liab=0,
                   other_current_liab=0, payables=60000, advances_received=0, current_liabilities=160000,
                   long_term_debt=0, total_liabilities=160000, share_capital=50000, retained_earnings=192000,
                   equity=242000, revenue=650000, cogs=455000, gross_profit=195000, selling_exp=20000,
                   admin_exp=50000, depreciation=0, finance_exp=10000, other_income=0, other_exp=0,
                   profit_before_tax=115000, income_tax=23000, net_profit=92000, cf_customers=708000,
                   cf_other_in=0, cf_suppliers=519600, cf_salary=30000, cf_interest_paid=10000,
                   cf_income_tax=23000, cf_other_out=63400, cf_operating=62000, cf_investing=0,
                   cf_borrowings=50000, cf_repayments=50000, cf_dividends=0, cf_financing=0,
                   cash_begin=30000, cash_end=92000),
    }
    flows6 = dict(drawn[2019], cf_customers=420000, cf_suppliers=300000, cf_other_out=40000)
    bank6 = bank_statement(2019, flows6, np.random.default_rng(7), round_mode=True)
    app = dict(company="ТОО «Демо-6» («нарисованная» отчётность)", purpose="ПОС", requested=200000,
               term_months=12, decl_revenue=430000)
    cases.append(("6_drawn_statements", app, drawn, bank6, None, None,
                  "Цифры составлены вручную: круглые суммы, расходы скопированы из прошлого года, ОСВ не дана, "
                  "в выписке денег от покупателей намного меньше выручки. Ожидается: остановить."))
    return cases


def main():
    cards, register = account_cards(np.random.default_rng(11))
    for case in build_cases():
        name, app, st, bank, osv, br, note = case[:7]
        reg = case[7] if len(case) > 7 else (register if osv is not None else None)
        crd = cards if osv is not None else None
        write_workbook(OUT / f"FinGuard_demo_{name}.xlsx", app, st, bank, osv, br, note, crd, reg)
    empty = {2023: {}, 2024: {}, 2025: {}}
    write_workbook(OUT / "FinGuard_template.xlsx",
                   {"company": "", "purpose": "ПОС", "requested": None, "term_months": None, "decl_revenue": None},
                   empty, note="Обязательно: «Заявка» и «Отчётность». Выписка, ОСВ и расшифровки — "
                               "чем больше данных, тем больше проверок сработает.")
    print("Готово:", sorted(p.name for p in OUT.glob("*.xlsx")))


if __name__ == "__main__":
    main()

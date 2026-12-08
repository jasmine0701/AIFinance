"""Автотесты FinGuard Antifraud: движок, ПОС и API.  Запуск: pytest antifraud/tests -q"""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from antifraud import InputError, analyze, load_workbook
from antifraud.api import app

DEMO = Path(__file__).resolve().parents[1] / "demo"
client = TestClient(app)


def run(n: int) -> dict:
    path = sorted(DEMO.glob("FinGuard_demo_*.xlsx"))[n - 1]
    return analyze(load_workbook(path.read_bytes()))


def status(r: dict, cid: str) -> str:
    return next(c["status"] for c in r["checks"] + [r["pos_check"]] if c["id"] == cid)


def test_27_checks():
    assert run(1)["checks_total"] == 27


def test_honest_company_proceeds():
    r = run(1)
    assert r["verdict"] == "proceed" and r["risk_score"] < 25
    assert r["counts"]["FAIL"] == 0
    for cid in ("A1", "A2", "A3", "A7", "B1", "B2", "B3", "B4", "B5", "B6", "B8", "B9", "C1", "C3", "C4", "E1"):
        assert status(r, cid) == "PASS", cid


def test_pos_matches_lecture_example():
    w = run(1)["working_capital"]          # эталонный расчёт: ≈ 93 674 тыс. тенге, цикл 28,1 дня
    assert w["financial_cycle"] == pytest.approx(28.1, abs=0.1)
    assert w["need"] == pytest.approx(93674, abs=20)


def test_reference_cross_checks_reproduced():
    r = run(1)
    assert status(r, "A8") == "WARN"        # себестоимость ↔ платежи: ≈11 %, нужно пояснение клиента
    assert status(r, "A6") == "WARN"        # 3050 уменьшился без движения денег
    assert status(r, "B7") == "WARN"        # ДЗ без движения, переплата поставщику


def test_overstated_request_goes_to_review():
    r = run(2)
    assert r["verdict"] == "review" and status(r, "F1") == "FAIL"
    assert r["limit"]["value"] <= r["working_capital"]["need"] + 1


def test_inflated_revenue_stopped():
    r = run(3)
    assert r["verdict"] == "stop" and r["limit"]["value"] == 0
    for cid in ("B2", "B6", "B9", "C1", "C4", "D1"):
        assert status(r, cid) == "FAIL", cid
    b9 = next(c for c in r["checks"] if c["id"] == "B9")
    assert any("Альфа-Трейд" in d and "фиктивным" in d for d in b9["details"])


def test_hidden_loan_stopped():
    r = run(4)
    assert r["verdict"] == "stop"
    assert status(r, "A6") == "FAIL" and status(r, "B5") == "FAIL"


def test_mfo_loan_as_revenue_stopped():
    r = run(5)
    assert r["verdict"] == "stop"
    assert status(r, "C3") == "FAIL" and status(r, "B5") == "FAIL"


def test_drawn_statements_stopped():
    r = run(6)
    assert r["verdict"] == "stop"
    assert status(r, "E1") == "FAIL" and status(r, "E2") == "FAIL"
    assert "ОСВ (оборотно-сальдовая ведомость)" in r["missing_documents"]


def test_bad_file_gives_clear_error():
    with pytest.raises(InputError):
        load_workbook(b"not an excel file")


def test_api_demo_and_upload():
    assert len(client.get("/antifraud/api/demo").json()) == 6
    assert client.get("/antifraud/api/demo/3").json()["verdict"] == "stop"
    path = sorted(DEMO.glob("FinGuard_demo_*.xlsx"))[0]
    res = client.post("/antifraud/api/analyze", files={"file": (path.name, path.read_bytes())})
    assert res.status_code == 200 and res.json()["verdict"] == "proceed"


def test_api_rejects_wrong_format():
    res = client.post("/antifraud/api/analyze", files={"file": ("a.txt", b"hello")})
    assert res.status_code == 400


def test_page_and_template():
    assert "FinGuard" in client.get("/").text                      # отдельный запуск модуля
    r = client.get("/antifraud", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "/#analysis"
    assert client.get("/antifraud/api/template").status_code == 200


def test_complex_stop_skips_credit_scoring():
    r = client.get("/antifraud/api/demo/3/complex").json()["companies"][0]
    assert r["step1"]["verdict"] == "stop"
    assert r["step2"]["skipped"] is True
    assert r["decision"]["status"] == "stop" and r["decision"]["limit_tenge"] == 0


def test_complex_honest_without_ml_uses_pos_limit():
    r = client.get("/antifraud/api/demo/1/complex").json()["companies"][0]   # модуль отдельно: ML не подключён
    assert r["step1"]["verdict"] == "proceed"
    assert r["step2"]["available"] is False
    assert r["decision"]["limit_tenge"] == 90_000_000


def test_final_decision_takes_minimum_limit():
    from antifraud.express import final_decision
    af = run(1)
    dc = final_decision(af, {"available": True, "result": {"recommended_credit_limit": 40_000_000, "risk_level": "LOW"}})
    assert dc["status"] == "proceed" and dc["limit_tenge"] == 40_000_000
    dc = final_decision(af, {"available": True, "result": {"recommended_credit_limit": 80_000_000, "risk_level": "HIGH"}})
    assert dc["status"] == "review"


def test_express_workbook_matches_existing_format():
    import io as _io
    import pandas as pd
    from antifraud.express import EXPRESS_COLUMNS, build_express_workbook
    d = load_workbook(sorted(DEMO.glob("FinGuard_demo_*.xlsx"))[0].read_bytes())
    df = pd.read_excel(_io.BytesIO(build_express_workbook(d)), header=1)
    assert list(df.columns) == EXPRESS_COLUMNS and list(df["Год"]) == [2018, 2019]



# ---------------------------------------------------------------- приём всех форматов экспресс-анализа
import io as _io
import openpyxl as _ox


def _simple_xlsx(sheets):
    wb = _ox.Workbook(); wb.remove(wb.active)
    cols = ["Год", "Выручка", "EBITDA / операционная прибыль", "Чистая прибыль", "Долг", "Деньги",
            "Краткосрочные активы", "Краткосрочные обязательства", "Дебиторская задолженность",
            "Кредиторская задолженность", "Капитал", "Активы всего"]
    for name, rows in sheets:
        ws = wb.create_sheet(name); ws.append([f"{name} — (тыс. тенге)"]); ws.append(cols)
        for r in rows:
            ws.append(r)
    b = _io.BytesIO(); wb.save(b); return b.getvalue()


def _post(files, **form):
    return client.post("/antifraud/api/complex", files=[("files", f) for f in files], data=form)


def test_simple_excel_many_companies():
    rows = [[2018, 759860, 4380, -7828, 166814, 4269, 195458, 189802, 145437, 781, 5725, 195527],
            [2019, 1418516, 23753, 8086, 125638, 14525, 235840, 222097, 148315, 96182, 13812, 235909]]
    r = _post([("s.xlsx", _simple_xlsx([("ТОО Альфа 2018-2019", rows), ("ТОО Бета 2018-2019", rows)]))],
              requested_limit="60000000")
    j = r.json()
    assert r.status_code == 200 and j["input_type"] == "excel" and j["count"] == 2
    a = j["companies"][0]["step1"]
    assert a["company"] == "ТОО Альфа" and a["verdict"] == "review"          # неполный пакет -> не «стоп»
    assert "банковская выписка" in a["missing_documents"]


def test_csv_quarterly_is_aggregated_to_years():
    import pandas as pd
    q = pd.DataFrame({"company_id": ["X"] * 8, "period": pd.date_range("2023-03-31", periods=8, freq="QE"),
                      "revenue": [100] * 8, "net_profit": [10] * 8, "cash": list(range(1, 9)),
                      "assets": [1000] * 8, "equity": [400] * 8})
    j = _post([("q.csv", q.to_csv(index=False).encode())]).json()
    a = j["companies"][0]["step1"]
    assert a["years"] == [2023, 2024]


def test_csv_advanced_runs_three_form_checks():
    import pandas as pd
    row = dict(company_id="CLEAN", revenue=700000, cogs=470000, ebitda=160000, net_profit=55000, cash=92750,
               receivables=95400, inventory=73500, current_assets=261650, assets=855760, payables=45760,
               short_term_debt=79500, long_term_debt=185500, current_liabilities=125260, total_liabilities=310760,
               equity=545000, retained_earnings=265000, cash_from_customers=694600, payments_to_suppliers=471740,
               operating_cash_flow=57750, investing_cash_flow=-30000, financing_cash_flow=5000, dividends=10000,
               new_borrowings=30000, debt_repayments=25000, fx_effect=0)
    df = pd.DataFrame([dict(row, period="2023-12-31"), dict(row, period="2024-12-31", cash=125500)])
    a = _post([("t.csv", df.to_csv(index=False).encode())]).json()["companies"][0]["step1"]
    st = {c["id"]: c["status"] for c in a["checks"]}
    assert st["A1"] != "SKIP" and st["A2"] != "SKIP" and st["A3"] != "SKIP"


def test_bad_inputs_have_clear_errors():
    assert _post([("bad.csv", b"wrong_col\n1\n")]).status_code == 400
    assert _post([("a.txt", b"hello")]).status_code == 400
    assert _post([("a.xlsx", _simple_xlsx([("A", [])])), ("b.xlsx", b"x")]).status_code == 400


def test_missing_documents_do_not_stop_application():
    a = _post([("s.xlsx", _simple_xlsx([("ТОО Гамма 2019-2020", [[2019, 1000, 200, 100, 100, 50, 500, 300, 200, 100,
                                                                    600, 900]])]))]).json()["companies"][0]["step1"]
    assert a["verdict"] == "review" and a["risk_score"] < 25 and a["completeness"] < 50

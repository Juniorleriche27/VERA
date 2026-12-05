"""End-to-end tests for VERA V1: ingestion, Google Sheets, Overview, Studio, Knowlia, and KORYXA Identity."""
from __future__ import annotations

from io import BytesIO
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pandas as pd
import pytest

from agent.knowlia_planner import KnowliaClient, KnowliaNarrator, KnowliaPlanner
from backend.app import create_app
from backend.config import AppSettings
from backend.ingestion import (
    RemoteSourceError,
    extract_google_sheet_export_url,
    fetch_google_sheet,
    parse_tabular_upload,
)


def _make_client(**kwargs) -> TestClient:
    settings = AppSettings(database_path=":memory:", **kwargs)
    return TestClient(create_app(settings=settings))


def test_parse_french_csv_with_semicolon_decimals_currency_and_fr_dates():
    raw = (
        "date_vente;canal;ventes_fcfa;panier_eur\n"
        "01/09/2026;WhatsApp;15 000 FCFA;22,50 €\n"
        "02/09/2026;TikTok;28 500 FCFA;31,75 €\n"
        "03/09/2026;WhatsApp;19 000 FCFA;25,00 €\n"
    ).encode("utf-8")
    ingested = parse_tabular_upload("ventes_fr.csv", raw)
    assert ingested.source_type == "csv"
    assert pd.api.types.is_datetime64_any_dtype(ingested.frame["date_vente"])
    assert ingested.frame["ventes_fcfa"].tolist() == [15000.0, 28500.0, 19000.0]
    assert ingested.frame["panier_eur"].tolist() == [22.5, 31.75, 25.0]


def test_upload_excel_xlsx_file():
    df = pd.DataFrame(
        {
            "date": ["2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"],
            "canal": ["WhatsApp", "TikTok", "WhatsApp", "TikTok"],
            "ventes": [12000, 18500, 14000, 21000],
        }
    )
    buf = BytesIO()
    df.to_excel(buf, index=False, engine="openpyxl")

    client = _make_client()
    res = client.post(
        "/datasets",
        files={
            "file": (
                "mes_ventes.xlsx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert res.status_code == 201
    payload = res.json()
    assert payload["filename"] == "mes_ventes.xlsx"
    assert payload["profile"]["row_count"] == 4
    roles = {c["name"]: c["role"] for c in payload["profile"]["columns"]}
    assert roles == {"date": "time", "canal": "dimension", "ventes": "measure"}


def test_google_sheets_url_validation_and_ssrf_protection():
    sheet_id, export = extract_google_sheet_export_url(
        "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/edit#gid=42"
    )
    assert sheet_id == "1AbCdEfGhIjKlMnOpQrStUvWxYz"
    assert export == "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/export?format=csv&gid=42"

    with pytest.raises(RemoteSourceError):
        extract_google_sheet_export_url("http://169.254.169.254/latest/meta-data/")


def test_google_sheets_fetch_rejects_private_html_and_accepts_csv():
    class FakeHttp:
        def __init__(self, status_code, content, content_type):
            self._resp = SimpleNamespace(
                status_code=status_code,
                content=content,
                headers={"content-type": content_type},
            )

        def get(self, url, **kwargs):
            return self._resp

    private_http = FakeHttp(200, b"<!DOCTYPE html><html>Sign in</html>", "text/html")
    with pytest.raises(RemoteSourceError):
        fetch_google_sheet(
            "https://docs.google.com/spreadsheets/d/abc123456789/edit",
            max_bytes=1024 * 1024,
            http_client=private_http,
        )

    csv_http = FakeHttp(200, b"date,canal,ventes\n2026-09-01,TikTok,120\n2026-09-02,WhatsApp,150\n", "text/csv")
    ingested = fetch_google_sheet(
        "https://docs.google.com/spreadsheets/d/abc123456789/edit",
        max_bytes=1024 * 1024,
        http_client=csv_http,
    )
    assert ingested.source_type == "google_sheets"
    assert len(ingested.frame) == 2


def test_demo_load_and_automatic_overview_with_forecast():
    client = _make_client()
    loaded = client.post("/v1/demos/whatsapp_tiktok/load")
    assert loaded.status_code == 201
    did = loaded.json()["dataset_id"]

    ov = client.get(f"/v1/datasets/{did}/overview")
    assert ov.status_code == 200
    data = ov.json()
    assert data["selected"]["metric_column"] == "ventes_fcfa"
    assert data["selected"]["time_column"] == "date"
    assert data["selected"]["group_column"] == "canal"
    assert data["quality"]["score"] >= 50
    assert data["timeseries"]["forecast_meta"] is not None
    assert data["timeseries"]["forecast_meta"]["horizon"] == 7
    assert data["breakdown"]["items"][0]["group"] in {"WhatsApp", "TikTok", "Boutique"}
    assert len(data["suggested_questions"]) >= 2
    assert len(data["preview"]["rows"]) > 0


def test_studio_direct_runs_across_analytical_families():
    client = _make_client()
    did = client.post("/v1/demos/whatsapp_tiktok/load").json()["dataset_id"]

    cat = client.get("/v1/studio/catalog")
    assert cat.status_code == 200
    assert cat.json()["total_engine_tools"] == 102

    runs = [
        ("descriptive_statistics", {"value_column": "ventes_fcfa"}, {}),
        ("linear_trend", {"time_column": "date", "value_column": "ventes_fcfa", "aggregation": "sum"}, {}),
        ("automatic_forecast_with_intervals", {"time_column": "date", "value_column": "ventes_fcfa", "aggregation": "sum"}, {"horizon": 7}),
        ("one_way_anova", {"grouping_column": "canal", "value_column": "ventes_fcfa"}, {}),
        ("ordinary_least_squares_inference", {"target_column": "ventes_fcfa", "feature_columns": ["commandes", "budget_pub_fcfa"]}, {}),
        ("bayesian_structural_causal_impact", {"time_column": "date", "value_column": "ventes_fcfa", "intervention_date": "2026-10-06", "aggregation": "sum"}, {}),
    ]
    for tool, bindings, params in runs:
        res = client.post(
            f"/v1/datasets/{did}/studio/run",
            json={"tool": tool, "bindings": bindings, "parameters": params},
        )
        assert res.status_code == 200, f"{tool} failed: {res.text}"
        body = res.json()
        assert body["verification_status"] == "verified"
        assert len(body["trace_hash"]) == 64
        assert body["headline_fr"]
        if tool == "linear_trend":
            # Verify both real observed AND fitted series are present!
            assert "observed" in body["chart"]["data"][0]
            assert "fitted" in body["chart"]["data"][0]


def test_knowlia_planner_and_narrator_preserve_zero_raw_data_privacy():
    captured_payloads = []

    class FakeKnowliaHttp:
        def post(self, url, json=None, headers=None, timeout=None):
            captured_payloads.append((url, json, headers))
            stage = (json or {}).get("metadata", {}).get("stage")
            if stage == "planning":
                content = (
                    '{"assistant_content": "Plan prêt", "tool_calls": ['
                    '{"call_id": "k1", "tool": "one_way_anova", "objective": "Comparer canaux", '
                    '"reason": "3 canaux indépendants", "parameters": {}, '
                    '"bindings": {"grouping_column": "canal", "value_column": "ventes_fcfa"}}]}'
                )
            else:
                content = (
                    '{"headline_fr": "Différence confirmée entre canaux", '
                    '"summary_fr": "Vos canaux performent différemment.", '
                    '"findings_fr": ["TikTok et WhatsApp présentent des moyennes distinctes."], '
                    '"actions_fr": ["Allouez plus de budget au meilleur canal."], '
                    '"caveats_fr": []}'
                )
            return SimpleNamespace(
                raise_for_status=lambda: None,
                json=lambda: {"data": {"content": content, "provider": "groq", "model": "llama-3.3", "usage": {"total_tokens": 100}}},
            )

    k_client = KnowliaClient(base_url="https://knowlia.koryxa.fr", api_key="test-key", http_client=FakeKnowliaHttp())
    planner = KnowliaPlanner(client=k_client)
    plan = planner.plan(
        "Y a-t-il un écart entre les canaux ?",
        dataset_context={
            "row_count": 180,
            "column_count": 2,
            "columns": [
                {"name": "canal", "dtype": "object", "role": "dimension", "unique_count": 3},
                {"name": "ventes_fcfa", "dtype": "float64", "role": "measure", "unique_count": 90},
            ],
        },
        tool_catalog=[
            {"name": "one_way_anova", "description": "Compare group means", "category": "statistics"}
        ],
    )
    assert len(plan.traces) == 1
    assert plan.traces[0].tool == "one_way_anova"
    assert captured_payloads[0][1]["web_access"] == "off"
    assert captured_payloads[0][2]["X-Knowlia-Api-Key"] == "test-key"

    narrator = KnowliaNarrator(client=k_client)
    narration = narrator.narrate(
        question="Y a-t-il un écart ?",
        brief_dict={"headline": "Significant differences", "findings": ["p < 0.05"], "caveats": [], "next_action": "Act", "tools_used": ["one_way_anova"]},
    )
    assert narration["headline_fr"] == "Différence confirmée entre canaux"
    assert narration["narrator"] == "knowlia:groq"


def test_koryxa_identity_hybrid_mode_allows_demo_and_protects_personal_upload():
    client = _make_client(auth_mode="hybrid")

    # Demo load works freely without login
    demo_res = client.post("/v1/demos/whatsapp_tiktok/load")
    assert demo_res.status_code == 201

    # Personal upload requires KORYXA Identity JWT
    upload_res = client.post(
        "/datasets",
        files={"file": ("perso.csv", b"a,b\n1,2\n", "text/csv")},
    )
    assert upload_res.status_code == 401


def test_excel_with_banner_title_rows_and_duplicate_columns():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Ventes PME"
    ws.append(["RAPPORT MENSUEL DES VENTES - PME"])
    ws.append([])
    ws.append(["Période", "Canal", "Montant", "Montant", None])
    ws.append(["01/09/2026", "WhatsApp", "15 000 FCFA", "(1 500 FCFA)", None])
    ws.append(["02/09/2026", "TikTok", "1.250.000", "250 000 FCFA", None])
    ws.append(["03/09/2026", "Boutique", "45 500 FCFA", "12 000 FCFA", None])

    buf = BytesIO()
    wb.save(buf)

    ingested = parse_tabular_upload("rapport_sale.xlsx", buf.getvalue())
    assert ingested.source_type == "xlsx"
    assert list(ingested.frame.columns) == ["Période", "Canal", "Montant", "Montant.1"]
    assert pd.api.types.is_datetime64_any_dtype(ingested.frame["Période"])
    assert ingested.frame["Montant"].tolist() == [15000.0, 1250000.0, 45500.0]
    assert ingested.frame["Montant.1"].tolist() == [-1500.0, 250000.0, 12000.0]
    assert any("En-tête détecté" in w for w in ingested.warnings)


def test_content_based_date_detection_with_french_months_and_generic_column_name():
    raw = (
        "Col_A;Boutique;Recette\n"
        "15 janv. 2026;Nord;12 500 FCFA\n"
        "03 février 2026;Sud;18 000 FCFA\n"
        "12 août 2026;Nord;22 400 FCFA\n"
    ).encode("utf-8")
    ingested = parse_tabular_upload("dates_fr.csv", raw)
    assert pd.api.types.is_datetime64_any_dtype(ingested.frame["Col_A"])
    assert ingested.frame["Recette"].tolist() == [12500.0, 18000.0, 22400.0]


def test_studio_handles_missing_cells_gracefully_with_transparent_note():
    client = _make_client()
    raw = (
        "date;canal;ventes\n"
        "2026-09-01;WhatsApp;100\n"
        "2026-09-02;WhatsApp;\n"
        "2026-09-03;TikTok;140\n"
        "2026-09-04;TikTok;180\n"
        "2026-09-05;WhatsApp;210\n"
    ).encode("utf-8")
    up = client.post("/datasets", files={"file": ("trous.csv", raw, "text/csv")})
    assert up.status_code == 201
    did = up.json()["dataset_id"]

    res = client.post(
        f"/v1/datasets/{did}/studio/run",
        json={
            "tool": "linear_trend",
            "bindings": {"time_column": "date", "value_column": "ventes", "aggregation": "sum"},
            "parameters": {},
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["verification_status"] == "verified"
    assert any("1 ligne(s) incomplète(s)" in line for line in body["findings_fr"])


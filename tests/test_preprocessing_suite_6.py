from __future__ import annotations

from fastapi.testclient import TestClient
import numpy as np
import pandas as pd
import pytest

from agent.preprocessing_agent import PreprocessingAgent
from agent.preprocessing_advanced import benchmark_imputation_methods, reconcile_sources
from agent.preprocessing_revenue import (
    compute_granularity_summary,
    diagnose_granularity,
    evaluate_coherence_rule,
)
from backend.app import create_app
from backend.config import AppSettings


def _make_client() -> TestClient:
    settings = AppSettings(
        database_path=":memory:",
        planner_provider="local",
    )
    return TestClient(create_app(settings=settings))


# =============================================================================
# TEST D'ACCEPTATION 1 : GRANULARITÉ D'UNE LIGNE
# =============================================================================

def test_acceptance_1_granularity_repeated_invoice_total_and_same_price_items():
    # Case A: 60 000 F CFA invoice across 3 lines with 3 different items and repeated total
    df_rep = pd.DataFrame(
        {
            "ID_Facture": ["FAC-001", "FAC-001", "FAC-001"],
            "Article": ["Clavier", "Souris", "Écran"],
            "Total_Facture_FCFA": [60000.0, 60000.0, 60000.0],
        }
    )
    profile = {
        "columns": [
            {"name": "ID_Facture", "role": "dimension", "unique_count": 1},
            {"name": "Article", "role": "dimension", "unique_count": 3},
            {"name": "Total_Facture_FCFA", "role": "measure", "unique_count": 1},
        ]
    }
    diag = diagnose_granularity(df_rep, profile)
    assert diag["proposed_granularity"] == "invoice_line"
    assert len(diag["questions"]) == 1
    assert "Total_Facture_FCFA" in diag["questions"][0]["question_fr"]

    # Confirm invoice_total -> 60 000 F CFA, explains 180 000 raw sum, keeps all 3 articles
    summary = compute_granularity_summary(
        df_rep,
        granularity="invoice_line",
        amount_column="Total_Facture_FCFA",
        amount_scope="invoice_total",
        document_key="ID_Facture",
        unit="F CFA",
    )
    assert summary["validated_total"] == pytest.approx(60000.0)
    assert summary["raw_sum"] == pytest.approx(180000.0)
    assert summary["overcount_delta"] == pytest.approx(120000.0)
    assert summary["row_count"] == 3
    assert summary["invoice_count"] == 1
    assert summary["has_conflicts"] is False
    assert "60 000 F CFA" in summary["explanation_fr"]
    assert "180 000 F CFA" in summary["explanation_fr"]

    # Case B: Conflicting totals within the same invoice -> explicit conflict flagged
    df_conflict = df_rep.copy()
    df_conflict.loc[2, "Total_Facture_FCFA"] = 65000.0
    conflict_summary = compute_granularity_summary(
        df_conflict,
        granularity="invoice_line",
        amount_column="Total_Facture_FCFA",
        amount_scope="invoice_total",
        document_key="ID_Facture",
        unit="F CFA",
    )
    assert conflict_summary["has_conflicts"] is True
    assert conflict_summary["conflicts"][0]["document_id"] == "FAC-001"

    # Case C: 3 articles genuinely having the same unit/line price (20 000 each) -> all 3 count = 60 000
    df_same_price = pd.DataFrame(
        {
            "ID_Facture": ["FAC-002", "FAC-002", "FAC-002"],
            "Article": ["T-shirt S", "T-shirt M", "T-shirt L"],
            "Montant_Article_FCFA": [20000.0, 20000.0, 20000.0],
        }
    )
    line_summary = compute_granularity_summary(
        df_same_price,
        granularity="invoice_line",
        amount_column="Montant_Article_FCFA",
        amount_scope="line_item",
        document_key="ID_Facture",
        unit="F CFA",
    )
    assert line_summary["validated_total"] == pytest.approx(60000.0)
    assert line_summary["overcount_delta"] == pytest.approx(0.0)
    assert line_summary["row_count"] == 3


# =============================================================================
# TEST D'ACCEPTATION 2 : COHÉRENCE ENTRE COLONNES & RECONSTRUCTION PAR FORMULE
# =============================================================================

def test_acceptance_2_cross_column_coherence_and_formula_reconstruction():
    df = pd.DataFrame(
        {
            "Quantite": [3.0, 3.0, 3.0, np.nan],
            "Prix_Unitaire": [10000.0, 10000.0, 10000.0, 10000.0],
            "Remise": [2000.0, 2000.0, 2000.0, 2000.0],
            "Montant_Net": [28000.0, 30000.0, np.nan, np.nan],
        }
    )
    original = df.copy(deep=True)
    rule = {
        "qty_col": "Quantite",
        "unit_price_col": "Prix_Unitaire",
        "discount_col": "Remise",
        "discount_unit": "amount",
        "net_col": "Montant_Net",
        "tolerance": 0.01,
        "unit": "F CFA",
    }
    res = evaluate_coherence_rule(df, rule)

    assert res["consistent_count"] == 1
    assert res["inconsistency_count"] == 1
    assert res["inconsistencies"][0]["row_index"] == 1
    assert res["inconsistencies"][0]["observed"] == pytest.approx(30000.0)
    assert res["inconsistencies"][0]["expected"] == pytest.approx(28000.0)
    assert res["inconsistencies"][0]["delta"] == pytest.approx(2000.0)

    assert res["reconstruction_count"] == 1
    assert res["reconstructions"][0]["row_index"] == 2
    assert res["reconstructions"][0]["target_column"] == "Montant_Net"
    assert res["reconstructions"][0]["proposed_value"] == pytest.approx(28000.0)
    assert res["reconstructions"][0]["provenance"] == "formula"

    assert res["undetermined_count"] == 1
    assert res["undetermined_rows"][0]["row_index"] == 3

    # Apply formula reconstruction and verify provenance is 'formula' (distinct from 'statistical')
    agent = PreprocessingAgent()
    profile = {"columns": [{"name": c, "role": "measure"} for c in df.columns]}
    out_df, report = agent.apply(
        df,
        profile,
        [{"column": "Montant_Net", "method": "reconstruct_by_formula", "rule": rule}],
    )
    assert out_df.loc[2, "Montant_Net"] == pytest.approx(28000.0)
    assert pd.isna(out_df.loc[3, "Montant_Net"])
    assert report["steps"][0]["provenance"] == "formula"
    pd.testing.assert_frame_equal(df, original)

    # Percent discount formula check: 3 * 10 000 * (1 - 10/100) = 27 000
    df_pct = pd.DataFrame(
        {"Quantite": [3.0], "Prix_Unitaire": [10000.0], "Remise_Pct": [10.0], "Montant_Net": [np.nan]}
    )
    pct_res = evaluate_coherence_rule(
        df_pct,
        {
            "qty_col": "Quantite",
            "unit_price_col": "Prix_Unitaire",
            "discount_col": "Remise_Pct",
            "discount_unit": "percent",
            "net_col": "Montant_Net",
            "tolerance": 0.01,
            "unit": "F CFA",
        },
    )
    assert pct_res["reconstructions"][0]["proposed_value"] == pytest.approx(27000.0)

    # Excel decimal percentage (0.10 = 10%) auto-detected even if discount_unit='percent'
    df_excel_ratio = pd.DataFrame(
        {
            "Quantite": [4.0, 2.0],
            "Prix_Unitaire": [360.0, 100.0],
            "Remise_Pct": [0.10, 0.15],
            "Montant_Net": [1296.0, 170.0],
        }
    )
    ratio_res = evaluate_coherence_rule(
        df_excel_ratio,
        {
            "qty_col": "Quantite",
            "unit_price_col": "Prix_Unitaire",
            "discount_col": "Remise_Pct",
            "discount_unit": "percent",
            "net_col": "Montant_Net",
            "tolerance": 0.01,
            "unit": "F CFA",
        },
    )
    assert ratio_res["consistent_count"] == 2
    assert ratio_res["inconsistency_count"] == 0
    assert "format décimal Excel" in ratio_res["formula_fr"]


# =============================================================================
# TEST D'ACCEPTATION 3 : SIMULATION D'IMPACT MÉTIER AVANT VALIDATION
# =============================================================================

def test_acceptance_3_simulation_matches_apply_and_flag_preserves_revenue():
    ids = [f"FAC-{i:03d}" for i in range(1, 21)] + ["FAC-001"]
    df = pd.DataFrame(
        {
            "ID_Facture": ids,
            "Client": [f"Client_{i % 5}" for i in range(len(ids))],
            "Montant_Net": [10000.0] * 19 + [np.nan, 10000.0],
        }
    )
    original = df.copy(deep=True)
    profile = {
        "columns": [
            {"name": "ID_Facture", "role": "dimension"},
            {"name": "Client", "role": "dimension"},
            {"name": "Montant_Net", "role": "measure"},
        ]
    }
    agent = PreprocessingAgent()

    # 3a. Flag-only action must preserve revenue identically
    flag_sim = agent.simulate(
        df, profile, [{"column": "ID_Facture", "method": "flag_duplicate_key"}]
    )
    rev_kpi = next(k for k in flag_sim["kpi_deltas"] if k["key"] == "revenue")
    assert rev_kpi["before_value"] == pytest.approx(rev_kpi["after_value"])
    assert rev_kpi["delta"] == pytest.approx(0.0)
    assert flag_sim["rows_delta"] == 0

    # 3b. Multi-action simulation matches real apply() identically (rows, cells, KPIs)
    actions = [
        {"column": "ID_Facture", "method": "deduplicate_key_keep_first"},
        {"column": "Montant_Net", "method": "impute_median"},
    ]
    sim = agent.simulate(df, profile, actions)
    applied_df, report = agent.apply(
        df, profile, actions, expected_preview_token=sim["preview_token"]
    )
    assert report["preview_recomputed"] is False
    assert report["after"]["row_count"] == sim["after"]["row_count"]
    assert sum(s["cells_changed"] for s in report["steps"]) == sim["total_cells_changed"]
    assert report["business_kpis_after"] == sim["business_kpis_after"]
    assert len(applied_df) == sim["after"]["row_count"]

    # 3c. If dataset changes after preview, apply detects stale preview token
    df_mutated = df.copy()
    df_mutated.loc[0, "Montant_Net"] = 99999.0
    _, stale_report = agent.apply(
        df_mutated, profile, actions, expected_preview_token=sim["preview_token"]
    )
    assert stale_report["preview_recomputed"] is True
    pd.testing.assert_frame_equal(df, original)


# =============================================================================
# TEST D'ACCEPTATION 4 : BENCHMARK EMPIRIQUE DES MÉTHODES D'IMPUTATION
# =============================================================================

def test_acceptance_4_imputation_benchmark_group_median_beats_global_median():
    rng = np.random.default_rng(7)
    rows = []
    product_prices = {"Stylo": 500.0, "Casque": 15000.0, "Ordinateur": 350000.0}
    for i in range(90):
        prod = list(product_prices.keys())[i % 3]
        base = product_prices[prod]
        price = base + float(rng.normal(0, base * 0.01))
        rows.append({"ID_Ligne": f"L-{i:03d}", "Produit": prod, "Prix_FCFA": round(price, 2)})
    df = pd.DataFrame(rows)
    original = df.copy(deep=True)
    profile = {
        "columns": [
            {"name": "ID_Ligne", "role": "ignore"},
            {"name": "Produit", "role": "dimension"},
            {"name": "Prix_FCFA", "role": "measure"},
        ]
    }

    bench = benchmark_imputation_methods(df, profile, target_col="Prix_FCFA", seed=42)
    by_method = {m["method"]: m for m in bench["methods"]}
    assert "global_median" in by_method
    assert "group_median" in by_method
    assert bench["group_column"] == "Produit"
    assert by_method["group_median"]["common_mae"] < by_method["global_median"]["common_mae"]
    assert bench["recommended_method"] == "group_median"
    assert "temporairement masquées" in bench["disclaimer_fr"]
    # Original DataFrame remains completely intact
    pd.testing.assert_frame_equal(df, original)


# =============================================================================
# TEST D'ACCEPTATION 5 : RAPPROCHEMENT DEUX SOURCES (VENTES <-> MOBILE MONEY)
# =============================================================================

def test_acceptance_5_reconciliation_multi_payment_and_ambiguity():
    sales = pd.DataFrame(
        {
            "Ref_Vente": ["V-001", "V-002", "V-003"],
            "Date_Vente": ["2025-05-10", "2025-05-11", "2025-05-11"],
            "Montant": [10000.0, 10000.0, 10000.0],
            "Devise": ["XOF", "XOF", "XOF"],
        }
    )
    momo = pd.DataFrame(
        {
            "Ref_Paiement": ["V-001", "V-001", ""],
            "Date_Paiement": ["2025-05-10", "2025-05-10", "2025-05-11"],
            "Montant_Paye": [6000.0, 4000.0, 10000.0],
            "Devise": ["FCFA", "FCFA", "FCFA"],
        }
    )

    res = reconcile_sources(
        sales,
        momo,
        left_mapping={"reference": "Ref_Vente", "amount": "Montant", "date": "Date_Vente", "currency": "Devise"},
        right_mapping={"reference": "Ref_Paiement", "amount": "Montant_Paye", "date": "Date_Paiement", "currency": "Devise"},
        date_tolerance_days=1,
        amount_tolerance=0.0,
        unit="F CFA",
    )

    # 1 sale of 10 000 + 2 payments of 6 000 and 4 000 with ref V-001 -> confirmed, total_paid=10 000, balance=0
    assert res["counts"]["confirmed"] == 1
    c0 = res["confirmed"][0]
    assert c0["status"] == "confirmed_multi_payment"
    assert c0["total_paid"] == pytest.approx(10000.0)
    assert c0["balance"] == pytest.approx(0.0)
    assert len(c0["right_rows"]) == 2

    # 2 sales of 10 000 on 2025-05-11 + 1 payment of 10 000 without ref -> stays ambiguous!
    assert res["counts"]["ambiguous"] == 1
    assert len(res["ambiguous"][0]["left_rows"]) == 2
    assert len(res["ambiguous"][0]["right_rows"]) == 1
    assert res["counts"]["suggested_candidates"] == 0


# =============================================================================
# TEST D'ACCEPTATION 6 : MÉMORISATION DES RÈGLES PAR ENTREPRISE + DÉRIVE
# =============================================================================

def test_acceptance_6_workspace_rules_isolation_versioning_and_drift_suspension():
    client = _make_client()

    # Save rule 'Total TTC par facture' for entreprise_A
    save_res = client.post(
        "/v1/workspaces/entreprise_A/rules",
        json={
            "file_type": "ventes",
            "name": "Total TTC par facture",
            "rule_type": "granularity",
            "config": {
                "granularity": "invoice_line",
                "document_key": "ID_Facture",
                "amount_column": "TTC",
                "amount_scope": "invoice_total",
                "unit": "F CFA",
            },
            "change_note": "Validation initiale",
        },
    )
    assert save_res.status_code == 201, save_res.text
    rule_id = save_res.json()["rule"]["rule_id"]
    assert save_res.json()["rule"]["current_version"] == 1

    # Update rule -> increments to v2 and keeps version history
    upd_res = client.post(
        "/v1/workspaces/entreprise_A/rules",
        json={
            "rule_id": rule_id,
            "file_type": "ventes",
            "name": "Total TTC par facture",
            "rule_type": "granularity",
            "config": {
                "granularity": "invoice_line",
                "document_key": "ID_Facture",
                "amount_column": "TTC",
                "amount_scope": "invoice_total",
                "unit": "F CFA",
            },
            "change_note": "Confirmation devise F CFA",
        },
    )
    assert upd_res.status_code == 201
    assert upd_res.json()["rule"]["current_version"] == 2
    hist = client.get(f"/v1/workspaces/entreprise_A/rules/{rule_id}/history").json()
    assert len(hist["versions"]) == 2

    # Compatible import for entreprise_A -> rule recognized!
    csv_ok = (
        "ID_Facture,Article,TTC\n"
        "F1,Art1,60000\n"
        "F1,Art2,60000\n"
        "F1,Art3,60000\n"
    ).encode("utf-8")
    up_ok = client.post("/v1/datasets/upload", files={"file": ("ventes_a.csv", csv_ok, "text/csv")})
    did_ok = up_ok.json()["dataset_id"]

    plan_a = client.get(f"/v1/datasets/{did_ok}/preprocessing/plan?workspace_id=entreprise_A&file_type=ventes").json()
    assert plan_a["workspace_rules"]["recognized_count"] == 1
    assert plan_a["workspace_rules"]["recognized"][0]["name"] == "Total TTC par facture"
    assert plan_a["workspace_rules"]["recognized"][0]["version"] == 2

    # Isolation: entreprise_B must NOT see entreprise_A's rules
    plan_b = client.get(f"/v1/datasets/{did_ok}/preprocessing/plan?workspace_id=entreprise_B&file_type=ventes").json()
    assert plan_b["workspace_rules"]["recognized_count"] == 0
    assert plan_b["workspace_rules"]["suspended_count"] == 0

    # Drift: next import for entreprise_A is missing column TTC -> rule flagged & suspended!
    csv_drift = (
        "ID_Facture,Article,Montant_HT\n"
        "F2,Art1,50000\n"
        "F2,Art2,50000\n"
    ).encode("utf-8")
    up_drift = client.post("/v1/datasets/upload", files={"file": ("ventes_a_v2.csv", csv_drift, "text/csv")})
    did_drift = up_drift.json()["dataset_id"]

    plan_drift = client.get(
        f"/v1/datasets/{did_drift}/preprocessing/plan?workspace_id=entreprise_A&file_type=ventes"
    ).json()
    assert plan_drift["workspace_rules"]["recognized_count"] == 0
    assert plan_drift["workspace_rules"]["suspended_count"] == 1
    susp = plan_drift["workspace_rules"]["suspended"][0]
    assert susp["status"] == "suspended"
    assert "TTC" in susp["message_fr"]

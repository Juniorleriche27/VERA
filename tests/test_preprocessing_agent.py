from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from agent.preprocessing_agent import PreprocessingAgent


def test_key_deduplication_excludes_missing_blank_keys_and_recommends_flagging():
    """Regression 1: 23 rows (1 duplicate ID x2 + 3 missing/blank IDs).

    - diagnose() and apply() must use the exact same key-duplicate rule.
    - Missing / empty / whitespace-only IDs must be excluded from deduplication and flagging.
    - When uniqueness is inferred, default recommendation must be 'flag_duplicate_key'.
    - Preview must distinguish flagged rows (2) from removable rows (1).
    - keep_first must yield 22 rows, preserving all 3 rows without an ID.
    """
    ids = [f"CMD-{i:03d}" for i in range(1, 20)] + ["CMD-001", None, "", "   "]
    assert len(ids) == 23
    df = pd.DataFrame(
        {
            "ID_Commande": ids,
            "Montant": [float(i * 10) for i in range(1, 24)],
        }
    )
    original_copy = df.copy(deep=True)
    profile = {
        "columns": [
            {"name": "ID_Commande", "role": "ignore", "unique_count": 19},
            {"name": "Montant", "role": "measure", "unique_count": 23},
        ]
    }

    agent = PreprocessingAgent()
    plan = agent.diagnose(df, profile)

    dup_prop = next(p for p in plan["proposals"] if p["category"] == "duplicates" and p["column"] == "ID_Commande")
    assert dup_prop["recommended_method"] == "flag_duplicate_key"
    assert dup_prop["affected_rows"] == 1
    assert dup_prop["stats"]["removable_rows"] == 1
    assert dup_prop["stats"]["flagged_rows"] == 2
    assert dup_prop["stats"]["excluded_missing_keys"] == 3

    options_by_key = {o["key"]: o for o in dup_prop["options"]}
    assert options_by_key["flag_duplicate_key"]["recommended"] is True
    assert "2 ligne(s)" in options_by_key["flag_duplicate_key"]["label"]
    assert "1 ligne(s)" in options_by_key["deduplicate_key_keep_first"]["label"]
    assert "1 ligne(s)" in options_by_key["deduplicate_key_keep_last"]["label"]

    # Apply flag_duplicate_key -> 23 rows kept, exactly 2 rows flagged (missing IDs are False)
    flagged_df, flag_report = agent.apply(
        df,
        profile,
        [{"column": "ID_Commande", "method": "flag_duplicate_key"}],
    )
    assert len(flagged_df) == 23
    assert int(flagged_df["ID_Commande_doublon"].sum()) == 2
    assert flagged_df.loc[20:, "ID_Commande_doublon"].tolist() == [False, False, False]
    assert flag_report["steps"][0]["cells_changed"] == 2
    pd.testing.assert_frame_equal(df, original_copy)

    # Apply deduplicate_key_keep_first -> 22 rows kept, including all 3 missing/blank ID rows
    dedup_first_df, first_report = agent.apply(
        df,
        profile,
        [{"column": "ID_Commande", "method": "deduplicate_key_keep_first"}],
    )
    assert len(dedup_first_df) == 22
    assert first_report["before"]["row_count"] == 23
    assert first_report["after"]["row_count"] == 22
    assert first_report["after"]["duplicate_rows"] == 0
    # Verify all 3 missing/blank ID rows are preserved
    missing_mask = dedup_first_df["ID_Commande"].isna() | (
        dedup_first_df["ID_Commande"].fillna("").astype(str).str.strip() == ""
    )
    assert int(missing_mask.sum()) == 3
    # First occurrence of CMD-001 (Montant=10.0) was kept, second (Montant=200.0) was removed
    assert dedup_first_df.loc[dedup_first_df["ID_Commande"] == "CMD-001", "Montant"].tolist() == [10.0]
    pd.testing.assert_frame_equal(df, original_copy)

    # Apply deduplicate_key_keep_last -> 22 rows kept, second occurrence (Montant=200.0) kept
    dedup_last_df, last_report = agent.apply(
        df,
        profile,
        [{"column": "ID_Commande", "method": "deduplicate_key_keep_last"}],
    )
    assert len(dedup_last_df) == 22
    assert last_report["after"]["duplicate_rows"] == 0
    assert dedup_last_df.loc[dedup_last_df["ID_Commande"] == "CMD-001", "Montant"].tolist() == [200.0]
    pd.testing.assert_frame_equal(df, original_copy)


@pytest.mark.parametrize(
    "empty_values",
    [
        [np.nan] * 20,  # float64 all-NaN
        [None, "", "   ", None, ""] * 4,  # object/text dtype all-empty
    ],
)
def test_completely_empty_measure_column_is_flagged_without_numeric_imputation(empty_values):
    """Regression 2: 20 distinct products with 20 missing prices must raise an explicit alert.

    - Must NOT report 'Votre jeu de données est déjà très propre'.
    - Must work whether imported as numeric (NaN) or text (empty strings / None).
    - Must recommend keeping the column and completing from source, with NO numeric imputation options.
    - Must surface the alert in summary_fr.
    """
    df = pd.DataFrame(
        {
            "produit": [f"Produit_{i:02d}" for i in range(1, 21)],
            "prix": empty_values,
        }
    )
    original_copy = df.copy(deep=True)
    profile = {
        "columns": [
            {"name": "produit", "role": "dimension", "unique_count": 20},
            {"name": "prix", "role": "measure", "unique_count": 0},
        ]
    }

    agent = PreprocessingAgent()
    plan = agent.diagnose(df, profile)

    assert "déjà très propre" not in plan["summary_fr"].lower()
    assert "prix" in plan["summary_fr"]
    assert plan["counts"]["high"] >= 1

    empty_prop = next(p for p in plan["proposals"] if p["column"] == "prix")
    assert empty_prop["category"] == "empty_measure"
    assert empty_prop["severity"] == "high"
    assert empty_prop["affected_rows"] == 20
    assert empty_prop["affected_percent"] == 100.0
    assert "20" in empty_prop["diagnosis_fr"]
    assert "100 %" in empty_prop["diagnosis_fr"]
    assert empty_prop["recommended_method"] == "keep_as_is"

    option_keys = {o["key"] for o in empty_prop["options"]}
    assert option_keys == {"keep_as_is"}
    assert not ({"impute_median", "impute_mean", "knn_imputation", "linear_interpolation"} & option_keys)
    pd.testing.assert_frame_equal(df, original_copy)


def test_independent_transactions_with_unique_dates_do_not_recommend_time_interpolation():
    """Regression 3a: 5 transactions of 5 different clients on 5 distinct dates are NOT a continuous series."""
    df = pd.DataFrame(
        {
            "date": ["2025-01-01", "2025-01-02", "2025-01-05", "2025-01-08", "2025-01-11"],
            "client": ["Alice", "Bob", "Chloé", "David", "Emma"],
            "montant": [0.0, np.nan, 40.0, 70.0, 100.0],
        }
    )
    original_copy = df.copy(deep=True)
    profile = {
        "columns": [
            {"name": "date", "role": "time", "unique_count": 5},
            {"name": "client", "role": "dimension", "unique_count": 5},
            {"name": "montant", "role": "measure", "unique_count": 4},
        ]
    }

    agent = PreprocessingAgent()
    plan = agent.diagnose(df, profile)

    assert plan["dataset_structure"]["is_continuous_time_series"] is False
    montant_prop = next(p for p in plan["proposals"] if p["column"] == "montant")
    assert montant_prop["recommended_method"] != "linear_interpolation"
    assert montant_prop["recommended_method"] == "impute_median"
    pd.testing.assert_frame_equal(df, original_copy)


def test_time_interpolation_uses_elapsed_time_preserves_order_and_leaves_edges_missing():
    """Regression 3b: true single-entity time series interpolates by actual elapsed time.

    - 2025-01-01 = 0, 2025-01-11 = 100 -> 2025-01-02 must be 10.0 (not 50.0).
    - Original row order and observed values are preserved.
    - Missing values before the first observation or after the last remain NaN and are counted in report.
    """
    df = pd.DataFrame(
        {
            "date": [
                "2025-01-15",  # after last observation -> must stay NaN
                "2025-01-02",  # 1 day after Jan 1 out of 10 days -> 10.0
                "2025-01-11",  # observed = 100.0
                "2024-12-31",  # before first observation -> must stay NaN
                "2025-01-01",  # observed = 0.0
            ],
            "valeur": [np.nan, np.nan, 100.0, np.nan, 0.0],
        }
    )
    original_copy = df.copy(deep=True)
    profile = {
        "columns": [
            {"name": "date", "role": "time", "unique_count": 5},
            {"name": "valeur", "role": "measure", "unique_count": 2},
        ]
    }

    agent = PreprocessingAgent()
    plan = agent.diagnose(df, profile)
    assert plan["dataset_structure"]["is_continuous_time_series"] is True

    result_df, report = agent.apply(
        df,
        profile,
        [{"column": "valeur", "method": "linear_interpolation"}],
    )

    # Row order preserved exactly
    assert result_df["date"].tolist() == original_copy["date"].tolist()
    # Observed values preserved exactly
    assert result_df.loc[4, "valeur"] == pytest.approx(0.0)
    assert result_df.loc[2, "valeur"] == pytest.approx(100.0)
    # Elapsed-time interpolation: Jan 2 between Jan 1 (0) and Jan 11 (100) = 10.0
    assert result_df.loc[1, "valeur"] == pytest.approx(10.0)
    # Leading and trailing missing values remain missing (no extrapolation)
    assert pd.isna(result_df.loc[0, "valeur"])
    assert pd.isna(result_df.loc[3, "valeur"])

    # Report accurately counts imputed vs remaining missing cells
    assert report["before"]["missing_cells"] == 3
    assert report["after"]["missing_cells"] == 2
    assert report["steps"][0]["cells_changed"] == 1
    assert "2 valeur(s) hors bornes" in report["steps"][0]["summary_fr"]

    # Original DataFrame remains completely intact
    pd.testing.assert_frame_equal(df, original_copy)


def test_diagnose_handles_boolean_flag_columns_without_quantile_crash():
    """Regression: boolean flag columns (e.g. *_outlier, *_doublon) must not crash diagnose()."""
    df = pd.DataFrame(
        {
            "Montant": [10.0, 12.0, 11.0, 13.0, 12.0, 11.0, 10.0, 12.0, 11.0, 10.0] * 3,
            "Montant_outlier": [False, False, True] * 10,
        }
    )
    # Even if an old persisted profile mistakenly marked the boolean column as role='measure'
    profile = {
        "columns": [
            {"name": "Montant", "role": "measure"},
            {"name": "Montant_outlier", "role": "measure"},
        ]
    }
    agent = PreprocessingAgent()
    plan = agent.diagnose(df, profile)
    assert plan["agent"].startswith("SANA")
    assert all(p["column"] != "Montant_outlier" for p in plan["proposals"])


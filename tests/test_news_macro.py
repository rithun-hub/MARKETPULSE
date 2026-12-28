"""Tests for news classification, event impact explanation, and World Bank macro parsing."""

from __future__ import annotations

from services.economic_data import macro_service
from services.event_analysis import event_service
from services.news_data import news_service


def test_news_classification_and_event_reasoning():
    cat, reg, assets, sentiment = news_service.classify_news_item(
        "OPEC crude oil supply disruption raises inflation concern in India",
        "Shipping bottlenecks push energy prices higher.",
    )
    assert cat in ("Industrial & Supply", "Economic Development")
    assert reg == "India"
    assert "CL=F" in assets

    impact = event_service.explain_potential_market_effects(
        {"category": "Industrial & Supply", "related_assets": ["CL=F", "GC=F"]}
    )
    assert any("Crude Oil" in a for a in impact["potentially_affected_markets"])
    assert len(impact["possible_reasons"]) >= 3
    assert "not guaranteed" in impact["disclaimer"].lower()


def test_world_bank_macro_caching_with_mock(temp_db, monkeypatch):
    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return [
                {"page": 1},
                [
                    {"countryiso3code": "IND", "country": {"value": "India"}, "date": "2024", "value": 6.8},
                    {"countryiso3code": "USA", "country": {"value": "United States"}, "date": "2024", "value": 2.7},
                ],
            ]

    monkeypatch.setattr("services.economic_data.macro_service.requests.get", lambda *a, **kw: FakeResp())
    df, status, err = macro_service.fetch_world_bank_indicator(
        "NY.GDP.MKTP.KD.ZG", country_codes=["IND", "USA"], force_refresh=True, db_path=temp_db
    )
    assert err is None
    assert len(df) == 2
    assert set(df["country_code"]) == {"IND", "USA"}

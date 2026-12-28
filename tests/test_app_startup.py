"""Application startup and module import smoke tests."""

from __future__ import annotations

import importlib


def test_all_modules_import_cleanly():
    module_names = [
        "config.settings",
        "config.catalog",
        "database.schema",
        "database.repositories",
        "services.market_data.market_service",
        "services.economic_data.macro_service",
        "services.news_data.news_service",
        "services.event_analysis.event_service",
        "services.forecasting.forecast_service",
        "services.exports.export_service",
        "ml.preprocessing.features",
        "ml.models.forecasters",
        "ml.evaluation.validator",
        "modules.ui_components",
        "modules.dashboard.page",
        "modules.markets.page",
        "modules.predictions.page",
        "modules.global_news.page",
        "modules.portfolio.page",
        "modules.reports.page",
    ]
    for mod_name in module_names:
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_app_nav_structure():
    import app

    assert app.NAV_ITEMS == [
        "Dashboard",
        "Markets",
        "Predictions",
        "Global News",
        "My Portfolio",
        "Reports & Exports",
    ]

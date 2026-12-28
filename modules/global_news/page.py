"""Global News, Macroeconomic Developments, and Historical Event Analysis page."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

from config.catalog import MACRO_COUNTRIES, WORLD_BANK_INDICATORS
from modules import ui_components as ui
from services.economic_data import macro_service
from services.event_analysis import event_service
from services.news_data import news_service


def render() -> None:
    ui.render_page_header(
        "Global News & Events",
        "Monitor geopolitical, economic, industrial, and natural developments alongside macroeconomic trends and historical event analogs.",
    )

    tab_news, tab_macro, tab_analogs = st.tabs(
        ["News & Market Impact", "Macroeconomic Indicators", "Historical Event Analysis"]
    )

    with tab_news:
        f1, f2, f3 = st.columns([1.6, 1.4, 1])
        with f1:
            cat_filter = st.selectbox(
                "Category",
                ["All", "Geopolitical", "Economic Development", "Industrial & Supply", "Natural Disaster"],
            )
        with f2:
            reg_filter = st.selectbox(
                "Region",
                ["All", "India", "United States", "Europe", "Middle East", "Asia-Pacific", "Global"],
            )
        with f3:
            st.write("")
            st.write("")
            refresh_news = st.button("Refresh News Feeds", use_container_width=True)

        with st.spinner("Fetching financial news & global events..."):
            items, status_label, err = news_service.refresh_news_and_events(force=refresh_news)

        st.caption(f"Feed status: {status_label}")
        if err and not items:
            st.error(f"Unable to retrieve news feeds: {err}")
        elif err:
            st.warning(f"Partial feed notice: {err}")

        filtered = [
            it for it in items
            if (cat_filter == "All" or it.get("category") == cat_filter)
            and (reg_filter == "All" or it.get("region") == reg_filter)
        ]

        if not filtered:
            st.info("No news items match the selected category and region filters.")
        else:
            for item in filtered[:20]:
                impact = event_service.explain_potential_market_effects(item)
                pub = ui.format_timestamp_short(item.get("published_at"))
                affected_str = ", ".join(impact["potentially_affected_markets"]) or "Broad Market"
                reasons_str = " · ".join(impact["possible_reasons"])

                st.markdown(
                    '<div class="mp-card">'
                    '<div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:6px;">'
                    f'<span class="mp-badge">{item.get("category")}</span>'
                    f'<span class="mp-meta">{item.get("region")} · {item.get("source_name")} · {pub}</span>'
                    '</div>'
                    f'<div style="font-size:1.03rem; font-weight:700; color:#0F243E; margin:0.45rem 0 0.25rem 0;">{item.get("headline")}</div>'
                    f'<div style="font-size:0.9rem; color:#334E68; margin-bottom:0.45rem;">{item.get("summary")}</div>'
                    f'<div style="font-size:0.85rem; color:#0F243E;"><b>Potentially Affected Markets:</b> {affected_str}</div>'
                    f'<div style="font-size:0.84rem; color:#475569; margin-top:0.2rem;"><b>Possible Reasons:</b> {reasons_str}</div>'
                    f'<div class="mp-meta" style="margin-top:0.35rem;">Tone hint: {item.get("sentiment_hint", "Neutral")} · '
                    f'<a href="{item.get("source_url")}" target="_blank">View original source</a></div>'
                    '</div>',
                    unsafe_allow_html=True,
                )

    with tab_macro:
        st.caption("Official macroeconomic indicators retrieved from the World Bank Open Data API.")
        ind_options = {meta["name"]: code for code, meta in WORLD_BANK_INDICATORS.items()}
        mc1, mc2, mc3 = st.columns([2, 2, 1])
        with mc1:
            chosen_ind_name = st.selectbox("Select Economic Indicator", list(ind_options.keys()))
            ind_code = ind_options[chosen_ind_name]
        with mc2:
            country_labels = {f"{name} ({code})": code for code, name in MACRO_COUNTRIES.items()}
            selected_c_labels = st.multiselect(
                "Compare Countries / Regions",
                list(country_labels.keys()),
                default=["India (IND)", "United States (USA)", "Euro Area (EMU)", "China (CHN)"],
            )
            selected_codes = [country_labels[c] for c in selected_c_labels] or ["IND", "USA"]
        with mc3:
            st.write("")
            st.write("")
            refresh_macro = st.button("Refresh Macro", use_container_width=True)

        with st.spinner("Loading official World Bank statistics..."):
            macro_df, macro_status, macro_err = macro_service.fetch_world_bank_indicator(
                ind_code, country_codes=selected_codes, force_refresh=refresh_macro
            )

        st.caption(f"Source status: {macro_status}")
        if macro_df.empty:
            st.warning(f"Macroeconomic data unavailable: {macro_err or 'No observations returned.'}")
        else:
            fig = px.line(
                macro_df,
                x="year",
                y="value",
                color="country_name",
                markers=True,
                title=f"{chosen_ind_name} — Country Comparison",
                labels={"year": "Year", "value": WORLD_BANK_INDICATORS[ind_code]["unit"], "country_name": "Country"},
                template="plotly_white",
            )
            fig.update_layout(paper_bgcolor="#FFFFFF", plot_bgcolor="#FFFFFF", height=380)
            st.plotly_chart(fig, use_container_width=True)

            latest_rows = (
                macro_df.sort_values("year")
                .groupby("country_name", as_index=False)
                .last()[["country_name", "year", "value", "unit", "source_name"]]
                .rename(
                    columns={
                        "country_name": "Country",
                        "year": "Latest Year",
                        "value": "Value",
                        "unit": "Unit",
                        "source_name": "Source",
                    }
                )
            )
            st.dataframe(latest_rows, hide_index=True, use_container_width=True)

    with tab_analogs:
        st.caption(
            "Compare current global developments with documented past episodes. "
            "Asset returns below are computed from real historical prices over each episode's window. "
            "Historical correlations do not imply guaranteed causal outcomes."
        )
        with st.spinner("Computing historical event window returns..."):
            analogs = event_service.list_historical_analogs_with_data()

        for analog in analogs:
            with st.container():
                st.markdown(f"#### {analog['title']} (`{analog['category']}`)")
                st.markdown(f"**Documented Examples:** {analog['examples']} (Reference window: {analog['window_start']} to {analog['window_end']})")
                for note in analog["typical_transmission"]:
                    st.markdown(f"- {note}")
                obs_df = pd.DataFrame(analog["observed_reactions"])
                if not obs_df.empty:
                    st.dataframe(obs_df, hide_index=True, use_container_width=True)
                st.caption(f"Analytical Note: {analog['caveat']}")
                st.divider()

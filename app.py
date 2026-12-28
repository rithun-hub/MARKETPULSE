"""MARKETPULSE — Simple Global Financial Intelligence Platform."""

from __future__ import annotations

import streamlit as st

st.set_page_config(
    page_title="MARKETPULSE | Global Financial Intelligence",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

from config.settings import configure_logging
from database import repositories as repo
from database.schema import init_db
from modules import ui_components as ui
from modules.dashboard import page as dashboard_page
from modules.global_news import page as news_page
from modules.markets import page as markets_page
from modules.portfolio import auth
from modules.portfolio import page as portfolio_page
from modules.predictions import page as predictions_page
from modules.reports import page as reports_page

configure_logging()
init_db()

NAV_ITEMS = [
    "Dashboard",
    "Markets",
    "Predictions",
    "Global News",
    "My Portfolio",
    "Reports & Exports",
]


def _render_account_settings_sidebar() -> None:
    """Place account login/settings separately from the 6 main navigation sections."""
    st.sidebar.divider()
    user = st.session_state.get("auth_user")
    if user:
        with st.sidebar.expander(f"Account Settings ({user['username']})", expanded=False):
            st.caption(f"Signed in as {user['email']}")
            new_name = st.text_input("Full Name", value=user.get("full_name", ""), key="acct_full_name")
            curr_idx = 0 if user.get("preferred_currency", "INR") == "INR" else 1
            new_curr = st.selectbox("Display Currency", ["INR", "USD"], index=curr_idx, key="acct_curr")
            if st.button("Save Preferences", key="acct_save_btn", use_container_width=True):
                ok, msg = auth.update_user_settings(user["id"], new_name, new_curr)
                if ok:
                    st.session_state["auth_user"] = auth.get_user_by_id(user["id"])
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

            st.markdown("---")
            cur_pw = st.text_input("Current Password", type="password", key="acct_cur_pw")
            new_pw = st.text_input("New Password", type="password", key="acct_new_pw")
            if st.button("Change Password", key="acct_pw_btn", use_container_width=True):
                ok, msg = auth.change_user_password(user["id"], cur_pw, new_pw)
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

            if st.button("Sign Out", key="acct_logout_btn", use_container_width=True):
                st.session_state.pop("auth_user", None)
                st.rerun()
    else:
        with st.sidebar.expander("Account Settings (Guest)", expanded=False):
            st.caption("Browsing as Guest. All public market, prediction, news, and export tools are unlocked.")
            if st.button("Sign In / Register", key="sidebar_login_jump", use_container_width=True):
                st.session_state["active_nav"] = "My Portfolio"
                st.rerun()


def main() -> None:
    ui.inject_base_styles()

    if "active_nav" not in st.session_state or st.session_state["active_nav"] not in NAV_ITEMS:
        st.session_state["active_nav"] = "Dashboard"

    st.sidebar.markdown(
        """
        <div style="padding: 0.25rem 0 0.75rem 0; border-bottom: 1px solid #E2E8F0; margin-bottom: 0.75rem;">
            <div style="font-size:1.3rem; font-weight:800; color:#0F243E; letter-spacing:0.02em;">MARKETPULSE</div>
            <div style="font-size:0.8rem; color:#475569;">Global Financial Intelligence</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    selected_nav = st.sidebar.radio(
        "Navigation",
        NAV_ITEMS,
        index=NAV_ITEMS.index(st.session_state["active_nav"]),
        label_visibility="collapsed",
    )
    if selected_nav != st.session_state["active_nav"]:
        st.session_state["active_nav"] = selected_nav
        st.rerun()

    _render_account_settings_sidebar()

    with st.sidebar.expander("Data Sources Status", expanded=False):
        sources = repo.list_data_sources()
        for src in sources:
            st.caption(f"**{src['name']}** — {src['status']}")

    page = st.session_state["active_nav"]
    if page == "Dashboard":
        dashboard_page.render()
    elif page == "Markets":
        markets_page.render()
    elif page == "Predictions":
        predictions_page.render()
    elif page == "Global News":
        news_page.render()
    elif page == "My Portfolio":
        portfolio_page.render()
    elif page == "Reports & Exports":
        reports_page.render()


if __name__ == "__main__":
    main()

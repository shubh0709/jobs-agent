"""Local, read-only Streamlit view of the jobs dashboard data."""

import json
import secrets
import time

import streamlit as st

from agent.settings import load_settings
from agent.store import open_store
from dashboard_function import handler, make_session

st.set_page_config(page_title="Jobs overview", page_icon="💼", layout="wide")


def dashboard_data(path: str) -> dict:
    env = dict(load_settings())
    env.setdefault("STORE_BACKEND", "sqlite")
    env["LOCAL_MODE"] = "1"
    env["DASHBOARD_SECRET"] = secrets.token_hex(32)
    event = {
        "requestContext": {"http": {"method": "GET"}},
        "rawPath": path,
        "cookies": [f"session={make_session(env['DASHBOARD_SECRET'], time.time())}"],
    }
    reply = handler(event, None, env=env, store=open_store(env))
    if reply["statusCode"] != 200:
        raise RuntimeError(f"Dashboard data unavailable ({reply['statusCode']})")
    return json.loads(reply["body"])


st.title("Jobs overview")
st.caption(
    "A focused view of the local job search. The full dashboard handles edits and applications."
)

if st.button("Refresh view", key="refresh_view"):
    st.rerun()

try:
    data = dashboard_data("/api/data")
    role_data = dashboard_data("/api/roles")
except (OSError, RuntimeError, ValueError, KeyError) as error:
    st.error(f"Could not load local records: {error}")
    st.stop()

roles = role_data.get("roles", [])
actions = data.get("actions", [])
pipeline = data.get("pipeline", [])
queue = data.get("queue", [])
metrics = st.columns(4)
for column, label, value in zip(
    metrics,
    ("Actions today", "Open roles", "Applications", "Queue"),
    (len(actions), len(roles), len(pipeline), len(queue)),
):
    column.metric(label, value)

status = data.get("status", {})
st.caption(
    f"Career sites checked: {status.get('roles_checked_at') or 'never'} · "
    f"Mail checked: {status.get('mail_checked_at') or 'never'}"
)

today_tab, roles_tab, pipeline_tab, queue_tab = st.tabs(
    ["Today", "Roles", "Pipeline", "Queue"]
)

with today_tab:
    if not actions:
        st.info("No actions are waiting.")
    for action in actions:
        with st.container(border=True):
            st.subheader(action.get("company") or action.get("type") or "Action")
            st.write(action.get("what") or action.get("type") or "Review this action")
            if action.get("why"):
                st.caption(action["why"])

with roles_tab:
    query = st.text_input("Search roles", key="role_search").casefold().strip()
    tier_options = sorted({str(role.get("tier")) for role in roles if role.get("tier")})
    tier = st.selectbox("Tier", ["All", *tier_options], key="role_tier")
    visible = [
        role
        for role in roles
        if (tier == "All" or str(role.get("tier")) == tier)
        and (
            not query
            or query
            in " ".join(
                str(role.get(k) or "") for k in ("company", "title", "location")
            ).casefold()
        )
    ]
    st.caption(f"Showing {len(visible)} of {len(roles)} roles")
    for role in visible[:100]:
        with st.container(border=True):
            st.subheader(role.get("title") or "Untitled role")
            st.write(
                " · ".join(
                    filter(
                        None,
                        [role.get("company"), role.get("location"), role.get("tier")],
                    )
                )
            )
            if role.get("url"):
                st.link_button("View role", role["url"])

with pipeline_tab:
    if not pipeline:
        st.info("No applications recorded yet.")
    else:
        st.dataframe(pipeline, hide_index=True, width="stretch")

with queue_tab:
    if not queue:
        st.info("No queued leads.")
    else:
        st.dataframe(queue, hide_index=True, width="stretch")

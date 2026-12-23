import os

import httpx
import streamlit as st
from google.genai.errors import APIError

from agent import TOOLS, run
from fixtures import AS_OF, MAIL, USER
from planner import suggest

st.set_page_config(page_title="Inbox evidence", layout="wide")
st.title("Inbox evidence")
source = st.radio(
    "Source",
    ["My Gmail", "Sample inbox"],
    horizontal=True,
    label_visibility="collapsed",
)
if source == "My Gmail":
    if st.get_option("server.address") != "127.0.0.1":
        st.warning(
            "Gmail is available only on a local server bound to 127.0.0.1. Select Sample inbox to explore the demo."
        )
        st.stop()
    from gmail_ui import render

    render()
    st.stop()
elif "gmail_login" in st.session_state or "gmail_grant" in st.session_state:
    from gmail_ui import clear

    clear()

st.caption("Fictional inbox · 1 April 2026 · No connection to email services")
query = st.text_input("Which details should I check?", value="profile")
conflict = st.toggle("Include a second confirmed vehicle")
mail = [m for m in MAIL if conflict or m["id"] != "conflict"]
selected = None
if st.checkbox("Try model-assisted planning"):
    st.caption(
        "Only the question goes to Gemini. The inbox, quotes and selected values stay local. Each new proposal may incur a charge."
    )
    key = os.getenv("GOOGLE_API_KEY")
    if not key:
        st.warning(
            "Set GOOGLE_API_KEY to try the optional planner or uncheck this mode."
        )
        st.stop()
    if st.button("Propose tools"):
        st.session_state.pop("suggestion", None)
        try:
            st.session_state.suggestion = (query, suggest(query, key))
        except (APIError, httpx.HTTPError, ValueError):
            st.error("No usable plan was returned. Try the offline mode.")
    saved = st.session_state.get("suggestion")
    if not saved or saved[0] != query:
        st.stop()
    selected = st.multiselect(
        "Approve or change these read-only tools", list(TOOLS), default=saved[1]
    )
    if not st.button("Run selected tools"):
        st.stop()
result = run(query, mail, AS_OF, USER, selected=selected)
if not result["profile"]:
    st.info("Try vehicle, card, household, city or profile.")
for field, entry in result["profile"].items():
    with st.container(border=True):
        a, b = st.columns([2, 3])
        a.metric(field.replace("_", " ").title(), entry.get("value", "Withheld"))
        a.caption(entry.get("strength", entry["status"]))
        for x in entry.get("evidence", []):
            b.text(x["quote"])
            b.caption(f"{x['date']} · Message {x['message_id']} · Line {x['line']}")
        if entry["status"] == "conflict":
            b.warning("Conflicting evidence. No single value was selected.")
with st.expander("Tool decisions"):
    st.dataframe(result["trace"])
with st.expander("Synthetic messages"):
    st.json(mail)

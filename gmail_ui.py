"""Local-only Gmail session. Reads require a separate, explicit review action."""

import os
from urllib.parse import urlencode

import httpx
import streamlit as st
from google.genai.errors import APIError

from gmail_auth import Login, SignInError, desktop_flow
from gmail_reader import Expired, Gmail, MailError
from gmail_tools import LOOKUPS, plan_mail, scan, searches
from planner import suggest

REVOKE = "https://myaccount.google.com/connections"


def clear():
    login = st.session_state.pop("gmail_login", None)
    if login:
        login.cancel()
    for key in list(st.session_state):
        if key.startswith("gmail_"):
            del st.session_state[key]


def setup():
    st.subheader("Connect your Gmail")
    st.write("Find details in email and review the source for each match.")
    a, b = st.columns([3, 2], gap="large")
    with a, st.container(border=True):
        st.markdown("**1  ·  Set up Google Cloud once**")
        st.markdown("""
- Create a [dedicated project](https://console.cloud.google.com/projectcreate) and [enable Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com).
- In [Google Auth Platform](https://console.cloud.google.com/auth/branding), set the app name and contact emails. Choose **External**, stay in **Testing** and add your Gmail address under [Audience → Test users](https://console.cloud.google.com/auth/audience).
- Under [Data Access](https://console.cloud.google.com/auth/scopes), add the scope `https://www.googleapis.com/auth/gmail.readonly`.
- Create a [Desktop app client](https://console.cloud.google.com/auth/clients) and download the JSON to Downloads.
""")
        st.markdown("**2  ·  Choose your Desktop app JSON**")
        file = st.file_uploader(
            "Desktop app JSON",
            type=["json"],
            key="gmail_file",
            label_visibility="collapsed",
            max_upload_size=1,
        )
        if file:
            try:
                desktop_flow(file.getvalue())
            except SignInError as error:
                st.error(str(error))
                return
        if st.button("Prepare Google sign-in", disabled=not file, type="primary"):
            try:
                st.session_state.gmail_login = Login(file.getvalue())
            except OSError:
                st.error(
                    "Unable to open a local sign-in port. Check local network permissions."
                )
                return
            st.rerun()
    with b:
        st.markdown("**What access am I granting?**")
        st.write(
            "Google grants read access across your mailbox. This app cannot send, delete or mark messages as read."
        )
        st.write(
            "Sign-in checks your email address. You review the searches and click Search Gmail before any messages are read."
        )
        st.caption(
            "Local session only · No inbox content sent to Gemini · No token file"
        )
        st.caption(
            "Switching to Sample inbox clears the local connection. Keep your JSON private and outside the repository."
        )


def consent(login):
    st.subheader("Sign in with Google")
    st.write(
        "Use a regular browser on this Mac. Select your test account and allow read-only Gmail access. Return here when Google finishes."
    )
    st.link_button("Continue to Google", login.url, type="primary")
    with st.expander("Opening from an embedded browser?"):
        st.write(
            "If Google blocks the sign-in window, copy this temporary link into Safari or Chrome on the same computer. Keep it private."
        )
        st.code(login.url, language=None, wrap_lines=True)
    st.caption("The link expires after five minutes. Keep this tab open.")
    if st.button("Finish sign-in"):
        if not login.done.is_set():
            st.info("Waiting for Google. Finish in your browser, then click again.")
        else:
            st.session_state.pop("gmail_login", None)
            try:
                grant = login.finish()
                with Gmail(grant) as reader:
                    account = reader.account()
            except (SignInError, MailError) as error:
                st.session_state.gmail_notice = str(error)
            else:
                st.session_state.gmail_grant = grant
                st.session_state.gmail_account = account
            st.rerun()
    if st.button("Cancel sign-in"):
        clear()
        st.rerun()


def results(report):
    inbox = "https://mail.google.com/mail/?" + urlencode(
        {"authuser": st.session_state.gmail_account}
    )
    found = sum(len(x["hits"]) for x in report.values())
    st.subheader(f"{found} candidate value{'s' if found != 1 else ''}")
    st.caption(
        "Matches reflect email text. Verify ownership, sender and current status in Gmail. Dates are UTC. Line numbers refer to normalized body text."
    )
    for name, result in report.items():
        with st.container(border=True):
            st.markdown("**" + result["title"] + "**")
            summary = (
                f"{result['searched']} matched the search · {result['skipped']} skipped"
            )
            st.caption(
                summary
                + (" · More results available in Gmail" if result["more"] else "")
            )
            if not result["hits"]:
                st.write("No supported value in the messages checked.")
            if result["ambiguous"]:
                st.warning("Conflicting values. No single answer selected.")
            for index, (value, hits) in enumerate(result["hits"].items()):
                st.text(value)
                dates = len({hit["date"] for hit in hits})
                with st.expander(
                    f"View evidence · Messages {len(hits)} · Distinct dates {dates}",
                    expanded=len(result["hits"]) == 1,
                ):
                    for hit in hits:
                        st.text(hit["quote"])
                        st.text(
                            f"{hit['sender']} · {hit['date']} · Line {hit['line']} · Message {hit['id']}"
                        )
                        st.link_button(
                            "Open message in Gmail",
                            f"{inbox}#all/{hit['id']}",
                            key=f"gmail_source_{name}_{index}_{hit['id']}",
                        )


def workspace(grant):
    a, b = st.columns([4, 1])
    a.text("Connected  ·  " + st.session_state.gmail_account)
    if b.button("Disconnect"):
        clear()
        st.rerun()
    st.caption(
        f"Disconnect clears this local session. [Remove Google account permission]({REVOKE}) to revoke access at Google."
    )
    question = st.text_input(
        "What should I look for?",
        value="Which credit cards do I have?",
        max_chars=300,
        key="gmail_question",
    )
    planned = plan_mail(question)
    key = os.getenv("GOOGLE_API_KEY")
    if key and st.checkbox("Use Gemini to suggest tools", key="gmail_ai"):
        st.caption(
            "Only your question is sent to Gemini when you request a suggestion. Provider charges may apply."
        )
        if st.button("Suggest tools"):
            st.session_state.pop("gmail_plan", None)
            try:
                proposed = suggest(
                    question, key, {k: v.title for k, v in LOOKUPS.items()}
                )
                st.session_state.gmail_plan = (question, proposed)
            except (APIError, httpx.HTTPError, ValueError):
                st.error("No usable suggestion. Try the local planner.")
        saved = st.session_state.get("gmail_plan")
        if not saved or saved[0] != question:
            return
        planned = saved[1]
    st.caption(
        "Try “profile” for all seven tools. Review or change the selection before searching."
    )
    # Explicitly reset user edits when a new question or proposal arrives.
    state = (question, tuple(planned))
    if st.session_state.get("gmail_last") != state:
        st.session_state.gmail_last = state
        st.session_state.gmail_choices = planned
    selected = st.multiselect(
        "Fields to check",
        list(LOOKUPS),
        format_func=lambda k: LOOKUPS[k].title,
        key="gmail_choices",
    )
    label = st.text_input(
        "Optional custom text label",
        placeholder="Delivery status",
        help="Find labelled text such as Delivery status: Shipped. Letters only. Avoid sensitive labels.",
        key="gmail_label",
        max_chars=40,
    )
    a, b = st.columns(2)
    days = a.selectbox(
        "Look back (days)", [30, 90, 180, 365], index=1, key="gmail_days"
    )
    limit = b.selectbox(
        "Message limit per field", [3, 5, 10], index=1, key="gmail_limit"
    )
    try:
        plan = searches(selected, days, label)
    except ValueError as error:
        st.warning(str(error))
        return
    if not plan:
        st.session_state.pop("gmail_report", None)
        st.info("Choose a field above or enter a text label.")
        return
    signature = (state, tuple(plan.items()), limit)
    if st.session_state.get("gmail_signature") != signature:
        st.session_state.pop("gmail_report", None)
        st.session_state.gmail_signature = signature
    st.markdown(f"**Search preview · up to {len(plan) * limit} messages**")
    st.code(
        "\n".join(query for _, query in plan.values()), language=None, wrap_lines=True
    )
    st.caption(
        "Gmail receives these queries. Only inline text and HTML are analyzed locally. Attachments and images are skipped."
    )
    if st.button("Search Gmail", type="primary"):
        st.session_state.pop("gmail_report", None)
        try:
            with st.spinner("Checking the selected messages…"), Gmail(grant) as reader:
                st.session_state.gmail_report = scan(reader, plan, limit)
        except Expired as error:
            clear()
            st.session_state.gmail_notice = str(error)
            st.rerun()
        except MailError as error:
            st.error(str(error))
    if "gmail_report" in st.session_state:
        if st.button("Clear results"):
            st.session_state.pop("gmail_report")
            st.rerun()
        results(st.session_state.gmail_report)


def render():
    grant = st.session_state.get("gmail_grant")
    if grant and grant.expired:
        clear()
        st.session_state.gmail_notice = "Your Gmail session expired. Please reconnect."
        st.rerun()
    if notice := st.session_state.pop("gmail_notice", None):
        st.warning(notice)
    if grant:
        workspace(grant)
    elif login := st.session_state.get("gmail_login"):
        consent(login)
    else:
        setup()

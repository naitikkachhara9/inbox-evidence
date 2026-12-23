# Inbox Evidence

Ask about your own Gmail and review the evidence behind each candidate. This local Streamlit app has two independent modes. **My Gmail** uses a Google Desktop client and Gmail's read-only API. **Sample inbox** runs against a fixed fictional dataset without sign-in.

Try **Sample inbox** first. Ask for `car and card` and switch on the second vehicle. Two registrations disagree, so the agent withholds that field. The card ending remains visible with two dated sources.

In **My Gmail**, you can ask for a card ending, vehicle registration, policy expiry date, covered member count, city, subscription renewal date or flight number. The app shows the proposed queries before it reads a message. Each match links back to Gmail for review.

## Run locally

Use Python 3.12 on the same computer as your browser. Start from this directory.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8513
```

Open [Inbox Evidence](http://127.0.0.1:8513/) in Safari or Chrome. Gmail mode is for a trusted, single-user machine. Keep it bound to loopback. The Docker command below exposes only the sample experience.

## Connect a personal Gmail account

For a single-user project, use [Google’s Personal mode setup](https://console.cloud.google.com/auth/overview/personal). Choose a new project and **Desktop app**, select the AI agent option for agent use, and download the JSON. [Personal mode](https://support.google.com/cloud/answer/15544987) limits sign-in to the creator and cannot be converted to a multi-user project. [Enable Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) in that project. Keep the JSON outside the repository. Continue at step 5 below.

### Alternative setup for a project with test users

1. Create a [separate Google Cloud project](https://console.cloud.google.com/projectcreate) and [enable the Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) there.
2. Complete [branding](https://console.cloud.google.com/auth/branding) with your app name, support email and contact email. Choose **External** and leave the project in **Testing**. Under [Audience](https://console.cloud.google.com/auth/audience), add your own Gmail address as a test user.
3. In [Data Access](https://console.cloud.google.com/auth/scopes), add only `https://www.googleapis.com/auth/gmail.readonly`.
4. In [Clients](https://console.cloud.google.com/auth/clients), create a **Desktop app** OAuth client. Download its original JSON outside the project directory. Keep it private. The app accepts the installed client format. No manually registered callback URL or Gemini key is needed.
5. Select **My Gmail**, choose the JSON and click **Prepare Google sign-in**. Follow **Continue to Google** in a regular browser on this computer. Check the app name, test account and permission. After consent, return to the original tab and click **Finish sign-in** within five minutes.

Google documents the [Python setup](https://developers.google.com/workspace/gmail/api/quickstart/python), [consent configuration](https://developers.google.com/workspace/guides/configure-oauth-consent), [desktop callback](https://developers.google.com/identity/protocols/oauth2/native-app) and [scope restrictions](https://developers.google.com/workspace/gmail/api/auth/scopes). Public distribution requires a separate review of Google's restricted-scope requirements.

## First personal test

- Check the signed-in address. Start with “Which credit cards do I have?”, select **30 days** and **3 messages**, review the query and click **Search Gmail**.
- Compare a suffix and the matched words to the original email. The Gmail link opens the source in your browser. Opening an unread message in Gmail can change its read status.
- Ask about a vehicle or policy expiry. Try **profile** to select all seven tools, including covered member count, address city, subscription renewal date and flight number. For an extra text field, enter **Delivery status** to match a line such as `Delivery status: Shipped`.
- **Clear results** removes the report. **Disconnect** or switching to the sample clears the local connection. [Remove the app from Google](https://myaccount.google.com/connections) to revoke permission at the account level.

## What the app reads

Google grants mailbox-wide read access. The app uses a temporary loopback callback, checks OAuth state and uses PKCE. It asks for online access, keeps the access token in session memory and writes no token file. Reloading can end a session. Sign in again after expiry. The only Gmail read on connecting is your profile email address.

After you approve a search, each selected field runs one bounded query for 3, 5 or 10 messages in a 30–365 day window. The app deduplicates fetches in that scan. It parses inline plain text or HTML locally. Gmail can include inline data in the response. The app ignores files, never requests separate attachments and does not load external HTML resources. Large responses, malformed messages and unsupported parts may be skipped. The first 160,000 characters of normalized text are eligible. It retains matched snippets, the date, sender domain, line and message ID in session memory. No mailbox export or background synchronization runs.

These are format-based candidates. A sender domain is unverified. Multiple dates show repetition, not confidence in ownership. A policy date can refer to an old policy. City or household disagreements are flagged. A manual Gmail sign-in and card-ending search worked on one account. The automated suite uses synthetic data. Coverage, sender authenticity and accuracy across real inboxes remain unmeasured. PDF-only statements, ambiguous prose and unsupported templates can yield no match. Use only non-sensitive text labels. The custom tool limits values to short text and blocks common sensitive labels.

The default planner uses local keywords. Set `GOOGLE_API_KEY` explicitly before running Streamlit to enable optional Gemini tool suggestions. Only your typed question goes to the model when requested. The model cannot supply search arguments or execute a Gmail call. Email contents never go to Gemini. The local portfolio launcher disables provider keys.

## Checks

```sh
.venv/bin/python -m pytest -q
.venv/bin/python evaluate.py
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Tests use a real local callback with simulated Google responses, synthetic MIME payloads and a Streamlit sign-in through disconnect. No real Google credentials are required. The evaluator measures the sample inbox only.

## Sample inbox

Try **car and card**, then enable the second vehicle. The vehicle tool now withholds its answer while the card tool still returns a supported four-digit suffix. Inspect the trace to see why an advertisement and a quoted instruction were rejected.

```mermaid
flowchart LR
  Query --> Plan[Select only requested tools]
  Plan --> Tools[Registration, statement, household, city]
  Fixtures --> Tools
  Tools --> V[Verify line and exact value]
  V --> R[Resolve freshness and conflicts]
  R --> Output[Evidence or abstention]
```

### Sample rules

The planner and tools are deterministic. Free text in messages never selects an action. Each tool has its own permitted source, message type and freshness window. Only explicit labelled lines are eligible. Multiple distinct registrations cause abstention. A newer profile update can supersede a city, but a tie produces a conflict. Evidence strength counts distinct supporting dates and has no probabilistic interpretation. Household coverage is a count on a fictional plan, not a family tree.

### Sample evaluation

The 13 hand-written scenarios cover 16 field decisions, including abstentions. All 13 tool sets and 16 decisions matched the fixtures, with zero unsupported values or paid model calls. Re-run the evaluator to measure median latency on your machine. This suite measures the fixed vocabulary and templates only. Sender strings are simulated, not authenticated. Natural email, spoofing and arbitrary prompt injections require separate evaluation before any real-world use.

```bash
docker build -t inbox-evidence .
docker run --rm -p 127.0.0.1:8501:8501 inbox-evidence
```

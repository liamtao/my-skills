# Weekly Gmail drafts · Test 7 layout

Keep OAuth files, plans, draft data and source code out of Pages and Git. Never send mail.

## Choose the operation

1. Follow [delivery.md](delivery.md) for approval and publication. A request to update an approved draft does not require repeating the report review. Use the existing private **A2B2 Weekly Draft API** for read-only preflight. Use the Gmail REST API with raw MIME for all writes. Routine revisions need no Apps Script changes, Apps Script redeployment or new OAuth setup.
2. Confirm Gmail `get_profile` is `ben@a2b2.ai`. Search drafts and sent mail with `{in:drafts in:sent} subject:"<exact subject>"`. Check actual subjects and paginate `list_drafts` to match the draft. For self-tests use a separate folder, Ben alone, no Cc, and the same `--test-number N` throughout. Choose an unused number for a new test.
3. A new draft requires an explicit creation request and no match. An update requires an explicit update request and one matching DRAFT. Stop on ambiguous matches, missing or discarded targets, a sent message with the same exact subject, or a different known draft ID. If the Gmail connector is unavailable, report the blocker. Never fall back to creating another draft.

## Update an existing draft

Use the original draft ID and its latest message ID. Reconcile the latest Gmail full and raw bodies, attachment bytes, headers, manual edits and recipients before generating files. Preserve changes Ben made in Gmail, including removed Cc recipients. For a recipient mismatch reconcile the local delivery configuration with the approved current addresses. Stop on unexpected parts, conflicting changes, or Bcc. Keep a private copy of the reviewed local package before preflight, which regenerates the EML and Markdown. Run from the approved report folder.

```sh
skill="$HOME/.agents/skills/ben-a2b2-weekly-design-report"
url="$(cat deployment-url.txt)"
python3 -B "$skill/scripts/deliver.py" --verify "$url" --check-api
```

Require `verified` with the expected byte counts. For self-tests keep the same `--test-number N` on every deliver.py invocation. Reuse the existing deployment when the report is unchanged. For a revision merge manual edits into both text alternatives in local `email-draft.eml`, preserving all approved recipients and reply headers. For a link-only change check that only the deployment URL changed in the bodies and Markdown, with identical PNG bytes. If the complete package already matches, skip the write.

Re-list drafts immediately before writing. If the latest message changed, read and reconcile again. Choose **one** operation.

```sh
# Existing report with a broken cover. Reuse the current Gmail bodies and recipients.
uv run --no-project "$skill/scripts/gmail_draft.py" --update "$draft_id" --expected-message "$message_id" --cover-only

# Revised report. Use the reconciled EML, local cover and Markdown.
uv run --no-project "$skill/scripts/gmail_draft.py" --update "$draft_id" --expected-message "$message_id"
```

The script checks the signed-in mailbox, exact subject, IDs, recipients and current draft, then uses PUT on the original draft. It refuses to create a replacement. For an uncertain response, re-list and read the current message before considering a retry. Never use a structured connector rewrite for a linked cover. It cannot supply the PNG part's custom attachment header. Never redeploy Apps Script to update a draft.

## Create a new draft

Only after explicit approval and a unique subject check, run once in the approved folder. Use a separate directory and add `--test-number N` for an approved Ben-only test. A production subject requires its own explicit approval.

```sh
skill="$HOME/.agents/skills/ben-a2b2-weekly-design-report"
url="$(cat deployment-url.txt)"
python3 -B "$skill/scripts/deliver.py" --verify "$url" --draft
```

After preflight the helper POSTs one Gmail draft and reads it back. Record both draft and message IDs. On failure recheck drafts and sent mail before any retry. Never paste or import the EML into Gmail.

## Verify the saved draft

1. Re-list and check the original draft ID, thread, exact subject, To/Cc, empty Bcc and DRAFT label. Read the latest message in full and raw formats. Check both bodies for manual edits, approved summary, the polite pointer to the Markdown attachment for Ashok and no plan details or stale URLs.
2. Run `uv run --no-project "$skill/scripts/gmail_draft.py" --verify "$draft_id"`. The PNG uses one unique `ii_…` value in `X-Attachment-Id`, `Content-ID: <ii_…>` and the linked image's `src="cid:ii_…"`. The 600 px image stays alone in a presentation table cell. Both the image and **Read report** must link to the approved deployment. Compare the PNG and the separate Markdown attachment byte for byte. Gmail may relabel the same .md file as text/x-markdown. Never attach report.html. The legacy `cid:cover` string inside the private Apps Script preflight is only a placeholder for checking the layout.
3. Open the saved draft in the correct Gmail web account, wait for the actual cover to load, save and close, then reload and reopen. Recheck the current message by draft ID after closing. Confirm image dimensions, both links, identifiers and attachment bytes again. If no autosave happened, distinguish a simple reopen from verified persistence across a rewrite. A fresh API read alone missed cover loss on Sprint 20. For changes to the MIME writer use an explicitly authorized test draft first. Exercise recipient and body edits across three save and reopen cycles, restoring the test address and text. Never change production recipients to run a test.
4. Return the latest Gmail display link, verified recipients and limits. Never send. A stored draft check cannot establish recipient-side rendering.

## Recover authorization only when needed

Use this only for missing or revoked credentials. For project permission errors check the work account, deployment access/version, matching Cloud project, API enablement and Workspace restrictions first.

Run `uv run --no-project "$skill/scripts/remote_draft.py" --login` in an independent Terminal that stays open during consent. For an agent-led handoff on this Mac, start the same one-shot login in a detached session so the loopback listener survives the chat turn. Keep this separate from draft creation.

```sh
skill="$HOME/.agents/skills/ben-a2b2-weekly-design-report"
auth="$(mktemp -d /tmp/a2b2/weekly-oauth.XXXXXXXX)"
/usr/bin/screen -dmS "${auth##*/}" /bin/sh -c '
  umask 077
  exec env PYTHONUNBUFFERED=1 "$1" run --no-project "$2" --login >"$3/login"
' sh "$(command -v uv)" "$skill/scripts/remote_draft.py" "$auth"
```

Take the first line privately from the login output. Check the 127.0.0.1 listener with lsof without requesting its URL. Open the Google authorization link in Ben’s Work profile, then hand over consent to Ben. GmailApp requests full Gmail access. The code only checks and saves drafts. Never print OAuth URLs, request callback codes or copy tokens into chat. The listener expires after two hours. A refused connection requires a fresh login. Discard the expired link. Confirm `Authorized ben@a2b2.ai`, delete only the temporary login output and its empty directory, then run `--check-api` before resuming. Do not set up a recurring login job.

## Setup on a new Mac or replacement project


1. As ben@a2b2.ai, create a dedicated standard Google Cloud project within the company organization. Enable the Apps Script API (script.googleapis.com) and Gmail API (gmail.googleapis.com) in that project. The raw writer reuses the existing Gmail scope and Keychain grant. Configure Google Auth Platform for an Internal audience, Ben as support and developer contact. Create an OAuth client of type Desktop app in this project. Save its original JSON privately as ~/.config/a2b2/weekly-design-report/client.json (directory mode 700, file 600). Do not use gcloud’s login, a service account or a public web app.
2. Create a new private standalone Apps Script owned by Ben. Use only scripts/draft.gs from this skill, without any weekly data. In Project Settings link the same standard Cloud project using its project number. Deploy as **API executable** with access **Only myself**. Store its deployment ID in ~/.config/a2b2/weekly-design-report/deployment-id (one line). This is the ID for scripts.run, not the OAuth client ID or the Cloud project number. Deploy a new version only for approved changes to the server contract, then run `--check-api`. Gmail draft updates do not require a deployment. The caller uses devMode=false.
3. Install uv and follow the authorization steps above. For retirement revoke access in Ben’s Google account and remove the Keychain entry named “A2B2 Design Weekly Apps Script”.

Google references: [API executable](https://developers.google.com/apps-script/api/how-tos/execute), [scripts.run](https://developers.google.com/apps-script/api/reference/rest/v1/scripts/run), [GmailApp](https://developers.google.com/apps-script/reference/gmail/gmail-app).

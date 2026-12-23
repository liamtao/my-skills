# /// script
# requires-python = ">=3.10"
# dependencies = ["google-auth-oauthlib>=1.2,<2", "keyring>=25,<27"]
# ///
"""Run the private Apps Script preflight only. No browser or interactive login during delivery."""
import argparse
import json
import os
from pathlib import Path
import sys

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import AuthorizedSession
from requests.exceptions import RequestException
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from keyring.backends.macOS import Keyring

ROOT = Path.home() / ".config/a2b2/weekly-design-report"
USER = "ben@a2b2.ai"
SCOPES = ["https://mail.google.com/", "https://www.googleapis.com/auth/script.external_request",
          "https://www.googleapis.com/auth/userinfo.email", "openid"]
SERVICE = "A2B2 Design Weekly Apps Script"
TOKEN_URI = "https://oauth2.googleapis.com/token"


def main():
    parser = argparse.ArgumentParser()
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--login", action="store_true")
    action.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not (ROOT / "client.json").exists():
        sys.exit("Desktop OAuth setup needed. See references/apps-script.md")
    config = json.loads((ROOT / "client.json").read_text())
    client = config["installed"]
    keychain = Keyring()
    if args.login:
        flow = InstalledAppFlow.from_client_config(config, SCOPES, autogenerate_code_verifier=True)
        # Google can return the email alias alongside userinfo.email. Check the grant explicitly.
        os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
        creds = flow.run_local_server(host="127.0.0.1", port=0, open_browser=False,
                                      login_hint=USER, prompt="consent", timeout_seconds=7200,
                                      authorization_prompt_message="{url}")
        granted = set(creds.granted_scopes or creds.scopes or [])
        if not set(SCOPES).issubset(granted) or granted - set(SCOPES) - {"email"}:
            sys.exit("Unexpected Google permissions. Credentials not saved.")
        profile = AuthorizedSession(creds).get("https://www.googleapis.com/oauth2/v2/userinfo", timeout=20)
        if not profile.ok or profile.json().get("email", "").lower() != USER or not creds.refresh_token:
            sys.exit("Wrong account or missing offline access. Credentials not saved.")
        keychain.set_password(SERVICE, USER, creds.refresh_token)
        print("Authorized", USER)
        return

    if not (ROOT / "deployment-id").exists():
        sys.exit("Missing API executable deployment ID. See references/apps-script.md")
    deployment = (ROOT / "deployment-id").read_text().strip()
    refresh = keychain.get_password(SERVICE, USER)
    if not refresh:
        sys.exit("No Apps Script credentials in Keychain. Run --login.")
    creds = Credentials(None, refresh_token=refresh, token_uri=TOKEN_URI,
                        client_id=client["client_id"], client_secret=client["client_secret"])
    mail = json.load(sys.stdin)
    request = {"function": "createWeeklyDraft", "parameters": [mail, True], "devMode": False}
    result = AuthorizedSession(creds).post(
        f"https://script.googleapis.com/v1/scripts/{deployment}:run",
        json=request, timeout=100, allow_redirects=False)
    if creds.refresh_token != refresh:
        keychain.set_password(SERVICE, USER, creds.refresh_token)
    if not result.headers.get("Content-Type", "").startswith("application/json"):
        sys.exit(f"Unexpected Apps Script response ({result.status_code}). Check drafts before retrying.")
    data = result.json()
    if "error" in data:
        error = data["error"]
        detail = next((d["errorMessage"] for d in error.get("details", []) if "errorMessage" in d), None)
        sys.exit(f"Apps Script {result.status_code}: {detail or error.get('message')}")
    print(json.dumps(data["response"]["result"]))


if __name__ == "__main__":
    try:
        main()
    except RefreshError:
        sys.exit("Google authorization failed. Run --login as Ben to reconnect.")
    except RequestException:
        sys.exit("Google request failed. Check Gmail drafts before retrying.")

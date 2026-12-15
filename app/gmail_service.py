"""Real Gmail OAuth 2.0 integration (read, search, draft, and approval-gated send)."""

from __future__ import annotations

import base64
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from app.config import DATA_DIR

GMAIL_CLIENT_SECRET_PATH = DATA_DIR / "gmail_client_secret.json"
GMAIL_TOKEN_PATH = DATA_DIR / "gmail_token.json"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
]


def save_client_secret_json(raw_json: str) -> dict[str, Any]:
    """Save user-provided Google OAuth Desktop client_secret.json content."""
    import json

    parsed = json.loads(raw_json)
    if "installed" not in parsed and "web" not in parsed:
        raise ValueError("Invalid Google OAuth client secret JSON (missing 'installed' or 'web' section).")
    GMAIL_CLIENT_SECRET_PATH.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(GMAIL_CLIENT_SECRET_PATH)}


def gmail_status() -> dict[str, Any]:
    """Return actual Gmail OAuth configuration and token state."""
    has_secret = GMAIL_CLIENT_SECRET_PATH.exists()
    has_token = GMAIL_TOKEN_PATH.exists()
    email_addr = ""
    connected = False
    error = None

    if has_token:
        try:
            service = _get_gmail_service()
            profile = service.users().getProfile(userId="me").execute()
            email_addr = profile.get("emailAddress", "")
            connected = True
        except Exception as exc:
            error = str(exc)

    return {
        "has_client_secret": has_secret,
        "has_token": has_token,
        "connected": connected,
        "email": email_addr,
        "error": error,
    }


def _get_gmail_service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = None
    if GMAIL_TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(GMAIL_TOKEN_PATH), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        GMAIL_TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    if not creds or not creds.valid:
        raise RuntimeError("Gmail is not authenticated yet. Run OAuth connect first.")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def start_oauth_connect() -> dict[str, Any]:
    """Launch real Google OAuth local server flow in user's browser."""
    if not GMAIL_CLIENT_SECRET_PATH.exists():
        return {
            "ok": False,
            "error": "No Google OAuth client_secret.json configured. Paste or upload your Google Cloud OAuth Desktop JSON first.",
        }
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(GMAIL_CLIENT_SECRET_PATH), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True)
    GMAIL_TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    return gmail_status()


def disconnect_gmail() -> dict[str, Any]:
    if GMAIL_TOKEN_PATH.exists():
        GMAIL_TOKEN_PATH.unlink()
    return {"ok": True}


def search_gmail(query: str = "in:inbox", max_results: int = 15) -> dict[str, Any]:
    try:
        service = _get_gmail_service()
        res = service.users().messages().list(userId="me", q=query, maxResults=min(50, max_results)).execute()
        msgs = []
        for item in res.get("messages", []):
            detail = service.users().messages().get(
                userId="me",
                id=item["id"],
                format="metadata",
                metadataHeaders=["From", "To", "Subject", "Date"],
            ).execute()
            headers = {h["name"]: h["value"] for h in detail.get("payload", {}).get("headers", [])}
            msgs.append({
                "id": item["id"],
                "thread_id": detail.get("threadId", ""),
                "from": headers.get("From", ""),
                "to": headers.get("To", ""),
                "subject": headers.get("Subject", "(No Subject)"),
                "date": headers.get("Date", ""),
                "snippet": detail.get("snippet", ""),
            })
        return {"ok": True, "messages": msgs}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "messages": []}


def create_gmail_draft(to_email: str, subject: str, body: str) -> dict[str, Any]:
    try:
        service = _get_gmail_service()
        msg = EmailMessage()
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        draft = service.users().drafts().create(userId="me", body={"message": {"raw": encoded}}).execute()
        return {"ok": True, "gmail_draft_id": draft.get("id", "")}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def send_gmail_message(to_email: str, subject: str, body: str) -> dict[str, Any]:
    try:
        service = _get_gmail_service()
        msg = EmailMessage()
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        sent = service.users().messages().send(userId="me", body={"raw": encoded}).execute()
        return {"ok": True, "gmail_message_id": sent.get("id", "")}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

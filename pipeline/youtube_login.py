"""Interactive desktop authorization. Never print or commit Google credentials."""
from pipeline import settings
from pipeline.settings_ui import store

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
TOKEN = "https://oauth2.googleapis.com/token"


def channel(session):
    result = session.get("https://www.googleapis.com/youtube/v3/channels",
                         params={"part": "snippet", "mine": "true"}, timeout=25)
    result.raise_for_status()
    handle = settings.load()["brand"]["youtube_handle"].casefold()
    items = result.json().get("items", [])
    if len(items) != 1 or items[0]["snippet"].get("customUrl", "").casefold() != handle:
        raise ValueError("The authorized channel does not match the configured YouTube handle")
    return items[0]["id"]


def login():
    from google_auth_oauthlib.flow import InstalledAppFlow

    settings.load()
    client = {"client_id": settings.secret("YOUTUBE_CLIENT_ID"),
              "client_secret": settings.secret("YOUTUBE_CLIENT_SECRET"),
              "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": TOKEN}
    flow = InstalledAppFlow.from_client_config({"installed": client}, SCOPES, autogenerate_code_verifier=True)
    credentials = flow.run_local_server(host="127.0.0.1", port=0, prompt="select_account consent",
                                       authorization_prompt_message="", timeout_seconds=900,
                                       success_message="Return to The Why Ledger to check authorization.")
    if not credentials.refresh_token:
        raise RuntimeError("Google did not issue an offline grant")
    from google.auth.transport.requests import AuthorizedSession
    with AuthorizedSession(credentials) as session:
        try:
            channel(session)
        except ValueError:
            raise SystemExit("Channel mismatch. No new token saved.")
    if not store.update_env({"YOUTUBE_REFRESH_TOKEN": credentials.refresh_token}).ok:
        raise RuntimeError("Could not save the YouTube authorization")
    print("YouTube authorization saved.")


if __name__ == "__main__":
    try:
        login()
    except Exception as exc:
        raise SystemExit(f"YouTube authorization failed ({type(exc).__name__}).") from None

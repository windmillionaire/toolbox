"""Tiny Cloud Run gate that verifies Google Sign-In allowlist before waking devbox."""
from __future__ import annotations

import os

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from google.auth.transport import requests as google_requests
from google.cloud import compute_v1
from google.oauth2 import id_token
from pydantic import BaseModel

app = FastAPI(title="Study Studio Wake Gate", docs_url=None, redoc_url=None)

GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
ALLOWED_EMAILS = frozenset(
    e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip()
)
GCP_PROJECT = os.environ.get("DEVBOX_PROJECT", "cwright-devbox")
GCP_ZONE = os.environ.get("DEVBOX_ZONE", "us-central1-a")
GCP_INSTANCE = os.environ.get("DEVBOX_INSTANCE", "devbox")
STUDY_URL = os.environ.get("STUDY_URL", "https://study.cwright.esq").rstrip("/")


class WakeRequest(BaseModel):
    credential: str


@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>Wake Study Studio</title>
  <script src="https://accounts.google.com/gsi/client" async defer></script>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
    body {{ min-height: 100dvh; margin: 0; display: grid; place-items: center; padding: 1.5rem; }}
    main {{ max-width: 380px; width: 100%; border: 1px solid #8884; border-radius: 14px; padding: 2rem; text-align: center; }}
    #slot {{ display: flex; justify-content: center; margin: 1.25rem 0; }}
    #status {{ min-height: 1.5em; opacity: 0.85; }}
  </style>
</head>
<body>
  <main>
    <h1>Study Studio is asleep</h1>
    <p>Sign in with your Google account to wake the server (~20 seconds).</p>
    <div id="slot"></div>
    <p id="status"></p>
  </main>
  <script>
    const status = document.getElementById("status");
    const STUDY_URL = {STUDY_URL!r};
    async function pollReady() {{
      for (let i = 0; i < 40; i++) {{
        try {{
          const r = await fetch("/api/ready");
          const d = await r.json();
          if (d.ready) {{
            status.textContent = "Ready! Redirecting…";
            window.location.href = STUDY_URL;
            return;
          }}
        }} catch {{}}
        await new Promise((r) => setTimeout(r, 2000));
      }}
      status.textContent = "Still starting up — refresh in a few seconds.";
    }}
    window.addEventListener("load", () => {{
      google.accounts.id.initialize({{
        client_id: {GOOGLE_OAUTH_CLIENT_ID!r},
        callback: async ({{ credential }}) => {{
          status.textContent = "Verifying and starting server…";
          const r = await fetch("/api/wake", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ credential }}),
          }});
          if (!r.ok) {{
            const d = await r.json().catch(() => ({{}}));
            status.textContent = d.detail || "Not authorized.";
            return;
          }}
          status.textContent = "Server waking up (~20s)…";
          pollReady();
        }},
      }});
      google.accounts.id.renderButton(document.getElementById("slot"), {{ theme: "outline", size: "large" }});
    }});
  </script>
</body>
</html>"""
    return HTMLResponse(html)


@app.post("/api/wake")
def wake(body: WakeRequest) -> dict[str, str]:
    try:
        info = id_token.verify_oauth2_token(
            body.credential, google_requests.Request(), GOOGLE_OAUTH_CLIENT_ID
        )
    except Exception as exc:
        raise HTTPException(status_code=403, detail="Invalid Google Sign-In token.") from exc
    email = str(info.get("email") or "").strip().lower()
    if info.get("email_verified") is not True or email not in ALLOWED_EMAILS:
        raise HTTPException(status_code=403, detail="Account is not on the allowlist.")

    client = compute_v1.InstancesClient()
    inst = client.get(project=GCP_PROJECT, zone=GCP_ZONE, instance=GCP_INSTANCE)
    if inst.status != "RUNNING":
        client.start(project=GCP_PROJECT, zone=GCP_ZONE, instance=GCP_INSTANCE)
    return {"status": inst.status}


@app.get("/api/ready")
def ready() -> dict[str, bool]:
    try:
        r = requests.get(f"{STUDY_URL}/healthz", timeout=3)
        return {"ready": r.status_code == 200}
    except requests.RequestException:
        return {"ready": False}

"""Tiny Cloud Run gate that verifies Google Sign-In allowlist before waking the host VM."""
from __future__ import annotations

import html as html_lib
import json
import os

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
GCP_PROJECT = os.environ.get("DEVBOX_PROJECT", "").strip()
GCP_ZONE = os.environ.get("DEVBOX_ZONE", "us-central1-a").strip()
GCP_INSTANCE = os.environ.get("DEVBOX_INSTANCE", "study-studio").strip()
STUDY_URL = os.environ.get("STUDY_URL", "").strip().rstrip("/")


class WakeRequest(BaseModel):
    credential: str


@app.get("/healthz")
def healthz() -> dict[str, bool]:
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def home() -> HTMLResponse:
    study_url_js = json.dumps(STUDY_URL)
    study_url_attr = html_lib.escape(STUDY_URL or "/", quote=True)
    client_id_js = json.dumps(GOOGLE_OAUTH_CLIENT_ID)
    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <title>Wake Study Studio</title>
  <script src="https://accounts.google.com/gsi/client" async defer></script>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, -apple-system, sans-serif; }}
    body {{ min-height: 100dvh; margin: 0; display: grid; place-items: center; padding: 1.5rem; }}
    main {{ max-width: 400px; width: 100%; border: 1px solid #8884; border-radius: 14px; padding: 2rem; text-align: center; }}
    h1 {{ margin: 0 0 0.5rem; font-size: 1.35rem; }}
    p {{ opacity: 0.85; line-height: 1.5; }}
    #slot {{ display: flex; justify-content: center; margin: 1.25rem 0; min-height: 44px; }}
    #status {{ min-height: 1.6em; font-weight: 500; }}
    a.open-link {{ display: inline-block; margin-top: 0.75rem; color: inherit; }}
  </style>
</head>
<body>
  <main>
    <h1>Study Studio is asleep</h1>
    <p>Sign in with your Google account to wake the server (~25 seconds).</p>
    <div id="slot"></div>
    <p id="status" role="status" aria-live="polite"></p>
    <a id="open-link" class="open-link" href="{study_url_attr}" hidden>Open Study Studio →</a>
  </main>
  <script>
    const statusEl = document.getElementById("status");
    const openLink = document.getElementById("open-link");
    const STUDY_URL = {study_url_js};
    const CLIENT_ID = {client_id_js};

    async function probeStudioHealth() {{
      try {{
        const r = await fetch(STUDY_URL + "/healthz", {{
          method: "GET",
          mode: "cors",
          cache: "no-store",
        }});
        if (r.ok) {{
          const data = await r.json().catch(() => ({{}}));
          return Boolean(data && data.ok);
        }}
      }} catch {{}}
      return false;
    }}

    async function pollReady() {{
      for (let i = 0; i < 45; i++) {{
        if (await probeStudioHealth()) {{
          statusEl.textContent = "Ready! Redirecting…";
          window.location.replace(STUDY_URL);
          return;
        }}
        try {{
          const r = await fetch("/api/vm-status", {{ cache: "no-store" }});
          if (r.ok) {{
            const d = await r.json();
            if (d.vm_status === "RUNNING") {{
              statusEl.textContent = "VM is running — waiting for Study Studio…";
            }} else if (d.vm_status) {{
              statusEl.textContent = `Starting VM (${{d.vm_status}})…`;
            }}
          }}
        }} catch {{}}
        await new Promise((r) => setTimeout(r, 2500));
      }}
      statusEl.textContent = "Still starting up — click below in a moment.";
      openLink.hidden = false;
    }}

    function initGoogle() {{
      if (!window.google?.accounts?.id) {{
        setTimeout(initGoogle, 200);
        return;
      }}
      window.google.accounts.id.initialize({{
        client_id: CLIENT_ID,
        callback: async ({{ credential }}) => {{
          statusEl.textContent = "Verifying and starting server…";
          const r = await fetch("/api/wake", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ credential }}),
          }});
          if (!r.ok) {{
            const d = await r.json().catch(() => ({{}}));
            statusEl.textContent = d.detail || "Not authorized.";
            return;
          }}
          statusEl.textContent = "Server waking up (~25s)…";
          pollReady();
        }},
      }});
      window.google.accounts.id.renderButton(document.getElementById("slot"), {{
        theme: "outline",
        size: "large",
        width: 280,
      }});
    }}

    (async () => {{
      if (await probeStudioHealth()) {{
        statusEl.textContent = "Study Studio is awake — redirecting…";
        window.location.replace(STUDY_URL);
        return;
      }}
      initGoogle();
    }})();
  </script>
</body>
</html>"""
    return HTMLResponse(html)


@app.post("/api/wake")
def wake(body: WakeRequest) -> dict[str, str]:
    if not GCP_PROJECT or not GCP_INSTANCE:
        raise HTTPException(status_code=500, detail="Wake gate VM settings are not configured.")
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


@app.get("/api/vm-status")
def vm_status() -> dict[str, str]:
    if not GCP_PROJECT or not GCP_INSTANCE:
        raise HTTPException(status_code=500, detail="Wake gate VM settings are not configured.")
    client = compute_v1.InstancesClient()
    inst = client.get(project=GCP_PROJECT, zone=GCP_ZONE, instance=GCP_INSTANCE)
    return {"vm_status": inst.status}

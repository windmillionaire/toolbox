---
trigger: always_on
description: Mandatory global safety, autofill-suppression, dark-mode Google Sign-In, and public-repo hygiene rules for Personal Toolbox.
---

# Personal Toolbox Mandatory Rules

## Secret Safety (Agent Installer & Operations)
- NEVER ask the user to paste `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, Sentry DSNs, `SYNC_TOKEN`, or Google OAuth JSON into chat.
- NEVER write secret values into `.setup/answers.json`, command-line arguments, or tracked files.
- NEVER read or print `.env` contents into chat; use `./setup.sh --agent doctor --json` for secret-free diagnostics and `./setup.sh --agent secrets --json` to open the one-shot `127.0.0.1` browser vault.

## Web App Forms & Inputs
- On all non-authentication web app `<form>` elements, set `autocomplete="off"`.
- On all non-authentication `<input>` and `<textarea>` elements (including dynamically created ones in JS), disable browser autofill and password-manager popups by setting:
  `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"`
- Only omit these attributes on genuine sign-in, password, or payment/address checkout forms (mark genuine auth forms with `data-auth-form="true"`).

## Google Sign-In Button in Dark Mode
- When embedding Google Identity Services `renderButton` on a page using `color-scheme: light dark`, style the container's iframe with `color-scheme: light; background: transparent;` and use `theme: window.matchMedia("(prefers-color-scheme: dark)").matches ? "filled_black" : "outline"` (updating live on `matchMedia` change events) so Chromium does not paint a white box/outline around the button.

## Public-Repo Hygiene
- Keep all personal domains, personal emails, GCP project IDs, Cloudflare Tunnel UUIDs, and credentials strictly in gitignored `.env`, `.setup/`, `data/`, or `/etc/` files — never in committed source code, docs, skills, or tests.

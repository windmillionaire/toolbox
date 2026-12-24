# Study Studio

Study Studio is a private, self-hosted study and research workbench for families, students, and individual learners, backed by sandboxed [Antigravity CLI (`agy`)](https://antigravity.google) containers.

If you have monthly Google AI Studio API credits (such as the developer credits included with Google AI Ultra) that mostly sit unused, Study Studio turns them into a clean, multi-user web app your household can actually use — on a laptop or a phone — with real Python math verification, photo-friendly exam review, first-class practice tests, and interactive HTML study tools.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="documentation/screenshots/workspace-dark.png">
  <img src="documentation/screenshots/workspace-light.png" alt="Study Studio three-pane desktop workspace showing topics, scoped practice tests and files, a KaTeX coaching conversation with Python SymPy verification steps, and an interactive Riemann Sum and Integral Explorer artifact">
</picture>

*Three-pane workspace: per-user topic sidebar, streaming chat with KaTeX math and transparent Python/tool verification steps, and an isolated interactive study tool pane.*

## What it does

- **Graded exam & homework photo review:** Snap photos from a phone (including iPhone HEIC/HEIF auto-conversion and EXIF orientation fixes) or upload PDFs, slides, and notes. The tutor reads the work, verifies algebra and derivations with Python (`sympy`, `numpy`, `scipy`, `matplotlib`, `pandas`), diagnoses the underlying conceptual gap, and coaches one question at a time.
- **First-class Practice Tests with handwritten photo grading:** Generate structured practice tests tailored to the conversation and student level. Answer keys and rubrics stay hidden server-side until submission, free-response questions accept photos of handwritten notebook work, and graded results show strengths, focus areas, worked KaTeX solutions, and one-click targeted follow-up tests.
- **Interactive HTML study tools with live chat awareness:** Visualizers, flashcards, error breakdowns, and formula explorers run in a separate origin with zero build step. A lightweight `postMessage` bridge lets buttons inside a tool ask follow-up questions and automatically shares the student's current slider/tab/quiz state with the tutor on the next message.
- **Per-topic study levels:** Choose between `Elementary`, `Jr High / Middle School`, `High School`, `College`, and `Grad / Research` per topic (remembered per user and adjustable mid-conversation) so vocabulary, rigor, and practice tests match the student.
- **Household allowlist & usage tracking:** Gate sign-in with Google Identity Services and an email allowlist (`ADMIN_EMAILS` / `MEMBER_EMAILS`), isolate every user's workspaces and files on disk, inspect monthly token and estimated API cost totals from the admin **Usage** dialog, and optionally set a per-member monthly token soft cap.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="documentation/screenshots/practice-test-dark.png">
  <img src="documentation/screenshots/practice-test-light.png" alt="Study Studio graded practice test view showing an 83% score banner, strengths and focus-next badges, targeted follow-up buttons, and Question 1 with KaTeX math and tutor feedback">
</picture>

*First-class Practice Tests: answer keys stay hidden until submitted, free-response questions support handwritten work photos, and graded results surface weak areas for targeted follow-up tests.*

<details>
<summary>Mobile screenshot (phone-friendly chat, Study Tool, and camera upload layout)</summary>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="documentation/screenshots/mobile-dark.png">
    <img src="documentation/screenshots/mobile-light.png" width="360" alt="Study Studio mobile layout showing the segmented Chat/Study Tool/Files bar, KaTeX math explanation, and Photo/File upload composer">
  </picture>
</p>

</details>

## What You Need & Rough Costs

Study Studio does **not** need a GPU — any Linux machine with **4 GB+ RAM** and Docker works. For phone/remote HTTPS access, you also want a domain (~$10/year) + a free Cloudflare account (for Cloudflare Tunnel) and a Google account (for free basic Google Sign-In + Google AI Studio API key).

| Hosting option | Rough hosting cost | Best for |
| :--- | :--- | :--- |
| **Spare home computer / mini PC** + free Cloudflare Tunnel | **~$0/mo** *(~$1–$3/mo power + ~$10/yr domain)* | Always instant, zero cloud billing, no router port forwarding. |
| **Always-on small cloud VPS** *(4 GB RAM Linux VM)* | **~$4–$12/mo** *(+ ~$10/yr domain)* | Simplest remote hosting, always instant. |
| **On-demand GCE VM + built-in [Toolbox Wake Portal](../../docs/WAKE_PORTAL.md)** *(optional)* | **~$2–$8/mo** *(+ ~$10/yr domain)* | Auto-stops after idle; wakes in ~25s on sign-in. |

- **AI usage cost:** If you already have **Google AI Ultra**, its monthly Google AI Studio developer credits typically cover a whole household at **$0 incremental cost**. Without Ultra (pay-as-you-go Gemini API), expect roughly **~$0.02–$0.15 per study session** (~$5–$20/mo for active family use), with optional per-member monthly token caps and an admin Usage view.
- See [documentation/HOSTING_AND_COSTS.md](documentation/HOSTING_AND_COSTS.md) for the full breakdown and remote-VM setup notes.

## Installation

### Fastest path: Install with an AI Assistant (no secrets in chat)

If you use a local desktop or IDE AI assistant with tool execution (Claude, Codex, Antigravity, or Cursor), follow the [AI installation guide](documentation/INSTALL_WITH_AI.md). Paste this prompt into a fresh chat on the machine where you want Study Studio to run (home server or remote Linux VM):

```text
Help me install and configure Study Studio on this machine. Clone
https://github.com/windmillionaire/toolbox into a local folder, read
AGENTS.md and docs/INSTALL_WITH_AI.md (or apps/study-studio/documentation/INSTALL_WITH_AI.md
for standalone Study Studio), and follow the Assistant Playbook to walk me
through setup. Never ask me to paste API keys, secrets, or OAuth credentials in
chat.
```

How it works:
- Non-secret choices (local vs. custom domain, allowlisted emails, auth mode) go into an ignored `.setup/answers.json` file; `./setup.sh --agent` **rejects** any answers file containing secret-like keys or raw API keys (exit code `2`).
- Credentials (`GEMINI_API_KEY`, Google OAuth Web Client ID / JSON, optional Sentry DSNs) are entered directly in a temporary one-shot `127.0.0.1` browser vault that verifies your Gemini API key live, generates a 64-hex `APP_SECRET_KEY`, writes directly to `.env` (`chmod 600`), and shuts down immediately.
- `./setup.sh --agent doctor --json` verifies `.env` permissions, Docker image UID/GID alignment, sandbox network readiness, and server health without exposing secrets.
- Adding or removing a family member later is one command (or one chat message to your assistant):
  ```bash
  ./setup.sh --agent users add kid@gmail.com --json
  ```

### Interactive terminal setup

Prefer running setup directly in a terminal? On Linux, macOS, or Windows WSL2 with Python 3.12+ and Docker installed:

```bash
git clone https://github.com/windmillionaire/toolbox.git
cd toolbox
./setup.sh                # Unified Toolbox installer (select `study` or multiple apps)
# Or run Study Studio's standalone installer directly:
# cd apps/study-studio && ./setup.sh
```

Day-to-day operator commands:

```bash
./setup.sh users add kid@gmail.com   # Add a student/family member & restart
./setup.sh users list                # Show allowlisted admins and members
./setup.sh doctor                    # Secret-free health & config check
./setup.sh secrets                   # Rotate API key or OAuth Client ID via browser vault
./setup.sh build-image               # Rebuild sandbox container for host UID/GID
```

## Architecture & Security Model

Study Studio is designed for **private personal or family self-hosting** (there is no external control plane or hosted service):

- **Main Studio app (`127.0.0.1:8080` → `https://study.example.com`):** FastAPI app with Google Identity Services sign-in, strict email allowlist, CSRF origin checks, SQLite storage, HEIC/image upload pipeline, and SSE streaming turns.
- **Isolated Artifact Preview server (`127.0.0.1:8081` → `https://artifacts.example.com`):** Serves generated HTML artifacts and topic uploads from a **separate origin** with HMAC-signed scoped tokens and strict CSP (`frame-ancestors`, `nosniff`, `no-referrer`) so untrusted JS inside an artifact can never read the main session cookie or call Studio APIs.
- **Sandboxed Agent Runner (`study-agent:latest` on `study_sandbox_net`):** Runs each `agy` turn inside an unprivileged container (`--cap-drop=ALL`, `--security-opt=no-new-privileges`, 2 GiB RAM, 1.5 CPU, 256 PIDs) bound to only that topic's workspace. On Linux, `ops/setup-firewall.sh` blocks cloud metadata (`169.254.0.0/16`) and all RFC1918/host-bridge ranges from sandbox containers.
- **Two auth modes (`ADMIN_AUTH_MODE`):**
  - `api_key` *(recommended / simplest)*: both `admin` and `member` sessions use `GEMINI_API_KEY` (Google AI Studio / Ultra developer credits) with `"modelProvider": "gemini"` and isolated per-user `~/.gemini` state.
  - `antigravity`: `admin` sessions mount a dedicated Antigravity CLI state directory (`ADMIN_GEMINI_DIR`, default `~/.gemini-study-admin`), while `member` sessions use `GEMINI_API_KEY`.

### Optional Companion: Cloud VM Sleep/Wake & Live Allowlists

On an always-on home server, mini PC, or VPS, you only need Study Studio itself (plus Cloudflare Tunnel or another reverse proxy for HTTPS). If you host Study Studio (and optionally other apps) on an on-demand GCE VM that sleeps when idle and wakes on Google Sign-In, enable the built-in [Toolbox Wake Portal](../../docs/WAKE_PORTAL.md) and point `ALLOWLIST_FILE` in `.env` at the synced allowlist JSON (`{"admins": [...], "members": [...]}`) so user/role updates reload live without restarting `study-studio.service`.

## Development & Verification

```bash
.venv/bin/ruff check app installer tests
node --check app/static/markdown.js && node --check app/static/app.js
.venv/bin/pytest -v
```

Rebuild the sandbox container image manually (always matching your host UID/GID):

```bash
docker build \
  --build-arg HOST_UID=$(id -u) \
  --build-arg HOST_GID=$(id -g) \
  -f docker/agent.Dockerfile \
  -t study-agent:latest .
```

Run checks and restart `study-studio.service` after local code updates (and optionally record Sentry releases/deploys when `SENTRY_ORG` is set):

```bash
./ops/deploy.sh
```

## Maintenance & Contributions

This is a personal/family project shared publicly because it turned out nicely and there's no reason to keep it private. Maintenance is best-effort and I am not accepting pull requests:

- **Found a bug or hit a snag?** Please open a [GitHub issue](https://github.com/windmillionaire/toolbox/issues).
- **Want to add features or tailor it for your own setup?** Feel free to fork the repo and customize it however you like (MIT licensed).

## Security

Report suspected vulnerabilities privately via GitHub as described in [SECURITY.md](SECURITY.md).

## License

MIT License — see [LICENSE](LICENSE).

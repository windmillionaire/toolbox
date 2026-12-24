# Personal Toolbox

A private, self-hosted suite of six AI-powered web apps for individuals and households — with a unified secret-safe AI installer, bundled cross-agent skills, shared sandboxed Docker runtime, WAL-safe automated backups, and an optional on-demand Cloud Run Wake Portal.

Each app runs independently on its own localhost port with its own isolated SQLite database and `.env` — install just one app or all six, and switch seamlessly between the apps you have access to with the built-in `⊞` Suite Switcher.

---

## Fastest Path: Install & Customize with an AI Assistant

Paste this prompt into any local desktop or IDE coding agent with tool execution (Antigravity, Claude Code, Codex, or Cursor) on the machine where you want Toolbox to run:

```text
Clone https://github.com/windmillionaire/toolbox into a local folder, read
AGENTS.md and catalog.json, and tell me what apps and hosting/backup options I
can install and how to set them up. Never ask me to paste API keys, OAuth
credentials, secrets, or raw bank/financial CSV rows into chat.
```

What the assistant handles automatically:
- **Zero secrets in chat:** Non-secret choices go into a gitignored `.setup/answers.json` (the installer rejects any file containing secret-like keys or raw API keys with exit code `2`). Credentials (`GEMINI_API_KEY`, Google OAuth Web Client ID, optional `TIINGO_API_KEY`, optional Sentry DSNs) are entered **once** in a temporary `127.0.0.1` browser vault that validates your Gemini API key live, generates unique 64-hex `APP_SECRET_KEY`s per app, auto-wires cross-app tokens, writes `chmod 600` `.env` files, and shuts down immediately.
- **Bundled cross-agent skills:** `.agents/skills/` (also linked at `.claude/skills/`) ships `toolbox-install`, `toolbox-customize`, `toolbox-ux`, and `toolbox-hosting` so your assistant knows how to configure, customize, or even build a 7th app cleanly.
- **On-the-fly tailoring:** Use `./setup.sh customize inspect-csv <file> --json` to let your assistant write unit-tested local parsers for your exact banks, credit cards, or brokerages without seeing real transactions or causing `git pull` merge conflicts.

---

## What's Inside (`apps/`)

| Key | App | Port(s) | What It Does |
| :--- | :--- | :--- | :--- |
| `study` | [**Study Studio**](apps/study-studio/README.md) | `8080`, `8081` | Family/student AI tutor backed by Python math verification (`sympy`/`numpy`), photo-graded practice tests, and isolated interactive HTML study tools. |
| `travel` | [**Travel Planner**](apps/travel-planner/README.md) | `8090` | Collaborative multi-stage trip workbench (Destinations → Transit → Stays → Schedule) with voting boards, Leaflet maps, and an offline pocket itinerary PWA. |
| `portfolio` | [**Portfolio Planner**](apps/portfolio-planner/README.md) | `8100` | Privacy-first asset allocation, tax-aware rebalancing, What-If/flyer sizing, optional Tiingo/yfinance live quotes, and AI Portfolio Advisor. *(Optional live bridge to Spending Tracker.)* |
| `spending` | [**Spending Tracker**](apps/spending-tracker/README.md) | `8110` | Local CSV personal & business spending ledger, parallel AI merchant categorizer, duplicate detector, and AI Finance Advisor with drop-in custom bank parser hooks. |
| `health` | [**Health Tracker**](apps/health-tracker/README.md) | `8120` | Offline-capable PWA quick health logger, screenshot & lab PDF extractor (PII-scrubbed), lag-aware correlations, N-of-1 habits & experiments, and 90-day doctor summaries. |
| `focus` | [**Focus Lab**](apps/focus-lab/README.md) | `8130` | Timestamped focus/mood/energy/activity/medication notebook, 30-idea 7-day habit experiments deck, med-vs-no-med patterns, and AI Coach sidebar. |

Plus shared infrastructure in the same repository:
- **`suite/` + `./setup.sh`:** Multi-app installer, single-pass localhost secret vault, local or Wake-synced allowlist management, `doctor` diagnostics, offline CSV structure inspector, safe `update`, and WAL-safe `backup` / `restore`.
- **`docker/agent.Dockerfile` + `host/setup-firewall.sh`:** Shared unprivileged sandboxed `agy` container image and Linux `iptables` cloud-metadata/RFC1918 firewall.
- **`portal/` + `worker/` + `host/` (Optional):** Always-on Cloud Run Wake Gate & Allowlist Admin (`https://wake.example.com`), Cloudflare Worker 530→wake router, allowlist puller, and multi-app idle auto-shutdown for on-demand GCE VMs.

---

## Hosting Options & Rough Costs

All apps run without a GPU on any Linux machine with **4 GB+ RAM** and Docker:

| Hosting Option | Rough Cost | Best For |
| :--- | :--- | :--- |
| **Local trial (`127.0.0.1`)** | **$0** | Testing apps on your laptop/desktop before setting up a domain. |
| **Spare home computer / mini PC** + free Cloudflare Tunnel | **~$0/mo** *(~$1–$3/mo power + ~$10/yr domain)* | Always instant, zero cloud billing, zero router port forwarding, local allowlists with `⊞` Suite Switcher. |
| **Always-on small cloud VPS** *(4 GB RAM Linux VM)* | **~$4–$12/mo** *(+ ~$10/yr domain)* | Simplest remote hosting, always instant. |
| **On-demand GCE VM + built-in Wake Portal** | **~$2–$8/mo** *(+ ~$10/yr domain)* | Auto-stops after 45 min idle; wakes in ~25s on Google Sign-In; Cloud Run & CF Worker stay in free tiers. |

- **AI usage cost:** Works directly with a **Google AI Studio API key** (great for putting monthly Google AI Ultra developer credits to work at ~$0 incremental cost, or pay-as-you-go with optional per-member monthly token/USD caps).
- Full breakdown: [docs/HOSTING_AND_COSTS.md](docs/HOSTING_AND_COSTS.md).

---

## Day-to-Day CLI Commands

```bash
./setup.sh catalog                          # List all 6 apps & live status
./setup.sh                                  # Interactive setup (or --agent --answers .setup/answers.json --json)
./setup.sh doctor                           # Whole-suite secret-free health & config check
./setup.sh users add family@gmail.com       # Add a user to local allowlists (live reload, zero restart)
./setup.sh secrets                          # Rotate API key / OAuth Client ID via localhost browser vault
./setup.sh build-image                      # Rebuild shared sandbox Docker image matching host UID/GID
./setup.sh customize inspect-csv bank.csv   # Offline privacy-safe CSV schema inspector for custom parsers
./setup.sh backup                           # WAL-safe SQLite + uploads + toolbox config backup
./setup.sh restore --from <src> --dry-run   # Verify checksums & SQLite integrity before restoring
./setup.sh update                           # Pre-update backup -> git pull -> test -> restart
```

---

## Documentation

- [docs/INSTALL_WITH_AI.md](docs/INSTALL_WITH_AI.md) — Step-by-step AI Assistant installation playbook & `answers.json` reference
- [docs/CUSTOMIZATION.md](docs/CUSTOMIZATION.md) — Tailoring banks/credit cards, brokerages, categories, and building a 7th app
- [docs/BACKUPS.md](docs/BACKUPS.md) — WAL-safe backups & restore (GCS, `rclone`, `rsync`, local, optional `age` encryption)
- [docs/HOSTING_AND_COSTS.md](docs/HOSTING_AND_COSTS.md) — Hardware requirements, hosting tiers, and AI cost estimates
- [docs/WAKE_PORTAL.md](docs/WAKE_PORTAL.md) — Optional Cloud Run Wake Gate, Cloudflare Worker, and GCE VM host sync

---

## Development & Verification

```bash
# Root suite, Wake Portal, host sync, and Cloudflare Worker
.venv/bin/ruff check portal host suite tests
node --check portal/static/app.js && node --check portal/static/admin.js
.venv/bin/pytest -v
(cd worker && npm test)

# Any individual app under apps/<name>
(cd apps/spending-tracker && .venv/bin/ruff check app tests && .venv/bin/pytest -v)
```

---

## Maintenance & License

This is a personal/family project shared publicly because it turned out nicely and there's no reason to keep it private. Maintenance is best-effort and pull requests are not accepted — feel free to open a GitHub issue for bugs, or fork and tailor it however you like (MIT licensed — see [LICENSE](LICENSE)).

# Hosting Options, Prerequisites, and Rough Costs

All six Personal Toolbox apps are lightweight Python FastAPI + SQLite web servers (~50–80 MB RAM each at rest) that share a single ephemeral Docker sandbox image (`study-agent:latest` / `suite-agent:latest`, capped at 2 GiB RAM / 1.5 CPU per active AI turn). Because AI inference runs through Google's API, **no GPU is required**.

## Host Machine Requirements

- **OS:** Linux (Ubuntu 24.04 / Debian recommended for full `iptables` metadata firewall + `systemd`), macOS, or Windows WSL2.
- **Software:** Python 3.12+, Git, Docker Engine (or Docker Desktop), optionally `uv` (for fast virtualenv installs), `cloudflared` (for free HTTPS tunneling), and `gcloud` / `rclone` / `rsync` (for remote backups).
- **Resources:**
  - **1–3 apps:** 2 vCPU / **4 GB RAM** / 15 GB disk.
  - **All 6 apps:** 2 vCPU / **4–8 GB RAM** / 20–30 GB disk (all six idle Python servers combined use under ~500 MB RAM; most RAM headroom goes to concurrent Docker sandbox turns).

## Accounts & Services

1. **Google AI Studio API key** ([aistudio.google.com/apikey](https://aistudio.google.com/apikey)) — shared across all enabled apps. Ideal for putting monthly **Google AI Ultra** developer credits to work, or pay-as-you-go with per-member monthly token caps.
2. **Google account for Sign-In (free)** — one Google Identity Services Web OAuth Client ID shared across all apps (just list each enabled app's origin under *Authorized JavaScript origins*; basic `email`/`profile` sign-in needs no Google app verification review).
3. *(Optional, for phone/remote HTTPS)* **Domain name (~$10/year) + free Cloudflare account** for Cloudflare Tunnel (exposes `study.<domain>`, `spending.<domain>`, etc. over HTTPS with zero open router/VM ports).
4. *(Optional, for Portfolio Planner live market quotes)* Free personal **Tiingo API key** (falls back to `yfinance` automatically if omitted).

## Hosting Tiers & Rough Monthly Costs

| Setup | Rough Hosting Cost | Pros | Trade-offs |
| :--- | :--- | :--- | :--- |
| **Local single-machine (`127.0.0.1`)** | **$0** | Zero domain/cloud setup; optional `local_dev_bypass` for instant trial. | Accessible only on that machine. |
| **Home server / mini PC / spare Linux box** + free Cloudflare Tunnel | **~$0/mo** *(~$1–$3/mo power + ~$10/yr domain)* | Always instant, zero cloud billing, zero inbound firewall ports, local allowlists with `⊞` Suite Switcher. | Relies on home power & internet. |
| **Always-on small cloud VPS** *(Hetzner, DigitalOcean, Linode — 4–8 GB RAM)* | **~$4–$14/mo** *(+ ~$10/yr domain)* | Always instant, reliable uptime, simplest remote setup — no sleep/wake layer needed. | Flat monthly VM bill even when idle. |
| **On-demand GCE VM + built-in Wake Portal (`portal/` + `worker/`)** | **~$2–$8/mo** *(+ ~$10/yr domain)* | VM auto-stops after 45 min idle so you pay only for disk + active hours; Cloud Run, Cloudflare Worker, and small GCS backups stay in free/pennies tiers. | ~25-second wake screen when asleep; one-time GCP Cloud Run + CF Worker setup (see [WAKE_PORTAL.md](WAKE_PORTAL.md)). |

## Backup Storage Costs

All six apps' SQLite databases and uploaded files start around **10–50 MB** total and typically stay under 1–2 GB even after years of personal use:
- **Private versioned GCS bucket:** ~$0.02/GB/month (effectively pennies per year, even with 90 days of object version history).
- **`rclone` to Google Drive / Backblaze B2 / Cloudflare R2 / home NAS `rsync`:** $0 within existing storage quotas.

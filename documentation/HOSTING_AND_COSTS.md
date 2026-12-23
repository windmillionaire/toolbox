# Hosting Options, Prerequisites, and Rough Costs

Study Studio runs as two small Python web servers (`:8080` and `:8081`) plus
ephemeral Docker containers (`study-agent:latest`, capped at 2 GiB RAM / 1.5 CPU
per active turn). Because the AI inference happens via Google's API rather than
locally, you do **not** need a GPU — any modest Linux machine with **4 GB+ RAM**
and Docker works great.

## Everything You Need

### Accounts & services
1. **Google AI Studio API key** ([aistudio.google.com/apikey](https://aistudio.google.com/apikey))
   - If you already have **Google AI Ultra**, your subscription includes monthly
     Google AI Studio developer credits that Study Studio can put to work.
   - Otherwise, any pay-as-you-go Google AI Studio API key works (with optional
     per-member monthly token soft caps).
2. **Google account for Sign-In (free)**
   - Used to create a Google Identity Services Web OAuth Client ID (basic
     `email`/`profile` sign-in only — no app verification review required).
3. **A domain name (~$10/year) + free Cloudflare account** *(required for phone / remote HTTPS access)*
   - Study Studio needs two subdomains: `study.<yourdomain>` and
     `artifacts.<yourdomain>` (separate origin so generated HTML study tools
     cannot touch the main session cookie).
   - **Cloudflare Tunnel (`cloudflared`)** is free and exposes both subdomains
     over HTTPS without opening any inbound firewall ports on your home router
     or VM. (Any reverse proxy like Caddy or Nginx also works.)
   - *Optional:* If you only want to try Study Studio on a single computer at
     `http://127.0.0.1:8080`, you don't need a domain or Cloudflare at all.

### Host machine requirements
- **OS:** Linux (Ubuntu 24.04 / Debian recommended for full `iptables` metadata
  firewall + `systemd`), macOS, or Windows WSL2.
- **Software:** Python 3.12+, Git, Docker Engine (or Docker Desktop), and
  optionally `cloudflared`.
- **Resources:** 2 vCPU / **4 GB RAM** minimum (each active sandbox turn is
  capped at 2 GiB RAM, so 4 GB leaves headroom for the OS and concurrent turns)
  and ~10–20 GB disk (for the Docker image, uploaded photos/PDFs, and SQLite).

---

## Hosting Options & Rough Monthly Costs

| Setup | Rough Hosting Cost | Pros | Trade-offs |
| :--- | :--- | :--- | :--- |
| **Home server / mini PC / spare Linux box** *(always on + free Cloudflare Tunnel)* | **~$0/mo** *(~$1–$3/mo electricity + ~$10/yr domain)* | Always instant (zero wake delay), no cloud console, full hardware control, zero inbound router ports with Cloudflare Tunnel. | Depends on home internet/power; you keep one small machine running. |
| **Always-on small cloud VPS** *(e.g. Hetzner, DigitalOcean, Linode — 4 GB RAM Linux VM)* | **~$4–$12/mo** *(+ ~$10/yr domain)* | Always instant, reliable uptime, simplest remote setup — no sleep/wake layer needed. | Flat monthly VM bill even when idle. |
| **On-demand GCE VM + external [`wake-hub`](https://github.com/windmillionaire/wake-hub) portal & Worker** | **~$2–$8/mo** *(+ ~$10/yr domain)* | VM auto-stops after ~45 min idle so you only pay for disk (~$1.70–$4/mo) + active study hours; Cloud Run and Cloudflare Worker stay in free tiers. | ~25-second wake screen when asleep; maintained separately from Study Studio (GCP VM + IAM + Cloud Run + Cloudflare Worker). |

> **What `./setup.sh --agent` automates today:** The agent-assisted installer
> automates everything **on the host machine itself** (whether at home or on a
> remote Linux VPS/VM you connect to): `.env` + `0600` secret vault, Docker
> image build for your host UID/GID, sandbox firewall, systemd units,
> `cloudflared` config template, diagnostics (`doctor`), and adding/removing
> family emails (`users`). Provisioning a brand-new cloud VM, Cloudflare
> Tunnel, or an optional external wake portal (`wake-hub`) is done once in your
> cloud / Cloudflare account before running `./setup.sh --agent` on the host.

---

## AI / Model Usage Costs

Study Studio logs token usage and estimated API cost per turn and surfaces
monthly totals in the admin **Usage** dialog:

- **With Google AI Ultra (monthly AI Studio developer credits):** Typically
  **$0 incremental cost** for ordinary household study and homework use — the
  monthly developer credit pool covers dozens to hundreds of sessions depending
  on model choice.
- **Pay-as-you-go Gemini API key (without Ultra):**
  - Typical multi-turn homework / exam-photo coaching session: **~$0.02–$0.15**
    (prompt caching sharply reduces repeated context cost across turns in the
    same topic).
  - Typical generated + photo-graded Practice Test: **~$0.03–$0.12**.
  - Active family of 2–3 students using it several times a week: roughly
    **$5–$20/month** depending on whether you default to faster/lighter models
    or flagship reasoning tiers.
  - Set `MEMBER_MONTHLY_TOKEN_LIMIT` in `.env` if you want a hard monthly soft
    cap per member account.

---

## Running `./setup.sh --agent` on a Remote Linux VM

If you are installing Study Studio on a remote VPS or GCE VM over SSH:

1. Forward an SSH port or pass `--no-browser` when running `./setup.sh --agent`
   so you can open the temporary `127.0.0.1:<port>/vault/<token>` link in your
   local browser:
   ```bash
   # Either run on the remote box with --no-browser and forward the printed port:
   ssh -L <PORT>:127.0.0.1:<PORT> user@your-vm
   ```
   *(If you use VS Code Remote-SSH, Antigravity Remote, or Cursor Remote-SSH,
   localhost ports forward automatically and clicking the printed `127.0.0.1`
   vault URL opens straight in your laptop's browser.)*
2. Use `ops/generated/cloudflared-config.yml` to wire your Cloudflare Tunnel to
   `127.0.0.1:8080` (`study.<domain>`) and `127.0.0.1:8081`
   (`artifacts.<domain>`).
3. To add a new family member or student later, run:
   ```bash
   ./setup.sh --agent users add kid@gmail.com --json
   ```
   It updates `.env` and restarts `study-studio.service` automatically. (If you
   sync allowlists externally via `ALLOWLIST_FILE`, manage users in your
   external allowlist portal — Study Studio reloads changes automatically
   without restarting.)

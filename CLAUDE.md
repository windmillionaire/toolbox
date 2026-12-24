# Personal Toolbox (Claude Code Guide)

Read [`AGENTS.md`](AGENTS.md) first — it is the canonical entrypoint for this monorepo.

Bundled project skills live in [`.agents/skills/`](.agents/skills/) (also symlinked at `.claude/skills/`) and always-on rules live in [`.agents/rules/toolbox-rules.md`](.agents/rules/toolbox-rules.md):

- `toolbox-install` — Guided multi-app setup, secret-safe localhost browser vault, and diagnostics (`./setup.sh --agent`)
- `toolbox-customize` — Privacy-safe bank/broker CSV customization (`./setup.sh customize inspect-csv`), drop-in hooks, and adding new apps
- `toolbox-ux` — Editorial Jewel design tokens, `⊞` Suite Switcher, split-pane layout, zero-leak proposal streaming, and accessibility contract
- `toolbox-hosting` — Host architecture, localhost-only app contract, Cloudflare Tunnel, optional Wake Portal, and backups

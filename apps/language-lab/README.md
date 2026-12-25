# Language Lab

Language Lab is a private, self-hosted, mobile-first AI language learning PWA in the Personal Toolbox suite (`127.0.0.1:8140`).

## Features

- **Dialect-Asymmetric Profiles:** Separate spoken dialect (e.g., Mexican/neutral Spanish) from listening dialect (e.g., Spain/Barcelona Spanish), plus an optional secondary survival track (e.g., Catalan street signs & greetings) and a trip/goal countdown.
- **Offline-Capable FSRS-4.5 Flashcards:** Pure-Python FSRS spaced repetition with 5 card types (`recall`, `cloze`, `listen`, `speak`, `sign`), cached Gemini TTS audio (`Normal` & `Slow`), inline accent checks, and Wake-Portal-resilient offline review queuing.
- **Two-Pass Gemini Neon Accent Grader:** Direct Gemini API audio evaluation (supports iOS Safari `audio/mp4` and Chrome `audio/webm` natively):
  1. **Pass 1 (Blind Acoustic Listen):** Transcribes strictly what is heard without seeing the target text to eliminate LLM confirmation bias.
  2. **Pass 2 (Dialect-Aware Coach):** Grades real-world intelligibility (`Clear & Natural` → `Likely Misheard`), surfaces top 1–2 concrete mouth/stress fixes, suggests natural local phrasing, and updates your **Accent Trouble Log**.
  - Optional **Fast (`gemini-helium`)** toggle for rapid flashcard queues.
- **Curated YouTube Immersion & Shadowing:** Optional read-only YouTube Data API v3 search (`YOUTUBE_API_KEY`) + zero-key paste-any-URL support, on-demand Gemini native YouTube breakdowns (`[MM:SS]` key phrases, speech pace, dialect tags), embedded `youtube-nocookie.com` A–B loop shadowing, and one-tap **Mine to Flashcards**.
- **Sandboxed AI Tutor Drawer:** Runs `agy` in the shared Personal Toolbox Docker sandbox with zero-leak `language-proposal` cards (`add_cards`, `add_speak_drill`, `queue_videos`, `update_profile`).

## Development & Verification

```bash
.venv/bin/ruff check app tests
for f in app/static/*.js; do node --check "$f"; done
.venv/bin/pytest -v
```

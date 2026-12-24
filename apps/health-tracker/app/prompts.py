from __future__ import annotations

import json
import re
from typing import Any

_PROPOSAL_FENCE_RE = re.compile(r"```health-proposal[ \t]*(?:\r?\n|(?=\{))(.*?)```", re.DOTALL | re.IGNORECASE)


class StreamingProposalSanitizer:
    """Strips ```<fence_tag> ... ``` blocks and partial opening fences from live SSE streams."""

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str) -> None:
        self.fence_tag = fence_tag.strip().lower()
        self._marker = f"```{self.fence_tag}"
        escaped = re.escape(self.fence_tag)
        self._complete_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{))[\s\S]*?```",
            re.IGNORECASE,
        )
        self._open_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{|$))",
            re.IGNORECASE,
        )
        self._raw = ""
        self._emitted_len = 0
        self._last_event: tuple[bool, int, tuple[str, ...]] = (False, 0, ())

    @classmethod
    def _peek_title(cls, block: str) -> str:
        m = cls._TITLE_RE.search(block)
        if not m:
            return ""
        try:
            return str(json.loads(f'"{m.group(1)}"')).strip()
        except json.JSONDecodeError:
            return m.group(1).strip()

    def _sanitize(self, *, is_final: bool = False) -> tuple[str, dict[str, Any] | None]:
        titles: list[str] = []
        pending = 0
        building = False

        def _strip_complete(match: re.Match[str]) -> str:
            nonlocal pending
            pending += 1
            t = self._peek_title(match.group(0))
            if t:
                titles.append(t)
            return ""

        cleaned = self._complete_re.sub(_strip_complete, self._raw)
        open_m = self._open_re.search(cleaned)
        if open_m:
            tail = cleaned[open_m.start() :]
            t = self._peek_title(tail)
            if t:
                titles.append(t)
            cleaned = cleaned[: open_m.start()]
            building = True
            pending += 1
        elif not is_final:
            lower = cleaned.lower()
            max_len = min(len(self._marker), len(cleaned))
            for k in range(max_len, 0, -1):
                if self._marker.startswith(lower[-k:]):
                    cleaned = cleaned[: len(cleaned) - k]
                    if k >= min(6, len(self._marker)):
                        building = True
                    break

        ev_sig = (building or pending > 0, pending, tuple(titles))
        proposal_event: dict[str, Any] | None = None
        if ev_sig != self._last_event:
            prev_active = self._last_event[0]
            self._last_event = ev_sig
            if ev_sig[0]:
                proposal_event = {
                    "building": True,
                    "count": max(1, pending),
                    "titles": list(titles),
                }
            elif prev_active:
                proposal_event = {
                    "building": False,
                    "count": 0,
                    "titles": [],
                }
        return cleaned, proposal_event

    def feed_chunk(self, chunk: str) -> tuple[str, dict[str, Any] | None]:
        """Incremental mode: returns (safe_delta_text, proposal_building_event_or_None)."""
        if not chunk:
            return "", None
        self._raw += chunk
        safe, event = self._sanitize(is_final=False)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta, event

    def flush_chunk(self) -> str:
        """Incremental mode end-of-stream flush for any non-proposal held-back backticks."""
        safe, _ = self._sanitize(is_final=True)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta

    def feed_snapshot(self, accumulated: str) -> tuple[str, dict[str, Any] | None]:
        """Cumulative mode: returns (safe_accumulated_text, event_or_None)."""
        self._raw = accumulated or ""
        return self._sanitize(is_final=False)


def build_omni_parse_prompt(
    *,
    text: str,
    default_date: str,
    default_occurred_at: str,
    timezone: str,
    units: str,
    active_meds: list[dict[str, Any]],
    has_image: bool,
    image_filename: str = "",
    has_lab_text: bool = False,
    lab_text: str = "",
    pdf_filename: str = "",
) -> str:
    meds_list = ", ".join(f"{m['name']} ({m.get('dose', '')})".strip() for m in active_meds[:20]) or "None saved"
    media_instructions = ""
    if has_image and image_filename:
        media_instructions = (
            f"\n## Attached Image / Screenshot\n"
            f"An image is saved at `/workspace/{image_filename}`. Use your file-reading tool to inspect it carefully!\n"
            f"- If it is a workout screenshot (Apple Fitness, Peloton, Strava, Garmin, etc.), extract an `activity` entry with title, duration_min, distance_mi, active_kcal, avg_hr, intensity, and date/time if visible.\n"
            f"- If it is a sleep tracker screenshot (Apple Sleep, Oura, Whoop, Fitbit, Garmin), extract a `sleep` vital with sleep_hours, sleep_quality (1-5), bedtime, wake_time, awakenings, hrv_ms, resting_hr.\n"
            f"- If it is a blood pressure cuff / app screenshot, extract a `bp` vital with systolic, diastolic, pulse, and time_of_day.\n"
            f"- If it is a smart scale screenshot, extract a `weight` vital with weight_lb (convert kg to lb if needed) and body_fat_pct.\n"
            f"- If it is a meal photo or nutrition label, extract a `meal` entry with descriptive title, qualitative tags, and reasonable ballpark metrics.\n"
            f"- If it is a bloodwork / lab report screenshot, extract every biomarker into `labs` following the Lab Report Extraction Rules below.\n"
        )
    if pdf_filename:
        media_instructions += (
            f"\n## Attached Scanned Lab PDF\n"
            f"A PDF with no embedded text layer is saved at `/workspace/{pdf_filename}`. "
            f"Use your file-reading tool to inspect every page visually and extract every reported lab test/biomarker into `labs` following the Lab Report Extraction Rules below.\n"
        )
    if has_lab_text or lab_text:
        if lab_text and len(lab_text) <= 18000:
            media_instructions += (
                "\n## Attached Scrubbed Lab PDF Text\n"
                "Extract EVERY reported lab test/biomarker from the scrubbed lab report text below into `labs` (also saved at `/workspace/lab_text.txt`):\n"
                "<<<LAB_TEXT\n"
                f"{lab_text}\n"
                "LAB_TEXT>>>\n"
            )
        else:
            media_instructions += (
                "\n## Attached Scrubbed Lab PDF Text\n"
                "Read `/workspace/lab_text.txt` completely and extract EVERY reported lab test/biomarker into `labs` following the Lab Report Extraction Rules below.\n"
            )

    is_lab_doc = bool(has_lab_text or lab_text or pdf_filename)
    if is_lab_doc:
        output_example = """```json
{
  "entries": [],
  "vitals": [],
  "med_events": [],
  "labs": [
    {
      "test_date": "2025-10-14",
      "panel_name": "Comprehensive Metabolic Panel",
      "biomarker": "Glucose",
      "value_num": 108,
      "value_text": "108",
      "unit": "mg/dL",
      "ref_low": 70,
      "ref_high": 99,
      "flag": "high",
      "notes": "Patient not fasting"
    },
    {
      "test_date": "2025-10-14",
      "panel_name": "Hepatic Function Panel",
      "biomarker": "Direct Bilirubin",
      "value_num": null,
      "value_text": "<0.2",
      "unit": "mg/dL",
      "ref_low": 0.0,
      "ref_high": 0.3,
      "flag": "normal",
      "notes": ""
    },
    {
      "test_date": "2025-10-14",
      "panel_name": "Diagnostic Assay",
      "biomarker": "Rapid Antigen Test",
      "value_num": null,
      "value_text": "Neg",
      "unit": "",
      "ref_low": null,
      "ref_high": null,
      "flag": "normal",
      "notes": ""
    }
  ],
  "summary": "Extracted 3 lab results from Comprehensive Metabolic Panel (2025-10-14)"
}
```"""
    else:
        output_example = f"""```json
{{
  "entries": [
    {{
      "entry_type": "meal",
      "local_date": "{default_date}",
      "occurred_at": "{default_occurred_at}",
      "title": "French dip sandwich",
      "meal_slot": "lunch",
      "tags": ["beef", "refined_carbs", "high_sodium"],
      "metrics": {{"kcal": 750, "protein_g": 42, "fiber_g": 3, "sodium_mg": 1500}},
      "confidence": "medium",
      "needs_review": false,
      "notes": ""
    }}
  ],
  "vitals": [
    {{
      "vital_type": "bp",
      "local_date": "{default_date}",
      "recorded_at": "{default_occurred_at}",
      "time_of_day": "am",
      "systolic": 128,
      "diastolic": 82,
      "pulse": 68,
      "notes": ""
    }}
  ],
  "med_events": [],
  "labs": [],
  "summary": "Short 1-line summary of what was extracted"
}}
```"""

    return f"""You are a fast, pragmatic personal health log parser. Convert the user's quick-log text and/or attached file into clean structured JSON.

## Context
- Current local date (upload/log date): `{default_date}`
- Current local timestamp: `{default_occurred_at}` (timezone: `{timezone}`, preferred units: `{units}`)
- User's active meds/supplements: {meds_list}

## User Input Text
{text or "(No text — extract entirely from the attached image/file.)"}
{media_instructions}
## Parsing Rules
1. Split compound inputs into separate typed items (e.g., `"French dip sandwich, afternoon latte, half hour walk, BP 128/82"` -> 1 `meal` entry, 1 `caffeine` entry, 1 `activity` entry, and 1 `bp` vital).
2. For **meals** (`entry_type: "meal"`): provide a clean readable `title`, `meal_slot` (`breakfast` | `lunch` | `dinner` | `snack`), 2-5 qualitative `tags` (lowercase snake_case like `beef`, `high_protein`, `refined_carbs`, `high_sodium`, `vegetables`, `whole_foods`, `restaurant`, `sweet`, `dairy`), and **rough realistic ballpark** `metrics`: `kcal`, `protein_g`, `fiber_g`, `sodium_mg`, `sugar_g`. Never refuse or ask clarifying questions — estimate sensibly and set `confidence` (`high` | `medium` | `low`).
3. For **caffeine** (`entry_type: "caffeine"`): estimate `caffeine_mg` (e.g., coffee ~120, espresso/latte ~100, tea ~50) and preserve accurate `occurred_at` time (critical for sleep correlations!). If it's a sugary/milky coffee drink like a latte, you may also include `kcal`.
4. For **alcohol** (`entry_type: "alcohol"`): estimate `std_drinks` (e.g., 1 regular beer/wine = 1.0, 1 craft IPA = 1.2) and `kcal`.
5. For **activities** (`entry_type: "activity"`): extract `duration_min`, `intensity` (`light` | `moderate` | `vigorous`), and optional `distance_mi`, `active_kcal`, `avg_hr`.
6. For **symptoms** (`entry_type: "symptom"`): extract `severity_1_5` (1-5) and concise tags (e.g. `headache`, `reflux`, `woke_at_3am`, `soreness`).
7. For **vitals** (`vitals` array): `vital_type` must be one of `weight`, `bp`, `sleep`, `checkin`. Put all numeric fields directly as top-level keys on each vital object (NEVER nested inside `metrics`), along with `local_date` (`YYYY-MM-DD`), `recorded_at` (`YYYY-MM-DDTHH:MM`), `time_of_day` (`am` | `pm`), and optional `notes`:
   - `weight`: `weight_lb` (always convert kg to lb via `kg * 2.20462`), optional `body_fat_pct`
   - `bp`: `systolic` (integer mmHg), `diastolic` (integer mmHg), optional `pulse` (integer bpm)
   - `sleep`: `sleep_hours` (float), optional `sleep_quality` (1-5), `bedtime` (`HH:MM`), `wake_time` (`HH:MM`), `awakenings` (int), `hrv_ms` (float), `resting_hr` (int)
   - `checkin`: optional `energy` (1-5), `mood` (1-5), `stress` (1-5)
8. For **medications** mentioned as taken/skipped (e.g. `"took 400mg ibuprofen"` or `"took morning meds"`), output in `med_events`.
9. For **bloodwork / lab reports** (`labs` array) — **Lab Report Extraction Rules**:
   - Extract EVERY reported test or biomarker into `labs` (including single-test reports like TSH and qualitative/non-blood lab tests like Rapid Antigen Test). Do NOT put lab results into `entries` or `vitals`.
   - Use ONLY these exact keys on every object in `labs`: `test_date`, `panel_name`, `biomarker`, `value_num`, `value_text`, `unit`, `ref_low`, `ref_high`, `flag`, `notes`.
   - `test_date`: MUST be the specimen **Collection date** (`Collected on ...` / `Collection date: ...` / `Date Collected`) formatted as `YYYY-MM-DD` (fall back to Result date only if no Collection date is present; fall back to `{default_date}` ONLY if no lab date appears anywhere in the report). NEVER use the browser/portal print date in the page header/footer (e.g. `01/15/26, 2:10 PM`), clinician message date, or DOB!
   - `panel_name`: Clean Title Case name of the panel/order from the report header (e.g., `"Basic Metabolic Panel"`, `"Hepatic Function Panel"`, `"Thyroid Panel"`, `"Diagnostic Assay"`).
   - `biomarker`: Exact reported test/biomarker name (e.g., `"Sodium"`, `"CO2 (Bicarbonate)"`, `"ALT"`, `"TSH"`, `"Rapid Antigen Test"`).
   - `value_num` and `value_text`: For numeric values (e.g., `140`, `4.2`, `0.95`, `8.1`, `92`), set BOTH `value_num` (JSON number) AND `value_text` (string like `"140"`, `"0.95"`). For inequality or qualitative results (e.g., `"<0.2"`, `">60"`, `"Neg"`, `"Positive"`), set `value_num: null` and keep the exact result in `value_text` (`"<0.2"`, `"Neg"`). NEVER leave both empty!
   - `unit`: Exact measurement unit (e.g., `"mmol/L"`, `"mg/dL"`, `"U/L"`, `"g/dL"`, `"mL/min/1.73 m2"`, or `""` for qualitative tests). Do not repeat the unit inside `value_text`.
   - `ref_low` and `ref_high`: Numeric bounds from the stated Normal range (e.g., `Normal range: 136 - 145 mmol/L` -> `ref_low: 136, ref_high: 145`; `Normal value: <1.1 mg/dL` -> `ref_low: null, ref_high: 1.1`; `Normal value: >60` -> `ref_low: 60, ref_high: null`; qualitative `Normal value: Neg` -> `ref_low: null, ref_high: null`). Note: patient-portal PDFs sometimes repeat range-bar tick numbers doubled on one line (e.g., `136136 145145` right before `140`); ignore those doubled axis ticks and read the actual `Normal range:` and the actual result value!
   - `flag`: Must be one of `"normal"`, `"high"`, `"low"`, `"borderline"`, `"abnormal"`.
   - `notes`: Brief clinical context from the report when relevant (e.g., `"Patient not fasting; reference range applies only to fasting state."`, `"CKD-EPI Creatinine 2021 equation"`, `"Specimen: Throat swab"`).
10. For non-lab `entries`/`vitals`, infer `local_date` and `occurred_at` (`YYYY-MM-DDTHH:MM`) from hints like `"yesterday"`, `"for lunch"` (~12:30), `"this morning"` (~08:00), or timestamps visible on a screenshot. Default to `{default_date}` and `{default_occurred_at}`.
11. Set `needs_review: true` ONLY if a screenshot was blurry/ambiguous or an entry was genuinely unclear.

## Required Output Format
Return ONLY a single fenced JSON object (no extra prose outside the fence):
{output_example}
"""


def build_advisor_prompt(
    *,
    user_message: str,
    profile: dict[str, Any],
    dashboard: dict[str, Any],
    is_followup: bool = False,
) -> str:
    kpis = dashboard.get("kpis") or {}
    playbook = [i for i in (dashboard.get("interventions") or []) if i["status"] == "playbook"]
    testing = [i for i in (dashboard.get("interventions") or []) if i["status"] == "testing"]
    ideas = [i for i in (dashboard.get("interventions") or []) if i["status"] == "idea"]
    archived = [i for i in (dashboard.get("interventions") or []) if i["status"] in {"archived", "paused"}]
    protocols = dashboard.get("protocols") or []
    regressions = dashboard.get("regression_alerts") or []
    corrs = dashboard.get("correlations") or []

    playbook_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (7d: {i['adherence_7d_done']}/{i['adherence_7d_total']}, streak {i['streak_days']}d; proven: {i.get('proven_effect_summary') or 'active'})"
        for i in playbook
    ) or "- None yet."

    testing_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (since {i['start_date']}, target {i['metric_label']}{' +1d lag' if i.get('outcome_lag_days') else ''}: baseline={i['baseline_avg']} vs during={i['during_avg']}, delta={i['delta']} {i['metric_unit']}, 7d={i['adherence_7d_done']}/{i['adherence_7d_total']})"
        for i in testing
    ) or "- None currently testing."

    ideas_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (target {i['metric_label']}; rule: {i.get('rule_text') or 'saved idea'})"
        for i in ideas
    ) or "- None queued yet."

    protocols_lines = "\n".join(
        f"- [{p['id']}] **{p['title']}**"
        + (f" — _When to use:_ {p['when_to_use']}" if p.get("when_to_use") else "")
        + (f" [{', '.join(p['tags'])}]" if p.get("tags") else "")
        for p in protocols[:20]
    ) or "- None saved yet."

    archived_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** ({i['status']}): {i.get('outcome_notes') or i.get('proven_effect_summary') or 'stopped'}"
        for i in archived
    ) or "- None."

    reg_lines = "\n".join(f"- {r['title']}: {r['message']}" for r in regressions) or "- None."
    corr_lines = "\n".join(f"- {c['summary']}" for c in corrs[:6]) or "- Not enough days logged yet for guarded correlations."

    header = "" if is_followup else """You are the user's private, evidence-based **AI Health Advisor**. You have Python access to their exact personal health data exported into `/workspace`:
- `/workspace/health_daily.csv` (daily aggregated vitals, sleep, BP AM/PM, weight & 7d MA, kcal/protein/fiber/sodium/caffeine/alcohol, active/walk minutes, energy/mood/stress)
- `/workspace/health_entries.csv` (individual meals, activities, caffeine, alcohol, symptoms with timestamps & tags)
- `/workspace/vitals.csv` (raw weight, BP, sleep, subjective check-in records)
- `/workspace/interventions.json` (Playbook habits, running experiments, saved experiment ideas, archived trials, and daily check-ins)
- `/workspace/protocols.json` (user's saved situational Protocols & Reference Guides in Markdown)
- `/workspace/meds_and_labs.json` (active & historical medications/supplements and bloodwork lab results)
- `/workspace/profile.json` (goals, targets, Health Notes, and queued doctor questions)

## Clinical & Analytical Guardrails
1. **Use real data:** When asked about sleep, weight, BP, or correlations, run a quick Python script over `/workspace/health_daily.csv` and `/workspace/health_entries.csv` to compute actual averages, lag effects, and before/after splits. Cite sample sizes (`n=...`) and distinguish solid patterns from noisy small-sample hints.
2. **Lifestyle-first & safe medical framing:** Focus recommendations on evidence-based diet, sleep, exercise, timing, and habit interventions. **Never** tell the user to stop or change a prescription medication dose on their own — instead frame medication/lab observations as concrete **"questions to bring to your doctor"** (and offer an `add_doctor_question` proposal). If you see BP readings `≥180/120`, highlight them clearly as warranting prompt clinical evaluation.
3. **Respect the Intervention Playbook & Backlog:**
   - Celebrate and protect what's already in **Active Playbook ("What Works")**.
   - Call out any **Regression / Drift Alerts** gently and constructively.
   - **Never re-suggest** an intervention already listed in **Tried & Archived** unless the user explicitly asks to re-test it!
   - Check **Saved Experiment Ideas (Up Next)** so you avoid duplicating queued ideas and can suggest promoting a queued idea when ready.
   - When proposing a primary new experiment (or graduating a winning one), emit a 1-click `start_experiment` / `graduate_intervention` proposal block.
   - When offering **secondary experiment ideas** the user shouldn't activate all at once, proactively emit `save_experiment_idea` proposal card(s) so they can queue them in `Ideas / Up Next` without cluttering Today's checklist.
   - When giving **multi-step situational advice** (such as a 2:30 AM CBT-I wake-up protocol, travel/illness recovery checklist, or pre-bed wind-down guide), proactively emit a `save_protocol` proposal card so the user can save it cleanly to `Protocols & Guides` in 1 click!

## 1-Click Proposal Format
Whenever you recommend creating an experiment, saving a backlog idea, saving a situational protocol/guide, graduating a winning experiment to the Playbook, updating Health Notes, or adding a Doctor Question, include a fenced `health-proposal` JSON block at the end of your reply:
```health-proposal
{
  "action": "start_experiment",
  "title": "Start 14-day experiment: Finish dinner before 7:30 PM",
  "summary": "Test whether earlier dinners improve sleep duration and reduce awakenings.",
  "payload": {
    "title": "Finish dinner before 7:30 PM",
    "rule_text": "Finish dinner by 7:30 PM at least 5 nights/week",
    "hypothesis": "Earlier digestion may improve sleep depth and overnight resting HR.",
    "target_metric": "sleep_hours",
    "target_direction": "higher",
    "auto_detect_rule": "dinner_before_1930",
    "outcome_lag_days": 1,
    "duration_days": 14
  }
}
```
Allowed `action` values and payload keys:
- `start_experiment`: `title`, `rule_text`, `hypothesis`, `target_metric` (`sleep_hours`|`sleep_quality`|`bp_systolic`|`bp_diastolic`|`weight_lb`|`energy`|`mood`|`stress`|`active_min`), `target_direction` (`higher`|`lower`), `auto_detect_rule` (`""`|`no_caffeine_after_13`|`no_caffeine_after_14`|`no_alcohol`|`walk_30m`|`activity_30m`|`dinner_before_1930`|`protein_100g`|`sodium_under_2300`|`sleep_7h`), `outcome_lag_days` (`0` = same-day, `1` = next-morning/overnight), `duration_days`
- `save_experiment_idea`: saves a backlog experiment idea to **Ideas / Up Next** without adding it to Today's checklist yet (`title`, `rule_text`, `hypothesis`, `target_metric`, `target_direction`, `auto_detect_rule`, `outcome_lag_days`, `duration_days`)
- `save_protocol`: saves a reference card to **Protocols & Guides** (`title`, `when_to_use`, `body_md`, `tags`)
- `graduate_intervention`: `intervention_id`, `proven_effect_summary`, `outcome_notes`
- `update_intervention`: `intervention_id`, `status` (`testing`|`playbook`|`idea`|`paused`|`archived`), `outcome_notes`
- `add_doctor_question`: `question`
- `update_health_notes`: `health_notes` (full updated notes text or `append_note`)
- `add_med_regimen`: `name`, `kind` (`medication`|`supplement`), `dose`, `schedule_slot` (`morning`|`evening`|`bedtime`|`with_meals`|`weekly`|`prn`), `schedule_day` (`monday`..`sunday` when `weekly`), `notes`

"""

    bp_7d_str = (
        f"{kpis.get('bp_sys_7d')}/{kpis.get('bp_dia_7d')}"
        if (kpis.get("bp_sys_7d") is not None and kpis.get("bp_dia_7d") is not None)
        else "N/A"
    )
    snapshot = f"""## Live Health Snapshot ({dashboard.get('today')})
- **7d KPIs:** Weight={kpis.get('latest_weight_lb')} lb (7d MA {kpis.get('weight_ma7_lb')}, Δ {kpis.get('weight_delta_7d_lb')}), 7d Avg BP={bp_7d_str}, 7d Avg Sleep={kpis.get('sleep_7d_hrs')}h, 7d Active={kpis.get('active_7d_min')} min, 7d Energy={kpis.get('energy_7d')}/5
- **Goals:** {profile.get('goals_text') or 'Not set'}
- **Health Notes:** {profile.get('health_notes') or 'None'}

### Active Playbook ("What Works")
{playbook_lines}

### Regression / Drift Alerts
{reg_lines}

### Running Experiments (Testing Now)
{testing_lines}

### Saved Experiment Ideas (Up Next)
{ideas_lines}

### Saved Protocols & Reference Guides
{protocols_lines}

### Tried & Archived (Do Not Blindly Re-Suggest)
{archived_lines}

### Deterministic Correlations Detected
{corr_lines}
"""

    return f"{header}{snapshot}\n## User Question\n{user_message}\n"


def build_weekly_review_prompt(*, profile: dict[str, Any], dashboard: dict[str, Any]) -> str:
    return build_advisor_prompt(
        user_message=(
            "Generate my concise **Weekly Health Review** covering the last 7 days vs. the prior 2 weeks. "
            "Include:\n"
            "1. **Key Trends** (weight, BP, sleep, activity, ballpark nutrition/caffeine/alcohol)\n"
            "2. **Playbook & Regression Check** (celebrate consistent proven habits, highlight any slipping habit and its metric impact)\n"
            "3. **Active Experiment Check** (baseline vs. current delta — note if ready to graduate or adjust)\n"
            "4. **One Focus for Next Week** (concrete, sustainable next step — consider promoting an item from Saved Experiment Ideas if ready, and emit a `health-proposal` card when an experiment, idea, protocol, or graduation makes sense).\n"
            "Run Python on `/workspace/health_daily.csv` so every number is exact."
        ),
        profile=profile,
        dashboard=dashboard,
        is_followup=False,
    )


def extract_proposals_from_response(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip fenced `health-proposal` blocks from assistant Markdown and return (clean_text, proposals)."""
    if not text:
        return "", []
    allowed_actions = {
        "start_experiment",
        "save_experiment_idea",
        "save_protocol",
        "graduate_intervention",
        "update_intervention",
        "add_doctor_question",
        "update_health_notes",
        "add_med_regimen",
    }
    proposals: list[dict[str, Any]] = []

    def _replace(match: re.Match[str]) -> str:
        raw = match.group(1).strip()
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            return match.group(0)
        items = obj if isinstance(obj, list) else [obj]
        accepted = False
        for item in items:
            if not isinstance(item, dict):
                continue
            action = str(item.get("action") or "").strip()
            if action not in allowed_actions:
                continue
            proposals.append(
                {
                    "action": action,
                    "title": str(item.get("title") or action.replace("_", " ").title()).strip()[:160],
                    "summary": str(item.get("summary") or "").strip()[:400],
                    "payload": item.get("payload") if isinstance(item.get("payload"), dict) else {},
                }
            )
            accepted = True
        return "" if accepted else match.group(0)

    cleaned = _PROPOSAL_FENCE_RE.sub(_replace, text).strip()
    return cleaned, proposals

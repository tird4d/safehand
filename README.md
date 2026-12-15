# Operator Prototype

A small prototype of a **computer-use agent for hospitals**: a discharge letter (*Entlassbrief*)
arrives as FHIR, and a desktop agent types it into a hospital system (*KIS*) by operating
the KIS's UI the way a person would. It uses real mouse and keyboard input and reads the screen with OCR,
because in Citrix/RDP the agent only gets pixels.

I built it to learn the problem hands-on. The main idea:

> **The locators decide *how* to find things. The engine decides *whether* an action is allowed.**
> When the agent is unsure, it stops and hands the job to a human (`needs_review`). It never guesses.

The target is **Mini-KIS**, a small PySide6 app I wrote for this. It has similar patients
(Anna Müller / Anna Möller), random popups, slow saves and failed saves ("chaos").

## Architecture

```mermaid
flowchart TD
    IN[FHIR DocumentReference<br/>discharge letter] -->|POST| GW[Go gateway<br/>jobs, states, leases, review, SQLite]
    GW -->|agent pulls job over HTTPS| ENG
    ENG -->|heartbeat, result| GW

    subgraph AGENT[Desktop agent - Python, on the doctor's PC]
        DEF[YAML flow<br/>per KIS + version] -->|loaded + validated| ENG[Flow engine<br/>steps, retries, checkpoints]
        ENG --> GR[Guardrails<br/>requires, exact identity, confidence, verify]
        GR --> PR[Primitives<br/>find, click, type, read, verify, wait, popups]
        PR --> CH[Locator chain]
        CH --> L1[1. OCR locator<br/>Tesseract, pixels only]
        CH --> L2[2. UI tree locator<br/>pywinauto UIA]
        CH -.-> L3[3. Vision model<br/>stub]
        PR --> IO[Real mouse + keyboard]
    end

    L1 --> KIS[Mini-KIS]
    L2 --> KIS
    IO --> KIS
    GR -->|unsure| HR[needs_review<br/>human decides: retry / done / cancel]
    HR --> GW
    AGENT -.->|JSON logs with job_id, no PHI, metrics| OBS[Observability]
    EVAL[Eval harness<br/>OCR on Citrix-like screenshots] -.-> L1
```

One job, step by step ([the flow file](agent/flows/mini_kis/v1/discharge_letter.yaml)):
open patient → wait for "Patient P-… geöffnet" → **check the name (exact)** →
**check the job ID is not already in the saved list** → type letter → type job ID as `Referenz` →
save (the only *write* step) → **read the letter back and compare (fuzzy ≥ 0.95)**.

## Quick start (Windows)

Setup is [below](#setup-windows-powershell). Then:

```powershell
# terminal 1: the target app
.\.venv\Scripts\python.exe -m mini_kis.app --chaos low --data $env:TEMP\letters.json
# terminal 2: one job from a file (don't touch mouse/keyboard while it runs)
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json --new-id          # -> done
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_wrong_name.json --new-id  # -> needs_review
# all Python tests (no screen needed)
.\.venv\Scripts\python.exe -m pytest -q
```

For the full path, FHIR → gateway → agent, see [M4](#m4--gateway-go).

## Design decisions and trade-offs

**Pull, not push.** Hospital PCs sit behind firewalls and NAT. The agent makes outbound HTTPS calls
only: it claims a job and gets a **lease** (5 min), which it extends with heartbeats. If the agent
crashes, the lease expires and the job goes back to `pending`, flagged "check the screen state first".
A late result after the lease expired is refused (409), so two agents can never both own a job.
Cost: up to one poll interval of delay (5 s), which is fine for letters.

**OCR first, UI tree second.** Inside Citrix the UI tree is not available, only pixels, so OCR is the primary
locator and the UI tree is a fallback for locally installed KIS. Both only return **coordinates**.
Every action is a real click or keystroke, never UIA `invoke`, so the local path and the Citrix
path behave the same way. OCR is slower (~1.5 s per look) and weaker on bad JPEG. When a field box can't be
trusted, the locator returns low confidence, and the chain moves on or the engine stops.

**Python for the agent, Go for the gateway.** Python has the Windows automation and OCR tools
(pywinauto, Tesseract, Pillow), and the agent's speed is limited by the screen, not the CPU. The gateway is
a small, concurrent network service: Go gives one static binary, a strong standard library (`net/http`,
`log/slog`) and pure-Go SQLite (no cgo). Between the two there is only HTTP + JSON.

**Guardrails live in the engine, not in the locators.** A locator, and later an AI model, only answers
"where is X, and how sure am I". Whether to click is decided by rules the engine owns:
- Load-time checks reject unsafe flows. A `writes` step must `require` every earlier check, identity
  checks must be `exact`, and `on_fail` must be `needs_review`.
- At run time: confidence below 0.80 → stop. The write step is **never retried** (it could save twice).
  `check_not_already_saved` runs before saving. Every save is read back.
- So a new locator (vision model, AI) can't make the agent less safe.

**Exact vs fuzzy matching, chosen by the cost of a mistake.**
- Identity (patient name, patient ID, job ID) is **exact**: "Anna Müller" and "Anna Möller" differ by one letter.
- The letter read-back is **fuzzy (≥ 0.95)**: the agent typed the text itself, and OCR of a long text
  makes small errors.
- UI labels allow **one swapped character** but no added letters. JPEG made "geöffnet" into "gedffnet",
  but "Gespeichert" must never match "Ungespeichert".
- Checks that something is *absent* use OCR's near-matches against it. The tolerance always points to
  the safe side.

**Flows are data.** A flow is YAML per KIS, job type and version (`flows/<kis>/v<N>/<job>.yaml`).
Supporting a new hospital means writing a new file, not new code. A non-developer can review it, and it
is checked when loaded. Here the flows live in the agent folder. In production they would be stored
centrally in the gateway and versioned.

**At-least-once delivery + a check before the write = effectively once.** A job can run twice
(crash, retry after review). The job ID is typed into the KIS (`Referenz`) and shown in the saved
list, so the second run sees it and stops instead of saving a duplicate. A resumed job restarts from
step 1, because the screen state is unknown.

**No PHI in logs.** Gateway and agent log IDs, step names, durations and error types only.
The agent also has a redaction filter as a safety net ([M6](#m6--observability)).

## OCR eval results

40 Mini-KIS screenshots (5 patients × PNG/JPEG 90/50/20 × 100/150 % scale), 11 tasks each:
5 *finds* (the click point must be inside the right control) and 6 *reads* (exact text; the letter ≥ 0.95).
Ground truth comes from the UI tree and the seed data, not from OCR. "Preprocessed" = 3× upscale + threshold,
as the agent does it; "raw" = Tesseract on the plain screenshot.

| Variant | Correct, preprocessed | Correct, raw | Wrong answers (pre) | Mean confidence (pre) | Usable at 0.80 (pre) |
|---|---|---|---|---|---|
| PNG, 100 % | 100 % | 100 % | 0 | 0.89 | 91 % |
| PNG, 150 % | 87 % | 84 % | 2 | 0.91 | 76 % |
| JPEG 90, 100 % | 100 % | 100 % | 0 | 0.89 | 91 % |
| JPEG 90, 150 % | 85 % | 84 % | 3 | 0.91 | 85 % |
| JPEG 50, 100 % | 73 % | 73 % | 0 | 0.92 | 73 % |
| JPEG 50, 150 % | 85 % | 73 % | 3 | 0.90 | 76 % |
| JPEG 20, 100 % | 64 % | 49 % | 0 | 0.93 | 62 % |
| JPEG 20, 150 % | 58 % | 45 % | 3 | 0.92 | 58 % |

What this shows:
- **Citrix-like JPEG 90 at 100 % is as good as a clean screenshot.** From JPEG 50 the locator gives
  *no answer* more often (it does not trust the field boxes) – safe: the chain asks the UI tree, or
  the job goes to review. At 100 % there were **no wrong answers**, only missing ones.
- **Preprocessing helps most on bad images** (JPEG 20: 64 % vs 49 %; JPEG 50 at 150 %: 85 % vs 73 %).
- **All wrong answers come from the 150 % images**, which are scaled with blur. OCR drops umlauts there:
  "Anna Müller" → "Anna Muller" with **confidence 0.96**, and "Chirurgie 1C" → "Chirurgie IC".
- So **no confidence threshold separates right from wrong**: 0.80 would let 9 of the 11 wrong reads
  through. Confidence catches *unreadable* text, not *misread* letters. This is why the identity check
  does not trust confidence alone: it compares the name **exactly** with the job, so "Anna Muller"
  ≠ "Anna Müller" → `needs_review`, never a write to the wrong patient. The 0.80 threshold stays as a
  first filter.
- Real Windows 150 % renders bigger fonts instead of blurring, so this is the pessimistic case. A fix
  would be to choose the upscale factor from the measured text height.

## Next steps / production

- **Vision model fallback** as a third locator (the [stub](agent/locators/vision.py) exists). The
  guardrails stay the same, so it can only help find things, never approve a write.
- **AI "learn mode"**: watch a person do the task once, then draft a YAML flow. A human reviews and
  approves it before it runs, and the load-time checks still apply.
- **Central, versioned flows** in the gateway, assigned per hospital and KIS version, with a staged rollout.
- **Electron-based agent** (tray app, auto-update, a review UI for the doctor). The automation core
  stays a separate process.
- **mTLS** for agents (one certificate per device) and OAuth/OIDC for reviewers, instead of static tokens.
- **PHI-safe screenshots**: OCR on the device (as here), mask regions before anything leaves the PC,
  only EU-hosted models, and never store screenshots by default.
- Smaller items: a `/metrics` endpoint in Prometheus format, alerts on `needs_review` rate, and a field-level
  DPI/scale calibration per hospital PC.

## What this is not

A prototype, not a product. One KIS, one job type, one PC per token, SQLite. The known limits are listed
under each module. They all fail safe and end in `needs_review`.

## Modules in detail

| # | Module | Folder |
|---|---|---|
| M1 | Mini-KIS (test target app) | [mini_kis/](mini_kis/) |
| M2 | Flow engine, primitives, guardrails | [agent/engine/](agent/engine/) |
| M3 | Locators: OCR, UI tree, vision stub | [agent/locators/](agent/locators/) |
| M4 | Gateway: jobs, states, leases, FHIR | [gateway/](gateway/) |
| M5 | OCR eval harness | [eval/](eval/) |
| M6 | Observability | [agent/observability.py](agent/observability.py) |

### Setup (Windows, PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
winget install --id UB-Mannheim.TesseractOCR -e
```

Tesseract language files live in `tessdata/` (not in git): copy `eng.traineddata`
from `C:\Program Files\Tesseract-OCR\tessdata\` and download
[`deu.traineddata`](https://github.com/tesseract-ocr/tessdata_fast/raw/main/deu.traineddata).

### M1 – Mini-KIS

```powershell
.\.venv\Scripts\python.exe -m mini_kis.app --chaos low --seed 42   # run the app
.\.venv\Scripts\python.exe -m pytest -q                            # store + chaos tests
.\.venv\Scripts\python.exe -m mini_kis.check_uia --launch          # pywinauto finds controls
.\.venv\Scripts\python.exe -m mini_kis.check_ocr --launch          # Tesseract reads labels
```

Flags: `--chaos off|low|high`, `--seed <int>`, `--data <letters.json>`.
On Windows you can also double-click **`run_kis.bat`** (chaos low), or pass the same flags: `run_kis.bat --chaos high --seed 42`.
Its window closes at once (Mini-KIS runs with `pythonw`, without a console).
Patients: `P-1041` … `P-1045` (`P-1042` Anna Müller and `P-1043` Anna Möller are deliberately similar).

### M2 – Flow engine, primitives, guardrails

Start Mini-KIS first (a fresh `--data` file keeps test runs independent), then run a job:

```powershell
.\.venv\Scripts\python.exe -m mini_kis.app --chaos low --data $env:TEMP\letters.json
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json          # -> done
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_wrong_name.json  # -> needs_review
.\.venv\Scripts\python.exe -m pytest -q agent                                     # engine tests (fake KIS)
```

The agent uses the real mouse and keyboard: do not touch them while a job runs.
Running `job_ok.json` twice ends in `needs_review` on purpose (the letter is already saved);
use `--new-id` (or `--job-id JOB-12345678`) for a new ID.

The flow is [agent/flows/mini_kis/v1/discharge_letter.yaml](agent/flows/mini_kis/v1/discharge_letter.yaml).
In production, flows would be stored centrally in the gateway and versioned; here they live in the agent folder.

### M3 – Locators (OCR, UI tree, vision stub)

```powershell
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json --new-id                       # chain: OCR, then UI tree
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json --new-id --locator ocr         # pixels only
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json --new-id --locator ocr --jpeg-quality 90  # Citrix-like
```

`--new-id` gives the job a random numeric ID, so repeated runs do not collide.
The last log line shows which locator answered how often (fallbacks are logged).

**What a locator is.** It answers one question for the engine: *where is X, and how sure am I?*
Every locator has the same small interface ([base.py](agent/locators/base.py)): `find(target)` → a screen
point + confidence, `read(target)` → text + confidence, `popup_texts()`, `focus()`; `None` means "not found".
A locator never clicks and never decides: the engine accepts an answer only with confidence ≥ 0.80, and the
action is always a **real mouse click or keystroke** at the returned point – also with the UI tree, never
UIA `invoke` or "set text" – so the local path and the Citrix path behave the same.

- **OCR locator** ([agent/locators/ocr.py](agent/locators/ocr.py)) – *looks at the pixels*, like a person.
  Screenshot of the window's client area → grayscale, 3× upscale, threshold 130 → Tesseract `deu+eng`,
  `--psm 11` → word boxes → screen pixels. A field is "the white box next to its label"
  (`field: right|below` in the flow); the box is trusted only if all four sides end at a frame line.
  **+** needs only pixels, so it works inside Citrix/RDP. **–** slow (~1.5 s per look), weaker on heavy
  JPEG, and it can misread letters with high confidence (see the eval: "Müller" → "Muller" at 0.96).
- **UI tree locator** ([agent/locators/uia.py](agent/locators/uia.py)) – *asks Windows*. pywinauto reads the
  UI Automation tree: each control's accessible name, rectangle and value. **+** fast and exact
  (confidence 1.0). **–** only for a locally installed KIS: in Citrix there is no tree, only a picture;
  and older KIS apps often have missing or wrong names.
- **Chain** ([agent/locators/chain.py](agent/locators/chain.py)) – asks the locators in order (OCR, then the
  UI tree) and uses the first one that *answers*. If OCR says "not found" (e.g. it does not trust a field
  box), the UI tree is asked. If OCR answers with low confidence, that answer is used and the engine
  rejects it (→ retry, then `needs_review`): safe, but the UI tree is not tried. Every fallback is logged
  and counted (`locator_fallbacks` in the metrics), so a run that only worked thanks to the UI tree is visible.
- **Vision locator** ([agent/locators/vision.py](agent/locators/vision.py)) – stub. Future: a vision model
  as the third locator, for layouts that OCR + labels cannot handle. It could help *find* things, but the
  guardrails stay in the engine, so it could never approve a write.

| `--locator` | Uses | When |
|---|---|---|
| `chain` (default) | OCR, then UI tree | normal use |
| `ocr` | pixels only | show that it works like in Citrix |
| `uia` | UI tree only | fast local testing, comparison |

`--jpeg-quality N` compresses every screenshot before OCR, to simulate Citrix image quality (OCR only).

Known limits (all fail safe, i.e. end in `needs_review`): at JPEG 50/20 the OCR locator
does not trust the field boxes (the chain falls back to the UI tree); a saved-letters list
that is full to its bottom edge may hide rows, so absence cannot be checked; OCR is slow (~1.5 s per look).

### M4 – Gateway (Go)

Central job service: FHIR input, job states, leases, review. The agent **pulls** work
(hospital PCs sit behind firewalls; the gateway never calls them).

```bash
# in WSL
cd gateway
cp .env.example .env          # once; then change tokens and settings in .env (git-ignored)
go run ./cmd/gateway          # flags override .env, e.g. go run ./cmd/gateway -addr :9090
go vet ./... && go test ./...
```

```bash
# create a job from a FHIR DocumentReference (Git Bash / WSL)
curl -X POST -H "Authorization: Bearer admin-dev" --data-binary @gateway/examples/discharge_letter.json \
  "http://localhost:8080/fhir/DocumentReference?target_kis=mini-kis&target_device=pc-1"
curl -H "Authorization: Bearer admin-dev" http://localhost:8080/jobs
curl -X POST -H "Authorization: Bearer admin-dev" -d '{"decision":"retry"}' http://localhost:8080/jobs/JOB-12345678/review
```

```powershell
# agent pull loop (Windows, Mini-KIS running)
$env:AGENT_TOKEN = "agent-dev"
.\.venv\Scripts\python.exe -m agent.main --gateway http://localhost:8080 --device pc-1
```

| Endpoint | Who | What |
|---|---|---|
| `POST /fhir/DocumentReference?target_kis=&target_device=` | admin | validate FHIR, create a `pending` job (400 = no job) |
| `POST /agent/jobs/claim` | agent | oldest pending job **for the token's device**, with a 5 min lease (204 = no work) |
| `POST /agent/jobs/{id}/heartbeat` | agent | extend the lease (409 = lease lost) |
| `POST /agent/jobs/{id}/result` | agent | `done` / `failed` / `needs_review` + reason (409 without a valid lease) |
| `GET /jobs`, `GET /jobs/{id}` | admin | review view (the list has no letter text) |
| `POST /jobs/{id}/review` | admin | `retry` (→ pending, with state check) / `done` / `cancel` |
| `GET /metrics` | admin | jobs by status |

States: `pending → running → done | failed | needs_review`; `needs_review → pending | done | cancelled`.
An expired lease puts a job back to `pending` with `resume_needs_state_check=true` (never a blind re-run);
a missed deadline (2 h) sends it to `needs_review` (`deadline_exceeded`). Job IDs are `JOB-` + 8 random
digits, because the agent reads them back with OCR.
Auth is a static token per agent (the token decides the device) and one admin token;
production would use mTLS for agents and OAuth for people.
Tokens and settings (address/port, database file, lease, deadline) come from `gateway/.env`
(see [.env.example](gateway/.env.example)). Order: command-line flag > shell variable > `.env` > default.

**Bruno collection** ([gateway/bruno/](gateway/bruno/)): every endpoint, with tests. In Bruno: *Open Collection* →
`gateway/bruno`, choose the environment **Local**, and enter the secret variables `adminToken` and
`agentToken` once (the values from your `.env`; Bruno keeps them on your PC, not in the files).

- **Admin:** `Create job` sends a FHIR discharge letter (patient under *Vars*) and remembers its `jobId`
  for `Get job` and `Review`. Also: wrong name, invalid FHIR (400), wrong token (401), list, metrics.
- **Agent:** `Claim`, `Heartbeat`, `Report result` play the desktop agent, so the whole lifecycle can be
  tested without Windows. Don't use them while the real agent runs: they would take its jobs.

### Agent control panel (optional)

```powershell
.\.venv\Scripts\python.exe -m agent.ui      # or double-click run_agent_ui.bat
```

A small window instead of the command line: gateway URL, device, token, locator, JPEG quality, poll
interval, "one job only"; **Start / Stop**, a status line and a readable live log (same PHI filter as the
console). It runs the same pull loop in a background thread. **Stop** during a job works like a lost
lease: the agent stops before its next step and reports `needs_review`, so a human decides.
The panel opens at the right edge of the screen and must not cover the KIS (OCR would read it).

### M5 – OCR eval harness

```powershell
.\.venv\Scripts\python.exe -m eval.make_dataset    # starts its own Mini-KIS, writes eval/data/ (40 images + manifest)
.\.venv\Scripts\python.exe -m eval.run_ocr_eval    # ~20 s, prints the table, writes eval/results.md
```

The eval runs the agent's real `OcrLocator` on saved images (it only replaces "take a screenshot").
Scaling is simulated by resizing the image, as a Citrix client does.

### M6 – Observability

Every agent log line is one JSON object on stderr (`agent/observability.py`):

```json
{"time": "2026-12-14T16:15:10", "level": "INFO", "logger": "agent.engine.runner", "msg": "step done",
 "job_id": "JOB-01322716", "step_id": "save", "locator": "uia", "attempt": 1, "duration_ms": 4845, "result": "ok"}
```

- **Correlation:** `job_id` is on every line (a `ContextVar` set when a job starts), so one
  `grep JOB-…` shows the whole story, also next to the gateway's log.
- **No PHI, two layers:** the code only logs IDs, step names, durations and error types – never
  names, patient IDs, letter text or screenshots. As a safety net, `PhiFilter` knows the current
  job's PHI (patient ID, name and its parts, letter and its lines) and replaces it with
  `[PHI REDACTED]` in any message or field. Exceptions log only their type.
- **Metrics:** after each job a `metrics` line: jobs by status, success rate, mean duration per
  step, answers per locator and how often the chain fell back.

Check: `python -m pytest -q agent/tests/test_observability.py` (a careless log call gets redacted;
a whole fake job run logs no PHI and has `job_id` on every line).

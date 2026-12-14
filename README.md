# Operator Prototype

Interview-preparation prototype: a desktop agent that enters a discharge letter
(*Entlassbrief*) into a hospital system (KIS) by operating its UI.
See [SPEC.md](SPEC.md). Full README follows in M7.

## Setup (Windows, PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
winget install --id UB-Mannheim.TesseractOCR -e
```

Tesseract language files live in `tessdata/` (not in git): copy `eng.traineddata`
from `C:\Program Files\Tesseract-OCR\tessdata\` and download
[`deu.traineddata`](https://github.com/tesseract-ocr/tessdata_fast/raw/main/deu.traineddata).

## M1 – Mini-KIS

```powershell
.\.venv\Scripts\python.exe -m mini_kis.app --chaos low --seed 42   # run the app
.\.venv\Scripts\python.exe -m pytest -q                            # store + chaos tests
.\.venv\Scripts\python.exe -m mini_kis.check_uia --launch          # pywinauto finds controls
.\.venv\Scripts\python.exe -m mini_kis.check_ocr --launch          # Tesseract reads labels
```

Flags: `--chaos off|low|high`, `--seed <int>`, `--data <letters.json>`.
Patients: `P-1041` … `P-1045` (`P-1042` Anna Müller and `P-1043` Anna Möller are deliberately similar).

## M2 – Flow engine, primitives, guardrails

Start Mini-KIS first (a fresh `--data` file keeps test runs independent), then run a job:

```powershell
.\.venv\Scripts\python.exe -m mini_kis.app --chaos low --data $env:TEMP\letters.json
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json          # -> done
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_wrong_name.json  # -> needs_review
.\.venv\Scripts\python.exe -m pytest -q agent                                     # engine tests (fake KIS)
```

The agent uses the real mouse and keyboard: do not touch them while a job runs.
Running `job_ok.json` twice ends in `needs_review` on purpose (the letter is already saved);
use `--job-id JOB-xyz` for a new ID.

The flow is [agent/flows/mini_kis/v1/discharge_letter.yaml](agent/flows/mini_kis/v1/discharge_letter.yaml).
In production, flows would be stored centrally in the gateway and versioned; here they live in the agent folder.

## M3 – Locators (OCR, UI tree, vision stub)

```powershell
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json --new-id                       # chain: OCR, then UI tree
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json --new-id --locator ocr         # pixels only
.\.venv\Scripts\python.exe -m agent.main --job agent/examples/job_ok.json --new-id --locator ocr --jpeg-quality 90  # Citrix-like
```

`--new-id` gives the job a random numeric ID, so repeated runs do not collide.
The last log line shows which locator answered how often (fallbacks are logged).

- **OCR locator** ([agent/locators/ocr.py](agent/locators/ocr.py)): screenshot of the window's client area →
  grayscale, 3× upscale, threshold 130 → Tesseract `deu+eng`, `--psm 11` → word boxes → screen pixels.
  A field is "the white box next to its label" (`field: right|below` in the flow); the box is trusted
  only if all four sides end at a frame line.
- **UI tree locator** ([agent/locators/uia.py](agent/locators/uia.py)): pywinauto, by accessible name.
- **Vision locator** ([agent/locators/vision.py](agent/locators/vision.py)): stub, future work.

Known limits (all fail safe, i.e. end in `needs_review`): at JPEG 50/20 the OCR locator
does not trust the field boxes (the chain falls back to the UI tree); a saved-letters list
that is full to its bottom edge may hide rows, so absence cannot be checked; OCR is slow (~1.5 s per look).

## M4 – Gateway (Go)

Central job service: FHIR input, job states, leases, review. The agent **pulls** work
(hospital PCs sit behind firewalls; the gateway never calls them).

```bash
# in WSL
cd gateway
export GATEWAY_ADMIN_TOKEN=admin-dev GATEWAY_AGENT_TOKENS=pc-1=agent-dev
go run ./cmd/gateway -addr :8080 -db gateway.db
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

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

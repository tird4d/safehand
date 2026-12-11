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

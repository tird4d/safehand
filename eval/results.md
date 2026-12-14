40 images x 11 tasks (5 finds: the click point must be inside the control; 6 reads: exact text, letter >= 0.95).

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

No threshold separates right from wrong: a wrong answer had confidence 0.96. Confidence catches unreadable text, not misread letters. The agent uses 0.80: 9 wrong answers would pass it.

| Task | ok | wrong | none |
|---|---|---|---|
| find Patient-ID | 30 | 0 | 10 |
| find Entlassbrief | 25 | 0 | 15 |
| find Referenz | 10 | 0 | 30 |
| find Öffnen | 40 | 0 | 0 |
| find Speichern | 40 | 0 | 0 |
| read Patient-ID | 40 | 0 | 0 |
| read Name | 32 | 8 | 0 |
| read Geburtsdatum | 40 | 0 | 0 |
| read Station | 37 | 3 | 0 |
| read Referenz | 40 | 0 | 0 |
| read Entlassbrief | 25 | 0 | 15 |

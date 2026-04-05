# F1 Predictor — Web App

Pick any historical race, run the model (trained only on prior races), and compare predictions to reality.

## Setup

```bash
cd f1_predictor
py pip install -r requirements.txt
python app.py
```

Then open **http://localhost:5000** in your browser.

## First run

The app reads race results from `f1_data.db` (the same SQLite database your original script uses).

- If you already have `f1_data.db` from your existing predictor, just copy it here — the app will use it directly.
- If the DB is empty, populate it by running your original `fetch_historical_data()` function first.

The FastF1 cache (`fastf1_cache/`) is also shared — copy it over to avoid re-downloading.

## How it works

1. You select a season + race in the sidebar.
2. The backend loads qualifying grid positions for that race via FastF1.
3. It trains the model on **all DB rows before that race** (same or prior season).
4. Era weighting down-weights cross-regulation data (e.g. 2021 data is discounted when predicting a 2024 race).
5. Results show predicted finishing order, position change, and probability of improving 2+ places.

## Era definitions

| Era           | Years       | Notes                        |
|---------------|-------------|------------------------------|
| Hybrid V6     | 2014–2021   | First hybrid formula          |
| Ground Effect | 2022–2025   | New aero regs from 2022       |
| 2026 PU era   | 2026+       | New power unit + aero rules   |

Cross-era data weight = `(1 - α) × exp(-0.05 × |year_diff|)`  
Same-era data weight  = `1.0   × exp(-0.05 × |year_diff|)`

Adjust **α** in the sidebar slider (default 0.40).

## Project structure

```
f1_predictor/
├── app.py              ← Flask backend + prediction engine
├── requirements.txt
├── README.md
├── f1_data.db          ← copy your existing DB here
├── fastf1_cache/       ← copy your existing cache here
├── templates/
│   └── index.html
└── static/
    ├── css/style.css
    └── js/app.js
```

## Troubleshooting

**"Not enough historical data"** — your DB is empty. Run `fetch_historical_data()` from your original script first.

**"Could not load qualifying data"** — FastF1 couldn't fetch the session. Check your internet connection or FastF1 cache.

**Slow first prediction** — the model trains from scratch each time. For large DBs this can take 10–30 seconds. Results are not cached between requests.

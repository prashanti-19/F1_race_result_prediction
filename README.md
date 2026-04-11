# F1 Predictor — Web App

Pick any historical race, run the model (trained only on prior races), and compare predictions to reality.

## Setup

```bash
cd f1_predictor
py pip install -r requirements.txt
py app.py
```

Then open **http://localhost:5000** in your browser.

## First run

The app reads race results from `f1_data.db` (the same SQLite database your original script uses).

- If you already have `f1_data.db` — the app will use it directly.
- If the DB is empty, repopulate it first before running, this might take a while.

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
Currently working on:
Modularity and Increasing prediction accuracy

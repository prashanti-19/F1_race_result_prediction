"""
F1 Predictor — Flask Backend
Run: python app.py
Then open http://localhost:5000
"""

from flask import Flask, render_template, jsonify, request
import pandas as pd
import numpy as np
import fastf1
import sqlite3
import os
import warnings
import logging
import threading
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import (
    RandomForestClassifier, GradientBoostingClassifier,
    RandomForestRegressor, GradientBoostingRegressor, VotingRegressor,
    ExtraTreesClassifier
)
from sklearn.linear_model import Ridge
from sklearn.svm import SVC
from sklearn.metrics import precision_score, fbeta_score, accuracy_score
from sklearn.calibration import CalibratedClassifierCV
from sklearn.model_selection import StratifiedKFold, KFold
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
import time

warnings.filterwarnings('ignore')
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logging.getLogger('fastf1').setLevel(logging.ERROR)

app = Flask(__name__)

# ── Cache & DB ────────────────────────────────────────────────────────────────
CACHE_DIR = 'fastf1_cache'
DB_PATH   = 'f1_data.db'
if not os.path.exists(CACHE_DIR):
    os.makedirs(CACHE_DIR)
fastf1.Cache.enable_cache(CACHE_DIR)

# ── Constants ─────────────────────────────────────────────────────────────────
IMPROVEMENT_THRESHOLD = 1
MIN_DRIVER_FORM       = 0.05
DEFAULT_THRESHOLD     = 0.35
RANDOM_STATE          = 42
CV_SPLITS             = 3
POPULATE_START_YEAR   = 2018

# ── Regulation eras ───────────────────────────────────────────────────────────
REGULATION_ERAS = {
    range(2014, 2022): {"name": "Hybrid V6",     "id": "hybrid_v6"},
    range(2022, 2026): {"name": "Ground Effect",  "id": "ground_effect"},
    range(2026, 2030): {"name": "2026 PU Era",    "id": "pu_2026"},
}

def get_era(year: int) -> dict:
    for r, info in REGULATION_ERAS.items():
        if year in r:
            return info
    return {"name": "Unknown", "id": "unknown"}

def era_weight(train_year: int, target_year: int, alpha: float = 0.40) -> float:
    same = get_era(train_year)["id"] == get_era(target_year)["id"]
    base = 1.0 if same else (1.0 - alpha)
    decay = np.exp(-0.05 * abs(target_year - train_year))
    return base * decay

# ── Track metadata ────────────────────────────────────────────────────────────
TRACK_OT = {
    'Bahrain Grand Prix': 2, 'Saudi Arabian Grand Prix': 3, 'Australian Grand Prix': 2,
    'Japanese Grand Prix': 3, 'Chinese Grand Prix': 2, 'Miami Grand Prix': 3,
    'Emilia Romagna Grand Prix': 4, 'Monaco Grand Prix': 5, 'Canadian Grand Prix': 3,
    'Spanish Grand Prix': 3, 'Austrian Grand Prix': 1, 'British Grand Prix': 2,
    'Hungarian Grand Prix': 4, 'Belgian Grand Prix': 1, 'Dutch Grand Prix': 4,
    'Italian Grand Prix': 1, 'Azerbaijan Grand Prix': 2, 'Singapore Grand Prix': 5,
    'United States Grand Prix': 2, 'Mexico City Grand Prix': 3, 'São Paulo Grand Prix': 1,
    'Las Vegas Grand Prix': 2, 'Qatar Grand Prix': 2, 'Abu Dhabi Grand Prix': 3,
    'French Grand Prix': 2, 'Portuguese Grand Prix': 2, 'Turkish Grand Prix': 3,
    'Styrian Grand Prix': 1, 'Russian Grand Prix': 3,
}

COMPOUND_MAP = {
    'SOFT': 1, 'MEDIUM': 2, 'HARD': 3, 'INTERMEDIATE': 4, 'WET': 5,
    'UNKNOWN': 3, 'HYPERSOFT': 1, 'ULTRASOFT': 1, 'SUPERSOFT': 1,
}

# ── Auto-population state ─────────────────────────────────────────────────────
_populate_state = {
    "running": False,
    "done":    False,
    "progress": [],
    "total":    0,
    "completed": 0,
    "error":    None,
}

# ── DB helpers ────────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS race_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        year INTEGER, round INTEGER, race_name TEXT,
        driver_number INTEGER, driver_name TEXT, team TEXT,
        grid_position REAL, finish_position REAL, points REAL,
        pit_count INTEGER, pit_time_total REAL,
        UNIQUE(year, round, driver_number))''')
    c.execute('''CREATE TABLE IF NOT EXISTS race_meta (
        year INTEGER, round INTEGER, race_name TEXT,
        air_temp REAL, track_temp REAL, humidity REAL,
        rain_intensity INTEGER, sc_periods INTEGER,
        PRIMARY KEY(year, round))''')
    c.execute('''CREATE TABLE IF NOT EXISTS tire_strategy (
        year INTEGER, round INTEGER, driver_number INTEGER,
        starting_compound TEXT, compounds_used INTEGER,
        PRIMARY KEY(year, round, driver_number))''')
    conn.commit()
    conn.close()

def get_db_data(years):
    conn = sqlite3.connect(DB_PATH)
    ph = ','.join(['?'] * len(years))
    df = pd.read_sql_query(f'''
        SELECT r.*, m.air_temp, m.track_temp, m.humidity,
               m.rain_intensity, m.sc_periods,
               t.starting_compound, t.compounds_used
        FROM race_results r
        LEFT JOIN race_meta m ON r.year=m.year AND r.round=m.round
        LEFT JOIN tire_strategy t ON r.year=t.year AND r.round=t.round
            AND r.driver_number=t.driver_number
        WHERE r.year IN ({ph}) ORDER BY r.year, r.round
    ''', conn, params=years)
    conn.close()
    return df

def get_last_db_entry():
    """Return (year, round) of the most recent race stored in DB, or None."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT year, round FROM race_results ORDER BY year DESC, round DESC LIMIT 1")
    row = c.fetchone()
    conn.close()
    return (row[0], row[1]) if row else None

def is_db_empty():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM race_results")
    count = c.fetchone()[0]
    conn.close()
    return count == 0

def get_db_race_actual_results(year, round_num):
    """
    Return dict {driver_name -> finish_position} for a race already in DB.
    Returns None if not found.
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM race_results WHERE year=? AND round=?", (year, round_num))
    if c.fetchone()[0] == 0:
        conn.close()
        return None
    df = pd.read_sql_query(
        "SELECT driver_name, finish_position FROM race_results WHERE year=? AND round=?",
        conn, params=(year, round_num)
    )
    conn.close()
    return {row['driver_name']: row['finish_position'] for _, row in df.iterrows()}

# ── FastF1 race fetching ───────────────────────────────────────────────────────
def fetch_and_store_race(year, round_num):
    """Fetch one race from FastF1 and store in DB. Returns True on success."""
    try:
        session = fastf1.get_session(year, round_num, 'R')
        session.load(telemetry=False, weather=True, laps=True)

        results = session.results
        if results is None or len(results) == 0:
            return False

        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()

        race_name = session.event['EventName']

        # Weather / meta
        try:
            w = session.weather_data
            sc = session.track_status[session.track_status['Status'].isin(['4','5','6'])].shape[0] \
                 if hasattr(session, 'track_status') else 0
            meta = {
                'air_temp':       float(w['AirTemp'].mean()),
                'track_temp':     float(w['TrackTemp'].mean()),
                'humidity':       float(w['Humidity'].mean()),
                'rain_intensity': int((w['Rainfall']==1).any()),
                'sc_periods':     sc,
            }
        except Exception:
            meta = {'air_temp':25,'track_temp':35,'humidity':50,'rain_intensity':0,'sc_periods':0}

        c.execute('''INSERT OR REPLACE INTO race_meta
            (year, round, race_name, air_temp, track_temp, humidity, rain_intensity, sc_periods)
            VALUES (?,?,?,?,?,?,?,?)''',
            (year, round_num, race_name,
             meta['air_temp'], meta['track_temp'], meta['humidity'],
             meta['rain_intensity'], meta['sc_periods']))

        # Tire strategy
        try:
            laps = session.laps
            for driver_num in laps['DriverNumber'].unique():
                drv_laps = laps[laps['DriverNumber'] == driver_num]
                compounds = drv_laps['Compound'].dropna().unique().tolist()
                start_compound = drv_laps.iloc[0]['Compound'] if len(drv_laps) > 0 else 'UNKNOWN'
                c.execute('''INSERT OR REPLACE INTO tire_strategy
                    (year, round, driver_number, starting_compound, compounds_used)
                    VALUES (?,?,?,?,?)''',
                    (year, round_num, int(str(driver_num)) if str(driver_num).isdigit() else 0,
                     str(start_compound), len(compounds)))
        except Exception:
            pass

        # Qualifying grid positions
        try:
            q_session = fastf1.get_session(year, round_num, 'Q')
            q_session.load(telemetry=False, weather=False, laps=False)
            grid_map = {}
            for _, d in q_session.results.iterrows():
                grid_map[str(d.get('DriverNumber', ''))] = int(d.get('Position', 0))
        except Exception:
            grid_map = {}

        # Pit data
        try:
            laps = session.laps
            pit_data = {}
            for driver_num in laps['DriverNumber'].unique():
                drv_laps = laps[laps['DriverNumber'] == driver_num]
                pit_stops = drv_laps[drv_laps['PitOutTime'].notna()]
                pit_count = len(pit_stops)
                pit_time = 0.0
                if 'PitInTime' in drv_laps.columns and 'PitOutTime' in drv_laps.columns:
                    for _, pl in pit_stops.iterrows():
                        try:
                            pit_time += (pl['PitOutTime'] - pl['PitInTime']).total_seconds()
                        except Exception:
                            pass
                pit_data[str(driver_num)] = {'count': pit_count, 'total': pit_time}
        except Exception:
            pit_data = {}

        # Race results
        for _, driver in results.iterrows():
            drv_num = str(driver.get('DriverNumber', ''))
            finish_pos = driver.get('Position', None)
            try:
                finish_pos = float(finish_pos)
            except Exception:
                finish_pos = 20.0

            grid_pos = grid_map.get(drv_num, None)
            if grid_pos is None:
                grid_pos = float(driver.get('GridPosition', 0))

            pts  = float(driver.get('Points', 0))
            name = str(driver.get('Abbreviation', '?'))
            team = str(driver.get('TeamName', 'Unknown'))
            pd_info = pit_data.get(drv_num, {'count': 2, 'total': 0.0})

            c.execute('''INSERT OR REPLACE INTO race_results
                (year, round, race_name, driver_number, driver_name, team,
                 grid_position, finish_position, points, pit_count, pit_time_total)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
                (year, round_num, race_name,
                 int(drv_num) if drv_num.isdigit() else 0,
                 name, team, float(grid_pos), finish_pos, pts,
                 pd_info['count'], pd_info['total']))

        conn.commit()
        conn.close()
        return True
    except Exception as e:
        logger.warning(f"Failed to fetch {year} R{round_num}: {e}")
        return False

def _populate_worker_list(to_fetch):
    global _populate_state
    _populate_state["running"]   = True
    _populate_state["done"]      = False
    _populate_state["error"]     = None
    _populate_state["progress"]  = []
    _populate_state["completed"] = 0
    _populate_state["total"]     = len(to_fetch)

    try:
        _populate_state["progress"].append(f"Found {len(to_fetch)} missing races…")
        for (yr, rnd) in to_fetch:
            _populate_state["progress"].append(f"⏳ Fetching {yr} R{rnd}…")
            ok = fetch_and_store_race(yr, rnd)
            _populate_state["completed"] += 1
            if ok:
                _populate_state["progress"].append(f"✅ {yr} R{rnd} stored")
            else:
                _populate_state["progress"].append(f"⚠️  {yr} R{rnd} skipped (no data yet)")
            if len(_populate_state["progress"]) > 300:
                _populate_state["progress"] = _populate_state["progress"][-150:]

        _populate_state["done"]    = True
        _populate_state["running"] = False
        _populate_state["progress"].append("🏁 Done — all gaps filled!")
    except Exception as e:
        _populate_state["error"]   = str(e)
        _populate_state["running"] = False

def start_population():
    if _populate_state["running"]:
        return False, "Already running"

    # Find ALL missing (year, round) pairs, not just resume from last
    import datetime
    current_year = datetime.datetime.now().year

    missing = []
    for yr in range(POPULATE_START_YEAR, current_year + 1):
        try:
            sched = fastf1.get_event_schedule(yr, include_testing=False)
            all_rounds = sorted(sched['RoundNumber'].tolist())
        except Exception:
            continue

        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT DISTINCT round FROM race_results WHERE year=?", (yr,))
        stored_rounds = {row[0] for row in c.fetchall()}
        conn.close()

        for rnd in all_rounds:
            if rnd not in stored_rounds:
                missing.append((yr, rnd))

    if not missing:
        return False, "DB is already complete — no missing races found"

    t = threading.Thread(target=_populate_worker_list, args=(missing,), daemon=True)
    t.start()
    return True, f"Found {len(missing)} missing races to fetch"

# ── FastF1 helpers ────────────────────────────────────────────────────────────
def load_grid(year, round_num):
    # First try to read grid from DB (fast, no network needed)
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query(
        """SELECT driver_number, driver_name, team, grid_position
           FROM race_results
           WHERE year=? AND round=?
           AND grid_position > 0
           ORDER BY grid_position""",
        conn, params=(year, round_num)
    )
    conn.close()

    if len(df) > 0:
        return df.to_dict('records')

    # Fall back to FastF1 (future races or races not in DB yet)
    try:
        q = fastf1.get_session(year, round_num, 'Q')
        q.load(telemetry=False, weather=False, laps=False)
        rows = []
        for _, d in q.results.sort_values('Position').iterrows():
            rows.append({
                'driver_number': int(d.get('DriverNumber', 0)),
                'driver_name':   str(d.get('Abbreviation', '?')),
                'team':          str(d.get('TeamName', 'Unknown')),
                'grid_position': int(d.get('Position', 0)),
            })
        return rows
    except Exception as e:
        logger.warning(f"Quali load failed: {e}")
        return []
    
def load_quali_gaps(year, round_num):
    # For past races, gaps aren't critical — skip the FastF1 call
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM race_results WHERE year=? AND round=?", (year, round_num))
    in_db = c.fetchone()[0] > 0
    conn.close()
    if in_db:
        return {}   # will use default 0.5 — fast path
    # only hit FastF1 for future races
    try:
        q = fastf1.get_session(year, round_num, 'Q')
        q.load(telemetry=False, weather=False, laps=True)
        pole = q.laps.pick_fastest().LapTime.total_seconds()
        laps = q.laps.pick_quicklaps()
        laps = laps[laps['LapTime'].notna()]
        fastest = laps.loc[laps.groupby('DriverNumber')['LapTime'].idxmin()]
        gaps = {int(r.DriverNumber): r.LapTime.total_seconds() - pole
                for _, r in fastest.iterrows()}
        mx = max(gaps.values()) or 1
        return {k: v/mx for k, v in gaps.items()}
    except Exception:
        return {}

def load_race_meta(year, round_num):
    # Read from DB first
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "SELECT air_temp, track_temp, humidity, rain_intensity, sc_periods FROM race_meta WHERE year=? AND round=?",
        (year, round_num)
    )
    row = c.fetchone()
    conn.close()

    if row:
        return {
            'air_temp':       row[0] or 25,
            'track_temp':     row[1] or 35,
            'humidity':       row[2] or 50,
            'rain_intensity': row[3] or 0,
            'sc_periods':     row[4] or 0,
        }

    # Fall back to FastF1
    try:
        s = fastf1.get_session(year, round_num, 'R')
        s.load(telemetry=False, weather=True, laps=False)
        w = s.weather_data
        sc = s.track_status[s.track_status['Status'].isin(['4','5','6'])].shape[0] \
             if hasattr(s, 'track_status') else 0
        return {
            'air_temp':       float(w['AirTemp'].mean()),
            'track_temp':     float(w['TrackTemp'].mean()),
            'humidity':       float(w['Humidity'].mean()),
            'rain_intensity': int((w['Rainfall']==1).any()),
            'sc_periods':     sc,
        }
    except Exception:
        return {'air_temp':25,'track_temp':35,'humidity':50,'rain_intensity':0,'sc_periods':0}
    
def load_schedule(year):
    try:
        sched = fastf1.get_event_schedule(year, include_testing=False)
        return sched[['RoundNumber','EventName']].rename(
            columns={'RoundNumber':'round','EventName':'name'}).to_dict('records')
    except Exception:
        return []

# ── Feature engineering ───────────────────────────────────────────────────────
def get_grid_zone(g):
    if g <= 5:   return 'TOP'
    if g <= 15:  return 'MID'
    return 'BOTTOM'

def clone_model(m):
    return m.__class__(**m.get_params())

def build_features(df, ref_year, ref_round):
    df = df.copy()
    df['position_change'] = df['grid_position'] - df['finish_position']
    df['improved'] = (df['position_change'] >= IMPROVEMENT_THRESHOLD).astype(int)
    # Stronger signal: also mark as improved if they finish top 10 from outside top 10
    top10_bonus = ((df['finish_position'] <= 10) & (df['grid_position'] > 10)).astype(int)
    df['improved'] = ((df['improved'] == 1) | (top10_bonus == 1)).astype(int)
    df = df[df['grid_position'] > 1].copy()
    df = df[df['finish_position'].between(1, 20)].copy()

    # Era-aware recency weight
    df['era_w'] = df.apply(lambda r: era_weight(int(r['year']), ref_year), axis=1)
    df['race_recency'] = (ref_year - df['year']) * 24 + (ref_round - df['round'])
    df['recency_w'] = np.exp(-0.08 * df['race_recency']) * df['era_w']

    max_pts = df['points'].max() or 1
    for dn in df['driver_number'].unique():
        m = df['driver_number'] == dn
        w = df.loc[m, 'recency_w']
        tw = w.sum()
        if tw > 0:
            df.loc[m, 'driver_skill_w'] = (df.loc[m,'points'] * w).sum() / (tw * (max_pts+1))
            df.loc[m, 'driver_form_w'] = max(
                (df.loc[m,'improved'] * w).sum() / tw, MIN_DRIVER_FORM)
        else:
            df.loc[m, 'driver_skill_w'] = 0.5
            df.loc[m, 'driver_form_w'] = MIN_DRIVER_FORM

    # DNF rate
    df['is_dnf'] = ((df['finish_position']>19)|df['finish_position'].isna()).astype(int)
    dnf_rate = df.groupby('driver_number')['is_dnf'].mean().clip(0, 0.5)
    df['driver_dnf_rate'] = df['driver_number'].map(dnf_rate).fillna(0.05)

    # Finish stdev
    stdev = df.groupby('driver_number')['finish_position'].std().fillna(0)
    mx = stdev.max() or 1
    df['driver_finish_stdev'] = df['driver_number'].map(stdev/mx).fillna(0.5)

    # Podium rate
    df['is_podium'] = (df['finish_position'] <= 3).astype(int)
    podium_rate = df.groupby('driver_number')['is_podium'].mean()
    df['driver_podium_rate'] = df['driver_number'].map(podium_rate).fillna(0)

    # Points per race (normalised)
    pts_per_race = df.groupby('driver_number')['points'].mean()
    max_ppr = pts_per_race.max() or 1
    df['driver_pts_per_race'] = df['driver_number'].map(pts_per_race / max_ppr).fillna(0)

    # Recent form (last 5 races per driver)
    df_sorted = df.sort_values(['year', 'round'])
    recent_form = {}
    for dn in df['driver_number'].unique():
        d_rows = df_sorted[df_sorted['driver_number'] == dn].tail(5)
        recent_form[dn] = d_rows['improved'].mean() if len(d_rows) > 0 else 0.0
    df['driver_recent_form'] = df['driver_number'].map(recent_form).fillna(0.0)

    # Team grid delta
    t_avg = df.groupby('team')['grid_position'].mean()
    df['team_grid_delta'] = df['grid_position'] - df['team'].map(t_avg)
    rng = df['team_grid_delta'].max() - df['team_grid_delta'].min() or 1
    df['team_grid_delta'] = (df['team_grid_delta'] - df['team_grid_delta'].min()) / rng

    # Track overtaking
    df['ot_norm'] = df['race_name'].map(TRACK_OT).fillna(3) / 5
    df['track_temp_norm'] = df['track_temp'].fillna(30) / (df['track_temp'].max() or 50)
    df['rain_intensity'] = df['rain_intensity'].fillna(0)
    df['sc_prob_norm'] = df.groupby('race_name')['sc_periods'].transform('mean').fillna(0)
    mx_sc = df['sc_prob_norm'].max() or 1
    df['sc_prob_norm'] /= mx_sc

    # Tire
    df['compound_enc'] = df['starting_compound'].map(COMPOUND_MAP).fillna(3)
    mx_c = df['compounds_used'].max() or 3
    df['strat_norm'] = df['compounds_used'].fillna(2) / mx_c

    # Team encoding
    teams = sorted(df['team'].unique())
    t_map = {t: i for i,t in enumerate(teams)}
    df['team_enc'] = df['team'].map(t_map).fillna(0)

    # Driver skill / form
    df['driver_skill'] = df['points'] / (max_pts+1)
    cons = df.groupby('driver_number')['points'].transform('std').fillna(0)
    df['driver_cons'] = cons / (cons.max() or 1)
    df['driver_form'] = df.groupby('driver_number')['improved'].transform('mean').clip(lower=MIN_DRIVER_FORM)
    df['team_form'] = df.groupby('team')['improved'].transform('mean')

    # Team points normalised
    team_pts = df.groupby('team')['points'].mean()
    max_tpts = team_pts.max() or 1
    df['team_pts_norm'] = df['team'].map(team_pts / max_tpts).fillna(0.3)

    # Grid penalty
    avg_grid = df.groupby('driver_number')['grid_position'].transform('mean')
    gp = df['grid_position'] - avg_grid
    df['grid_penalty'] = (gp - gp.mean()) / (gp.std() or 1)

    # Pit efficiency
    avg_p = df.groupby('grid_position')['pit_count'].transform('mean').fillna(2)
    df['pit_eff'] = df['pit_count'].fillna(2) / (avg_p + 0.1)
    mx_pt = df['pit_time_total'].max() or 1
    df['pit_speed'] = (mx_pt - df['pit_time_total'].fillna(mx_pt)) / (mx_pt+0.1)

    # Interaction features
    df['grid_ot_ix'] = df['grid_position'] * df['ot_norm']
    df['combined_form'] = df['driver_form'] * df['team_form']
    df['grid_norm'] = df['grid_position'] / 20.0

    # Placeholder live features
    df['q_gap_norm']    = 0.5
    df['fp2_pace_norm'] = 0.5
    df['champ_rank']    = 0.5
    df['momentum']      = 0.0

    # Historical improvement rate at this specific track
    df['track_improve_rate'] = df.groupby(['driver_number', 'race_name'])['improved'].transform('mean').fillna(df['driver_form'])
    
    # Grid position relative to field median
    df['grid_vs_median'] = df['grid_position'] - df.groupby(['year','round'])['grid_position'].transform('median')
    return df, t_map, teams

FEATURE_COLS = [
    'grid_position','grid_norm','team_enc',
    'driver_skill_w','driver_cons','driver_form_w','driver_recent_form',
    'driver_podium_rate','driver_pts_per_race',
    'grid_penalty','team_form','team_pts_norm',
    'driver_dnf_rate','driver_finish_stdev',
    'team_grid_delta','ot_norm','sc_prob_norm','track_temp_norm','rain_intensity',
    'q_gap_norm','fp2_pace_norm','champ_rank','compound_enc','strat_norm',
    'grid_ot_ix','combined_form','momentum',
    'track_improve_rate', 'grid_vs_median',
]

# ── Prediction engine ─────────────────────────────────────────────────────────
def run_prediction(target_year: int, target_round: int, era_alpha: float = 0.40):
    t0 = time.time()

    # 1. Load training data — STRICTLY before the target race
    train_years = list(range(max(2018, target_year - 5), target_year + 1))
    raw = get_db_data(train_years)
    hist = raw[
        (raw['year'] < target_year) |
        ((raw['year'] == target_year) & (raw['round'] < target_round))
    ].copy()

    target_era = get_era(target_year)['id']
    hist['_era'] = hist['year'].apply(lambda y: get_era(int(y))['id'])
    hist['_ew']  = hist['year'].apply(lambda y: era_weight(int(y), target_year))
    hist = hist[hist['_ew'] > 0.15].copy()   # drop data contributing less than 15%
    hist = hist.drop(columns=['_era', '_ew'])

    if len(hist) < 20:
        return {"error": "Not enough historical data in the database. "
                         "Use the 'Populate DB' button to auto-fetch data."}

    # 2. Feature engineering
    hist_clean = hist[hist['finish_position'].notna()].copy()
    hist_clean, t_map, teams = build_features(hist_clean, target_year, target_round)
    for col in FEATURE_COLS:
        if col not in hist_clean.columns:
            hist_clean[col] = 0.0

    X = hist_clean[FEATURE_COLS].fillna(0).values
    y_cls = hist_clean['improved'].values
    y_reg = hist_clean['finish_position'].values

    scaler = StandardScaler()
    X_sc = scaler.fit_transform(X)

    # 3. Regression
    reg = HistGradientBoostingRegressor(
        max_iter=300, max_depth=5, learning_rate=0.05,
        min_samples_leaf=15, random_state=RANDOM_STATE,
        early_stopping=False
    )
    kf = KFold(n_splits=3, shuffle=True, random_state=RANDOM_STATE)
    reg_maes = []
    sample_w_all = hist_clean['recency_w'].values
    sample_w_all = sample_w_all / sample_w_all.sum() * len(sample_w_all)
    for tr, va in kf.split(X_sc):
        reg.fit(X_sc[tr], y_reg[tr], sample_weight=sample_w_all[tr])
        reg_maes.append(np.mean(np.abs(reg.predict(X_sc[va]) - y_reg[va])))
    reg.fit(X_sc, y_reg, sample_weight=sample_w_all)

    # 4. Classification
    clf_defs = {
        'hgb': HistGradientBoostingClassifier(
                    max_iter=300, max_depth=5, learning_rate=0.05,
                    min_samples_leaf=15, random_state=RANDOM_STATE,
                    class_weight='balanced', early_stopping=False),
        'rf':  RandomForestClassifier(
                    n_estimators=100, random_state=RANDOM_STATE,
                    max_depth=8, class_weight='balanced',
                    min_samples_leaf=3, n_jobs=-1),
    }
    skf = StratifiedKFold(n_splits=3, shuffle=True, random_state=RANDOM_STATE)
    thresholds_per_fold = []
    fold_accs = []

    for tr, va in skf.split(X_sc, y_cls):
        X_tr, X_va = X_sc[tr], X_sc[va]
        y_tr, y_va = y_cls[tr], y_cls[va]
        sw_tr = sample_w_all[tr]

        fold_probs = []
        for name, m in clf_defs.items():
            mc = clone_model(m)
            try:
                mc.fit(X_tr, y_tr, sample_weight=sw_tr)
            except TypeError:
                mc.fit(X_tr, y_tr)
            fold_probs.append(mc.predict_proba(X_va)[:, 1])

        probs = np.mean(fold_probs, axis=0)
        zones = pd.Series(hist_clean.iloc[va]['grid_position'].values).apply(get_grid_zone)
        fold_t = {}
        for zone in ['TOP', 'MID', 'BOTTOM']:
            zm = zones.values == zone
            if zm.sum() < 5:
                fold_t[zone] = DEFAULT_THRESHOLD
                continue
            zp, za = probs[zm], y_va[zm]
            best_t, best_acc = DEFAULT_THRESHOLD, -1
            for t in np.linspace(0.15, 0.65, 30):
                p = (zp > t).astype(int)
                if p.sum() == 0: continue
                acc = accuracy_score(za, p)
                if acc > best_acc:
                    best_acc, best_t = acc, t
            fold_t[zone] = best_t
        thresholds_per_fold.append(fold_t)
        preds = [1 if probs[i] > fold_t[zones.values[i]] else 0
                 for i in range(len(probs))]
        fold_accs.append(accuracy_score(y_va, preds))

    adaptive_t = {z: float(np.mean([f[z] for f in thresholds_per_fold]))
                  for z in ['TOP', 'MID', 'BOTTOM']}

    # 5. Final classifiers — no CalibratedClassifierCV, direct predict_proba
    cal_models = {}
    for name, m in clf_defs.items():
        mc = clone_model(m)
        try:
            mc.fit(X_sc, y_cls, sample_weight=sample_w_all)
        except TypeError:
            mc.fit(X_sc, y_cls)
        cal_models[name] = mc

    # Feature importance
    fi = dict(zip(FEATURE_COLS, clf_defs['rf'].__class__(
        n_estimators=50, random_state=RANDOM_STATE, n_jobs=-1
    ).fit(X_sc, y_cls).feature_importances_.tolist()))

    # 6. Load qualifying grid for target race
    grid = load_grid(target_year, target_round)
    if not grid:
        return {"error": f"Could not load qualifying data for {target_year} round {target_round}. "
                         "Check your FastF1 cache or internet connection."}

    q_gaps = load_quali_gaps(target_year, target_round)
    meta   = load_race_meta(target_year, target_round)

    # 7. Build prediction rows
    sched = load_schedule(target_year)
    race_name = next((r['name'] for r in sched if r['round'] == target_round),
                     f"Round {target_round}")

    ot_norm = TRACK_OT.get(race_name, 3) / 5
    mx_tt   = hist_clean['track_temp'].max() or 50
    mx_sc   = hist_clean['sc_prob_norm'].max() or 1

    driver_stats = {}
    for dn in hist_clean['driver_number'].unique():
        dh = hist_clean[hist_clean['driver_number'] == dn]
        driver_stats[dn] = {
            'skill':        dh['driver_skill_w'].mean(),
            'cons':         dh['driver_cons'].mean(),
            'form':         dh['driver_form_w'].mean(),
            'recent_form':  dh['driver_recent_form'].mean(),
            'dnf_rate':     dh['driver_dnf_rate'].mean(),
            'fin_stdev':    dh['driver_finish_stdev'].mean(),
            'podium_rate':  dh['driver_podium_rate'].mean(),
            'pts_per_race': dh['driver_pts_per_race'].mean(),
        }
    team_form_map = {t: hist_clean[hist_clean['team']==t]['team_form'].mean()
                     for t in hist_clean['team'].unique()}
    team_pts_map  = {t: hist_clean[hist_clean['team']==t]['team_pts_norm'].mean()
                     for t in hist_clean['team'].unique()}
    t_avg_grid    = hist[hist['finish_position'].notna()].groupby('team')['grid_position'].mean()
    t_delta_min   = hist_clean['team_grid_delta'].min()
    t_delta_rng   = hist_clean['team_grid_delta'].max() - t_delta_min or 1

    rows = []
    for d in grid:
        dn   = d['driver_number']
        team = d['team']
        gp   = float(d['grid_position'])
        st   = driver_stats.get(dn, {})
        t_av = t_avg_grid.get(team, gp)
        t_dl = ((gp - t_av) - t_delta_min) / t_delta_rng

        rows.append({
            'driver_number':       dn,
            'driver_name':         d['driver_name'],
            'team':                team,
            'grid_position':       gp,
            'grid_norm':           gp / 20.0,
            'team_enc':            t_map.get(team, 0),
            'driver_skill_w':      st.get('skill',        0.5),
            'driver_cons':         st.get('cons',         0.5),
            'driver_form_w':       st.get('form',         MIN_DRIVER_FORM),
            'driver_recent_form':  st.get('recent_form',  0.0),
            'driver_podium_rate':  st.get('podium_rate',  0.0),
            'driver_pts_per_race': st.get('pts_per_race', 0.3),
            'grid_penalty':        0.0,
            'team_form':           team_form_map.get(team, 0.5),
            'team_pts_norm':       team_pts_map.get(team,  0.3),
            'driver_dnf_rate':     st.get('dnf_rate',     0.05),
            'driver_finish_stdev': st.get('fin_stdev',    0.5),
            'team_grid_delta':     t_dl,
            'ot_norm':             ot_norm,
            'sc_prob_norm':        meta['sc_periods'] / (mx_sc + 0.001),
            'track_temp_norm':     meta['track_temp']  / (mx_tt + 0.001),
            'rain_intensity':      meta['rain_intensity'],
            'q_gap_norm':          q_gaps.get(dn, 0.5),
            'fp2_pace_norm':       0.5,
            'champ_rank':          0.5,
            'compound_enc':        3,
            'strat_norm':          0.5,
            'grid_ot_ix':          gp * ot_norm,
            'combined_form':       st.get('form', MIN_DRIVER_FORM) * team_form_map.get(team, 0.5),
            'momentum':            0.0,
            'track_improve_rate':  st.get('form', MIN_DRIVER_FORM),
            'grid_vs_median':      gp - 10.5,
        })

    pred_df = pd.DataFrame(rows)
    X_pred  = scaler.transform(pred_df[FEATURE_COLS].fillna(0))

    # 8. Predict
    probs      = np.mean([c.predict_proba(X_pred)[:,1]
                          for c in cal_models.values()], axis=0)
    raw_finish = reg.predict(X_pred)

    ZONE_BIAS = {'TOP': 0.0, 'MID': 0.0, 'BOTTOM': 2.5}
    results = []
    for i, (_, row) in enumerate(pred_df.iterrows()):
        zone     = get_grid_zone(row['grid_position'])
        pred_fin = float(np.clip(raw_finish[i] + ZONE_BIAS[zone], 1, 20))
        pos_chg  = row['grid_position'] - pred_fin
        prob_val = float(probs[i])
        improves = 1 if prob_val > adaptive_t.get(zone, DEFAULT_THRESHOLD) else 0
        results.append({
            'driver_name':   row['driver_name'],
            'team':          row['team'],
            'grid_position': int(row['grid_position']),
            'zone':          zone,
            'pred_finish':   round(pred_fin, 1),
            'pos_change':    round(pos_chg, 1),
            'prob_improve':  round(prob_val * 100, 1),
            'improves':      improves,
            'prediction':    'IMPROVE' if improves else 'NO IMPROVE',
        })

    results.sort(key=lambda x: x['pred_finish'])

    era_info = get_era(target_year)
    train_era_breakdown = []
    for ty in sorted(set(hist_clean['year'].unique())):
        w    = era_weight(int(ty), target_year, era_alpha)
        same = get_era(int(ty))['id'] == era_info['id']
        train_era_breakdown.append({
            'year': int(ty), 'weight': round(w, 3),
            'same_era': same, 'era_name': get_era(int(ty))['name'],
        })

    # 9. Auto-load actuals from DB if this race is already stored
    actuals = get_db_race_actual_results(target_year, target_round)

    elapsed = round(time.time() - t0, 1)
    return {
        'race_name':      race_name,
        'target_year':    target_year,
        'target_round':   target_round,
        'era':            era_info,
        'results':        results,
        'actuals':        actuals,   # None = future race, dict = already in DB
        'metrics': {
            'reg_mae':       round(float(np.mean(reg_maes)), 3),
            'clf_acc':       round(float(np.mean(fold_accs)), 3),
            'clf_acc_std':   round(float(np.std(fold_accs)),  3),
            'train_samples': len(hist_clean),
            'positives':     int(y_cls.sum()),
            'pos_rate':      round(float(y_cls.mean()*100), 1),
        },
        'thresholds':         adaptive_t,
        'feature_importance': sorted(fi.items(), key=lambda x: -x[1])[:10],
        'era_breakdown':      train_era_breakdown,
        'elapsed_s':          elapsed,
    }

# ── Routes ────────────────────────────────────────────────────────────────────
init_db()

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/schedule/<int:year>')
def api_schedule(year):
    races = load_schedule(year)
    return jsonify({'races': races})

@app.route('/api/predict', methods=['POST'])
def api_predict():
    data   = request.json or {}
    year   = int(data.get('year',  2024))
    round_ = int(data.get('round', 1))
    alpha  = float(data.get('era_alpha', 0.40))
    try:
        result = run_prediction(year, round_, alpha)
        return jsonify(result)
    except Exception as e:
        logger.exception("Prediction error")
        return jsonify({'error': str(e)}), 500

@app.route('/api/eras')
def api_eras():
    eras = {}
    for yr in range(2014, 2027):
        eras[yr] = get_era(yr)
    return jsonify(eras)

@app.route('/api/db/status')
def api_db_status():
    empty = is_db_empty()
    last  = get_last_db_entry()
    return jsonify({
        'empty':      empty,
        'last_year':  last[0] if last else None,
        'last_round': last[1] if last else None,
        'populate': {
            'running':   _populate_state['running'],
            'done':      _populate_state['done'],
            'total':     _populate_state['total'],
            'completed': _populate_state['completed'],
            'progress':  _populate_state['progress'][-20:],
            'error':     _populate_state['error'],
        }
    })

@app.route('/api/db/populate', methods=['POST'])
def api_db_populate():
    ok, msg = start_population()
    return jsonify({'started': ok, 'message': msg})

if __name__ == '__main__':
    print("\n🏎  F1 Predictor starting at http://localhost:5000\n")
    app.run(debug=True, port=5000)

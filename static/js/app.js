/* F1 Predictor — frontend JS */

const TEAM_COLORS = {
  "McLaren": "#FF8000", "Red Bull Racing": "#3671C6", "Red Bull": "#3671C6",
  "Ferrari": "#E8002D", "Mercedes": "#27F4D2", "Aston Martin": "#358C75",
  "Alpine": "#0093CC", "Williams": "#64C4FF", "Racing Bulls": "#6692FF",
  "VCARB": "#6692FF", "Haas F1 Team": "#B6BABD", "Haas": "#B6BABD",
  "Kick Sauber": "#52E252", "Sauber": "#52E252", "Alfa Romeo": "#C92D4B",
  "AlphaTauri": "#5E8FAA",
};

const ERA_LABELS = {
  "hybrid_v6":     "Hybrid V6 era",
  "ground_effect": "Ground effect era",
  "pu_2026":       "2026 PU era",
};

let lastResult      = null;
let populatePoller  = null;

// ── Init ──────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  loadSchedule();
  setupTabs();
  setupForm();
  checkDbStatus();

  document.getElementById('yearSel').addEventListener('change', loadSchedule);
  document.getElementById('alphaSlider').addEventListener('input', e => {
    document.getElementById('alphaVal').textContent = (e.target.value / 100).toFixed(2);
  });
});

// ── DB Status ────────────────────────────────────────────────────────────────
async function checkDbStatus() {
  try {
    const res  = await fetch('/api/db/status');
    const data = await res.json();
    renderDbBanner(data);

    // If still populating, keep polling
    if (data.populate.running) {
      if (!populatePoller) {
        populatePoller = setInterval(checkDbStatus, 3000);
      }
    } else {
      clearInterval(populatePoller);
      populatePoller = null;
    }
  } catch (e) {
    console.warn('DB status check failed:', e);
  }
}

function renderDbBanner(data) {
  const container = document.getElementById('dbBanner');
  if (!container) return;

  const { empty, last_year, last_round, populate } = data;
  const { running, done, total, completed, progress, error } = populate;

  if (running) {
    const pct = total > 0 ? Math.round(completed / total * 100) : 0;
    container.className = 'db-banner db-populating';
    container.innerHTML = `
      <div class="db-banner-title">⚙️ Fetching race data…</div>
      <div>${completed} / ${total} races (${pct}%)</div>
      <div class="populate-progress">
        <div class="populate-progress-fill" style="width:${pct}%"></div>
      </div>
      <div class="populate-log" id="populateLog">
        ${(progress || []).map(l => `<p>${l}</p>`).join('')}
      </div>
    `;
    // auto-scroll log
    const log = document.getElementById('populateLog');
    if (log) log.scrollTop = log.scrollHeight;
    return;
  }

  if (error) {
    container.className = 'db-banner db-empty';
    container.innerHTML = `
      <div class="db-banner-title">⚠️ Populate error</div>
      <div style="color:var(--red-soft);font-size:11px;margin-bottom:6px;">${error}</div>
      <button class="btn-populate" onclick="triggerPopulate()">Retry</button>
    `;
    return;
  }

  if (empty) {
    container.className = 'db-banner db-empty';
    container.innerHTML = `
      <div class="db-banner-title">⚠️ Database is empty</div>
      <div style="margin-bottom:4px;">No race data found. Click below to auto-fetch from FastF1.</div>
      <button class="btn-populate" onclick="triggerPopulate()">🔄 Populate DB</button>
    `;
    return;
  }

  if (done || (!running && last_year)) {
    const resumeMsg = last_year
      ? `Last entry: ${last_year} R${last_round}`
      : 'DB populated';
    container.className = 'db-banner db-ok';
    container.innerHTML = `
      <div class="db-banner-title" style="color:var(--green);">✅ DB ready</div>
      <div>${resumeMsg}</div>
      <button class="btn-populate" style="background:var(--bg3);color:var(--text);border:1px solid var(--border2);"
              onclick="triggerPopulate()">↺ Update (resume)</button>
    `;
    return;
  }

  // Default: DB has data, populate never run this session
  container.className = 'db-banner';
  container.innerHTML = `
    <div class="db-banner-title">📦 DB</div>
    <div>${last_year ? `Last: ${last_year} R${last_round}` : 'Status unknown'}</div>
    <button class="btn-populate" style="background:var(--bg3);color:var(--text);border:1px solid var(--border2);"
            onclick="triggerPopulate()">↺ Update DB</button>
  `;
}

async function triggerPopulate() {
  try {
    const res  = await fetch('/api/db/populate', { method: 'POST' });
    const data = await res.json();
    console.log('Populate response:', data);
    if (data.started) {
      // Start polling
      if (!populatePoller) {
        populatePoller = setInterval(checkDbStatus, 3000);
      }
      checkDbStatus();
    } else {
      alert(data.message || 'Could not start population.');
    }
  } catch (e) {
    alert('Failed to start population: ' + e.message);
  }
}

window.triggerPopulate = triggerPopulate;

// ── Schedule ──────────────────────────────────────────────────────────────────
async function loadSchedule() {
  const year = document.getElementById('yearSel').value;
  const sel  = document.getElementById('raceSel');
  sel.innerHTML = '<option>Loading…</option>';
  try {
    const res  = await fetch(`/api/schedule/${year}`);
    const data = await res.json();
    if (!data.races || data.races.length === 0) {
      sel.innerHTML = '<option>No data</option>';
      return;
    }
    sel.innerHTML = data.races.map(r =>
      `<option value="${r.round}">${r.round}. ${r.name}</option>`
    ).join('');
  } catch {
    sel.innerHTML = '<option>Error loading</option>';
  }
}

// ── Form submission ───────────────────────────────────────────────────────────
function setupForm() {
  document.getElementById('configForm').addEventListener('submit', async e => {
    e.preventDefault();
    console.log('Form submitted');   // ADD THIS
    const year  = parseInt(document.getElementById('yearSel').value);
    const round = parseInt(document.getElementById('raceSel').value);
    if (isNaN(year) || isNaN(round)) {
      showError(`Invalid selection — year: ${year}, round: ${round}. Wait for schedule to load.`);
      return;
    }
    const alpha = parseInt(document.getElementById('alphaSlider').value) / 100;

    setLoading(true, 'Loading qualifying data…');

    try {
      console.log('About to fetch...');
      const url = '/api/predict';
      console.log('URL:', url, 'Full:', window.location.origin + url);
      const res = await fetch(url, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ year, round, era_alpha: alpha }),
      });
      console.log('Fetch response status:', res.status); // ADD THIS
      const data = await res.json();
      setLoading(false);

      if (data.error) { showError(data.error); return; }
      lastResult = data;
      renderResults(data);
    } catch (err) {
      setLoading(false);
      console.error('FULL ERROR:', err);           // ADD
      console.error('ERROR NAME:', err.name);      // ADD
      console.error('ERROR MSG:', err.message);    // ADD
      showError('Request failed: ' + err.message);
    }
  });
}

// ── Tabs ──────────────────────────────────────────────────────────────────────
function setupTabs() {
  document.querySelectorAll('.tab').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.tab-content').forEach(c => c.classList.add('hidden'));
      btn.classList.add('active');
      document.getElementById('tab-' + btn.dataset.tab).classList.remove('hidden');
    });
  });
}

// ── Loading / error ───────────────────────────────────────────────────────────
function setLoading(on, msg = '') {
  document.getElementById('emptyState').style.display   = 'none';
  document.getElementById('loadingState').style.display = on ? 'flex' : 'none';
  document.getElementById('results').style.display = on ? 'none' : 'block';
  if (on) document.getElementById('loadingMsg').textContent = msg;
  document.getElementById('predictBtn').classList.toggle('loading', on);
}

function showError(msg) {
  document.getElementById('emptyState').style.display   = 'none';
  document.getElementById('loadingState').style.display = 'none';
  document.getElementById('results').style.display      = 'none';
  const main = document.querySelector('.main');
  let banner  = document.getElementById('errorBanner');
  if (!banner) {
    banner = document.createElement('div');
    banner.id = 'errorBanner';
    banner.className = 'error-banner';
    main.prepend(banner);
  }
  banner.textContent = '⚠ ' + msg;
  banner.style.display = 'block';
}

// ── Render ────────────────────────────────────────────────────────────────────
function renderResults(data) {
  const eb = document.getElementById('errorBanner');
  if (eb) eb.style.display = 'none';

  const eraTag = document.getElementById('eraTag');
  eraTag.textContent = data.era?.name || '';
  eraTag.classList.add('visible');

  document.getElementById('results').style.display = 'block';
  document.querySelectorAll('.tab').forEach(b => {
    b.classList.toggle('active', b.dataset.tab === 'predictions');
  });
  document.querySelectorAll('.tab-content').forEach(c => {
    c.classList.toggle('hidden', !c.id.endsWith('predictions'));
  });

  renderHeader(data);
  renderPredictions(data);
  renderModel(data);
  renderCompare(data);   // always called; handles auto or manual
}

function renderHeader(data) {
  document.getElementById('raceTitle').textContent =
    `${data.race_name} ${data.target_year}`;

  const hasActuals = data.actuals && Object.keys(data.actuals).length > 0;
  const autoTag = hasActuals
    ? `<span class="auto-compare-badge">✓ Auto-compared from DB</span>`
    : '';

  document.getElementById('resultsMeta').innerHTML = [
    `<span>Round ${data.target_round}</span>`,
    `<span>${ERA_LABELS[data.era?.id] || data.era?.name || ''}</span>`,
    `<span>${data.metrics.train_samples} training rows</span>`,
    `<span>Computed in ${data.elapsed_s}s</span>`,
    autoTag,
  ].join('');

  const accPct = (data.metrics.clf_acc * 100).toFixed(1);
  const accCls = data.metrics.clf_acc >= 0.75 ? 'accuracy-good'
               : data.metrics.clf_acc >= 0.60 ? 'accuracy-ok'
               : 'accuracy-poor';

  document.getElementById('metricsRow').innerHTML = [
    { label: 'Reg MAE',  val: data.metrics.reg_mae + ' pos' },
    { label: 'CV Acc',   val: `<span class="${accCls}">${accPct}%</span>` },
    { label: 'Training +', val: data.metrics.positives + ' / ' + data.metrics.train_samples },
  ].map(m => `
    <div class="metric">
      <div class="metric-label">${m.label}</div>
      <div class="metric-val">${m.val}</div>
    </div>
  `).join('');
}

function renderPredictions(data) {
  const tbody = document.getElementById('predBody');
  tbody.innerHTML = '';

  data.results.forEach((d, i) => {
    const rank    = i + 1;
    const col     = TEAM_COLORS[d.team] || '#888';
    const chg     = d.pos_change;
    const chgStr  = chg > 0 ? `+${chg.toFixed(1)}` : chg < 0 ? chg.toFixed(1) : '=';
    const chgCls  = chg > 0 ? 'pos-up' : chg < 0 ? 'pos-down' : 'pos-same';
    const rankCls = rank <= 3 ? `rank-${rank}` : '';
    const prob    = d.prob_improve;

    // If actual result is in DB, highlight accuracy per row
    let actualCell = '';
    if (data.actuals) {
      const actual = data.actuals[d.driver_name];
      if (actual !== undefined && actual !== null) {
        const err = Math.abs(d.pred_finish - actual);
        const col2 = err <= 2 ? 'var(--green)' : err <= 4 ? 'var(--gold)' : 'var(--red-soft)';
        actualCell = `<td class="col-num" style="font-family:var(--font-mono);color:${col2};">
          P${actual} <span style="font-size:10px;color:${col2};">(±${err.toFixed(1)})</span>
        </td>`;
      } else {
        actualCell = `<td class="col-num" style="color:var(--muted);">—</td>`;
      }
    }

    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><span class="rank-badge ${rankCls}">${rank}</span></td>
      <td>
        <div class="driver-cell">
          <div class="team-bar" style="background:${col}"></div>
          <span class="driver-abbr">${d.driver_name}</span>
        </div>
      </td>
      <td style="color:var(--muted);font-size:12px;">${d.team}</td>
      <td class="col-num" style="font-family:var(--font-mono);">P${d.grid_position}</td>
      <td class="col-num" style="font-family:var(--font-mono);">P${d.pred_finish.toFixed(1)}</td>
      ${actualCell}
      <td class="col-num"><span class="${chgCls}">${chgStr}</span></td>
      <td>
        <div class="prob-wrap">
          <div class="prob-bar-bg">
            <div class="prob-bar-fill" style="width:${Math.min(100,prob)}%"></div>
          </div>
          <span class="prob-pct">${prob.toFixed(1)}%</span>
        </div>
      </td>
      <td>
        <span class="tag ${d.improves ? 'tag-improve' : 'tag-hold'}">
          ${d.improves ? 'IMPROVE' : 'HOLD'}
        </span>
      </td>
    `;
    tbody.appendChild(tr);
  });

  // Add "Actual" column header if we have actuals
  const thead = document.querySelector('#predTable thead tr');
  if (data.actuals) {
    if (!document.getElementById('actualColHead')) {
      const th = document.createElement('th');
      th.id = 'actualColHead';
      th.className = 'col-num';
      th.textContent = 'Actual';
      // Insert after "Finish" (index 5)
      const ths = thead.querySelectorAll('th');
      thead.insertBefore(th, ths[5]);
    }
  } else {
    const existing = document.getElementById('actualColHead');
    if (existing) existing.remove();
  }
}

function renderModel(data) {
  // Era breakdown
  const eraDiv = document.getElementById('eraBreakdown');
  eraDiv.innerHTML = (data.era_breakdown || []).map(e => {
    const w      = Math.round(e.weight * 100);
    const cls    = e.same_era ? 'era-same' : 'era-diff';
    const fillCol = e.same_era ? 'var(--green)' : 'var(--muted)';
    return `
      <div class="era-row">
        <span class="era-year">${e.year}</span>
        <span class="era-name-tag ${cls}">${e.era_name}</span>
        <div class="era-weight-bar-bg">
          <div class="era-weight-bar-fill" style="width:${Math.min(100,w)}%;background:${fillCol};"></div>
        </div>
        <span style="font-family:var(--font-mono);font-size:11px;color:var(--muted);min-width:32px;text-align:right;">${w}%</span>
      </div>`;
  }).join('') || '<p style="color:var(--muted);font-size:12px;">No era data.</p>';

  // Feature importance
  const fiDiv  = document.getElementById('featureImportance');
  const maxImp = data.feature_importance?.[0]?.[1] || 1;
  fiDiv.innerHTML = (data.feature_importance || []).map(([feat, imp]) => {
    const pct   = Math.round(imp / maxImp * 100);
    const label = feat.replace(/_/g, ' ');
    return `
      <div class="feat-row">
        <span class="feat-name">${label}</span>
        <div class="feat-bar-bg">
          <div class="feat-bar-fill" style="width:${pct}%;"></div>
        </div>
        <span class="feat-pct">${(imp * 100).toFixed(1)}%</span>
      </div>`;
  }).join('') || '<p style="color:var(--muted);font-size:12px;">No data.</p>';

  // Adaptive thresholds
  const t = data.thresholds || {};
  document.getElementById('thresholdsDisplay').innerHTML = `
    <div class="threshold-grid">
      ${['TOP','MID','BOTTOM'].map(z => `
        <div class="threshold-card">
          <div class="threshold-zone">${z}</div>
          <div class="threshold-val">${t[z] !== undefined ? t[z].toFixed(3) : '—'}</div>
          <div style="font-size:11px;color:var(--muted);margin-top:4px;">min P to predict IMPROVE</div>
        </div>
      `).join('')}
    </div>`;
}

// ── Compare tab ───────────────────────────────────────────────────────────────
function renderCompare(data) {
  const tbody    = document.getElementById('compareBody');
  const scoreDiv = document.getElementById('scoreResult');
  const hintEl   = document.querySelector('.compare-hint');
  tbody.innerHTML = '';

  const sorted = [...data.results].sort((a,b) => a.pred_finish - b.pred_finish);

  // If we have actuals from DB — render auto-scored table and summary
  if (data.actuals && Object.keys(data.actuals).length > 0) {
    if (hintEl) hintEl.innerHTML =
      `<span class="auto-compare-badge">✓ Results loaded from DB automatically</span>`;

    // Render auto-compare
    renderAutoCompare(data, sorted);
    return;
  }

  // No actuals — render manual input table
  if (hintEl) hintEl.textContent = 'Enter actual finishing positions to score the prediction.';

  // Remove auto-compare section if present
  const autoEl = document.getElementById('autoCompareSection');
  if (autoEl) autoEl.remove();

  sorted.forEach(d => {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td style="font-weight:600;">${d.driver_name}
        <span style="color:var(--muted);font-size:11px;">${d.team}</span>
      </td>
      <td class="col-num" style="font-family:var(--font-mono);">P${d.grid_position}</td>
      <td class="col-num" style="font-family:var(--font-mono);">P${d.pred_finish.toFixed(1)}</td>
      <td class="col-num">
        <input type="number" min="1" max="20" class="actual-input"
               data-driver="${d.driver_name}" placeholder="—">
      </td>
      <td class="col-num error-cell" data-driver="${d.driver_name}"
          style="font-family:var(--font-mono);color:var(--muted);">—</td>
    `;
    tbody.appendChild(tr);
  });
}

function renderAutoCompare(data, sorted) {
  // Remove any existing auto section
  let autoEl = document.getElementById('autoCompareSection');
  if (!autoEl) {
    autoEl = document.createElement('div');
    autoEl.id = 'autoCompareSection';
    const tabContent = document.getElementById('tab-compare');
    tabContent.insertBefore(autoEl, tabContent.firstChild);
  }

  // Calculate score
  const actuals = data.actuals;
  let mae = 0, within2 = 0, podiumHits = 0, n = 0;
  data.results.forEach(d => {
    const actual = actuals[d.driver_name];
    if (actual === undefined || actual === null) return;
    const err = Math.abs(d.pred_finish - actual);
    mae += err;
    if (err <= 2) within2++;
    if (d.pred_finish <= 3 && actual <= 3) podiumHits++;
    n++;
  });
  if (n > 0) mae = mae / n;
  const within2Pct = n > 0 ? Math.round(within2 / n * 100) : 0;
  const maeCol     = mae <= 2  ? 'var(--green)' : mae <= 4  ? 'var(--gold)' : 'var(--red-soft)';
  const w2Col      = within2Pct >= 60 ? 'var(--green)' : within2Pct >= 40 ? 'var(--gold)' : 'var(--red-soft)';

  autoEl.innerHTML = `
    <div class="compare-score-auto">
      <div>
        <div class="score-lbl">Avg error</div>
        <div class="score-num" style="color:${maeCol};">${mae.toFixed(2)} pos</div>
      </div>
      <div>
        <div class="score-lbl">Within ±2</div>
        <div class="score-num" style="color:${w2Col};">${within2Pct}%</div>
      </div>
      <div>
        <div class="score-lbl">Podium hits</div>
        <div class="score-num" style="color:var(--gold);">${podiumHits}/3</div>
      </div>
      <div>
        <div class="score-lbl">Drivers compared</div>
        <div class="score-num">${n}</div>
      </div>
    </div>
  `;

  // Render table
  const tbody = document.getElementById('compareBody');
  tbody.innerHTML = '';

  sorted.forEach(d => {
    const actual = actuals[d.driver_name];
    let actualCell = '<td class="col-num" style="color:var(--muted);">—</td>';
    let errorCell  = '<td class="col-num" style="color:var(--muted);">—</td>';
    if (actual !== undefined && actual !== null) {
      const err     = Math.abs(d.pred_finish - actual);
      const errCol  = err <= 2 ? 'var(--green)' : err <= 4 ? 'var(--gold)' : 'var(--red-soft)';
      const errTxt  = err <= 0.5 ? '✓' : `±${err.toFixed(1)}`;
      actualCell = `<td class="col-num" style="font-family:var(--font-mono);">P${actual}</td>`;
      errorCell  = `<td class="col-num" style="font-family:var(--font-mono);color:${errCol};">${errTxt}</td>`;
    }
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td style="font-weight:600;">${d.driver_name}
        <span style="color:var(--muted);font-size:11px;">${d.team}</span>
      </td>
      <td class="col-num" style="font-family:var(--font-mono);">P${d.grid_position}</td>
      <td class="col-num" style="font-family:var(--font-mono);">P${d.pred_finish.toFixed(1)}</td>
      ${actualCell}
      ${errorCell}
    `;
    tbody.appendChild(tr);
  });
}

// ── Manual score (for future races without DB actuals) ────────────────────────
function scoreComparison() {
  if (!lastResult) return;
  if (lastResult.actuals) return; // auto mode, no manual needed

  const inputs  = document.querySelectorAll('.actual-input');
  const actuals = {};
  inputs.forEach(inp => {
    const v = parseInt(inp.value);
    if (!isNaN(v) && v >= 1 && v <= 20) actuals[inp.dataset.driver] = v;
  });

  const n = Object.keys(actuals).length;
  if (n < 5) {
    document.getElementById('scoreResult').textContent = 'Enter at least 5 actual positions.';
    return;
  }

  let mae = 0, within2 = 0, podiumHits = 0;
  const predByDriver = {};
  lastResult.results.forEach(d => predByDriver[d.driver_name] = d);

  Object.entries(actuals).forEach(([name, actual]) => {
    const d = predByDriver[name];
    if (!d) return;
    const err = Math.abs(d.pred_finish - actual);
    mae += err;
    if (err <= 2) within2++;
    const cell = document.querySelector(`.error-cell[data-driver="${name}"]`);
    if (cell) {
      cell.textContent = err <= 0.5 ? '✓' : `±${err.toFixed(1)}`;
      cell.style.color = err <= 2 ? 'var(--green)' : err <= 4 ? 'var(--gold)' : 'var(--red-soft)';
    }
    if (d.pred_finish <= 3 && actual <= 3) podiumHits++;
  });

  mae = mae / n;
  document.getElementById('scoreResult').innerHTML =
    `MAE <span class="score-highlight">${mae.toFixed(2)}</span> pos &nbsp;·&nbsp; ` +
    `Within ±2: <span class="score-highlight">${Math.round(within2/n*100)}%</span> &nbsp;·&nbsp; ` +
    `Podium hits: <span class="score-highlight">${podiumHits}/3</span>`;
}

window.scoreComparison = scoreComparison;

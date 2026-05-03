/* =====================================================================
   BINANCE BOT DASHBOARD — app.js
   Handles: SSE, polling, data render, chart, controls
   ===================================================================== */

'use strict';

const API = '';
const POLL_INTERVAL = 20_000;   // 20s full refresh
let botRunning = false;
let scanRunning = false;
let pnlHistory = [];            // [{ts, cumulative_pnl}]
let chartCtx = null;

// ── Init ──────────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('init-time').textContent = now();
  startClock();
  connectSSE();
  initChart();
  fullRefresh();
  setInterval(fullRefresh, POLL_INTERVAL);
});

// ── Clock ─────────────────────────────────────────────────────────────────────
function startClock() {
  const el = document.getElementById('utc-clock');
  setInterval(() => {
    const d = new Date();
    el.textContent = d.toUTCString().slice(17, 25) + ' UTC';
  }, 1000);
}

function now() {
  return new Date().toUTCString().slice(17, 22);
}

// ── Toast Notifications ───────────────────────────────────────────────────────
function toast(title, sub = '', type = 'info', duration = 4000) {
  const icons = { buy: '▲', sell: '▼', warn: '⚠', error: '✕', info: '◈', scan: '⬡' };
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `
    <span class="toast-icon">${icons[type] || '◈'}</span>
    <div class="toast-body">
      <div class="toast-title">${title}</div>
      ${sub ? `<div class="toast-sub">${sub}</div>` : ''}
    </div>`;
  const area = document.getElementById('toast-area');
  area.appendChild(el);
  setTimeout(() => el.remove(), duration);
}

// ── Signal Feed ───────────────────────────────────────────────────────────────
function feed(msg, type = 'system') {
  const el = document.getElementById('signal-feed');
  const item = document.createElement('div');
  item.className = `feed-item feed-${type}`;
  item.innerHTML = `<span class="feed-time">${now()}</span><span class="feed-msg">${msg}</span>`;
  el.insertBefore(item, el.firstChild);
  // Keep max 80 items
  while (el.children.length > 80) el.lastChild.remove();
}

function clearFeed() {
  const el = document.getElementById('signal-feed');
  el.innerHTML = '';
  feed('Feed cleared', 'system');
}

// ── SSE ───────────────────────────────────────────────────────────────────────
function connectSSE() {
  const sse = new EventSource(`${API}/api/stream`);

  sse.onopen = () => {
    setLed('led-sse', 'ok');
    feed('SSE stream connected', 'system');
  };

  sse.onmessage = (e) => {
    try { handleEvent(JSON.parse(e.data)); }
    catch (_) {}
  };

  sse.onerror = () => {
    setLed('led-sse', 'error');
    feed('SSE disconnected — reconnecting...', 'warn');
    sse.close();
    setTimeout(connectSSE, 5000);
  };
}

function handleEvent(data) {
  switch (data.type) {
    case 'heartbeat': break;
    case 'connected': feed('Bot connected', 'system'); break;
    case 'price':     handlePrice(data); break;
    case 'trade':     handleTrade(data); break;
    case 'scanner':   handleScannerUpdate(data); break;
    case 'portfolio': handlePortfolioSSE(data); break;
    case 'alert':     toast(data.message, '', data.level || 'info'); break;
  }
}

function handlePrice(data) {
  // Flash price cells in positions table
  const rows = document.querySelectorAll(`[data-symbol="${data.symbol}"]`);
  rows.forEach(r => {
    r.classList.remove('flash-green', 'flash-red');
    const cls = data.change_pct >= 0 ? 'flash-green' : 'flash-red';
    requestAnimationFrame(() => r.classList.add(cls));
  });
}

function handleTrade(data) {
  const type = data.action === 'buy' ? 'buy' : 'sell';
  const priceStr = data.price ? `$${fmtPrice(data.price)}` : '';
  feed(`${data.action.toUpperCase()} ${data.symbol} ${priceStr}`, type);
  toast(
    `${data.action === 'buy' ? '▲ BUY' : '▼ SELL'} ${data.symbol}`,
    data.reason || priceStr,
    type
  );
  fetchPortfolio();
  fetchHistory();
}

function handleScannerUpdate(data) {
  feed(`Scanner: ${data.coins_count} coins | BTC.D ${(data.btc_dominance||0).toFixed(1)}% | ${data.regime?.toUpperCase()}`, 'scan');
  toast('Scanner updated', `${data.coins_count} coins selected`, 'scan');
  fetchWatchlist();
  fetchScannerStatus();
}

function handlePortfolioSSE(data) {
  renderPortfolioCards(data);
}

// ── Full Refresh ──────────────────────────────────────────────────────────────
async function fullRefresh() {
  await Promise.allSettled([
    fetchStatus(),
    fetchPortfolio(),
    fetchWatchlist(),
    fetchScannerStatus(),
    fetchHistory(),
    fetchConfig(),
  ]);
}

// ── Fetch helpers ─────────────────────────────────────────────────────────────
async function get(url) {
  const r = await fetch(API + url);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

// ── Status ────────────────────────────────────────────────────────────────────
async function fetchStatus() {
  try {
    const d = await get('/api/status');

    // Mode
    const pill = document.getElementById('mode-pill');
    const label = document.getElementById('mode-label');
    label.textContent = (d.mode || 'paper').toUpperCase();
    pill.classList.toggle('live', d.mode === 'live');

    // Connection dots
    const flags = d.feature_flags || {};
    setLed('led-api', flags.exchange_connected ? 'ok' : 'error');
    setLed('led-db', 'ok');

    // Feature flags
    setFlag('flag-exchange', flags.exchange_connected);
    setFlag('flag-telegram', flags.telegram_alerts);
    setFlag('flag-lunar', flags.lunarcrush);
    setFlag('flag-cg', flags.premium_coingecko);

    // Health
    if (d.health) renderHealth(d.health);
  } catch (e) {
    setLed('led-api', 'error');
  }
}

// ── Portfolio ─────────────────────────────────────────────────────────────────
async function fetchPortfolio() {
  try {
    const d = await get('/api/portfolio');
    renderPortfolioCards(d);
    renderPositions(d.open_trades || []);
    document.getElementById('pos-update').textContent = 'Updated ' + now();
  } catch (_) {}
}

function renderPortfolioCards(d) {
  const pnl = d.daily_pnl_usdt || 0;
  const openCount = d.open_count || d.open_trades?.length || 0;

  setEl('stat-pnl', fmtMoney(pnl, true));
  setClass('stat-pnl', pnl >= 0 ? 'stat-value pos' : 'stat-value neg');

  setEl('pos-count', openCount);
  setEl('tick-positions', `POSITIONS ── ${openCount}/8`);

  if (d.open_trades) {
    const deployed = d.open_trades.reduce((s, t) => s + (t.entry_value_usdt || 0), 0);
    const total = 10000;  // From paper balance config
    const cash = total - deployed;
    const deployedPct = (deployed / total * 100).toFixed(1);

    setEl('stat-balance', `$${fmtNum(total, 2)}`);
    setEl('stat-deployed', `$${fmtNum(deployed, 2)}`);
    setEl('stat-deployed-pct', `${deployedPct}% of portfolio`);
    setEl('stat-cash', `$${fmtNum(cash, 2)}`);
    setEl('deploy-pct-label', `${deployedPct}%`);
    setEl('pf-mode-badge', `PAPER $${(total/1000).toFixed(0)}k`);

    const fill = document.getElementById('deploy-fill');
    if (fill) {
      const w = Math.min(parseFloat(deployedPct), 100);
      fill.style.width = w + '%';
      fill.style.background = w > 70 ? 'var(--yellow)' : 'var(--green)';
    }
  }
}

function renderPositions(trades) {
  const tbody = document.getElementById('positions-body');
  if (!trades.length) {
    tbody.innerHTML = `<tr class="empty-row"><td colspan="9"><div class="empty-state"><span class="empty-icon">◈</span><span>No open positions</span></div></td></tr>`;
    return;
  }

  tbody.innerHTML = trades.map(t => {
    const pnl = t.pnl_usdt || 0;
    const pnlPct = ((t.pnl_pct || 0) * 100);
    const pnlCls = pnl >= 0 ? 'pos' : 'neg';
    const strat = t.strategy || 'breakout';
    const entryTime = t.entry_time ? new Date(t.entry_time) : null;
    const ageDays = entryTime ? ((Date.now() - entryTime) / 86400000).toFixed(1) : '─';
    const ageClass = parseFloat(ageDays) > 5 ? 'age-pill old' : 'age-pill';

    return `<tr data-symbol="${t.symbol}">
      <td><strong>${t.symbol.replace('/USDT','')}</strong><span style="color:var(--text-2)">/USDT</span></td>
      <td><span class="strat-pill st-${strat}">${strat}</span></td>
      <td>$${fmtPrice(t.entry_price)}</td>
      <td>$${fmtPrice(t.entry_price)}</td>
      <td>$${fmtNum(t.entry_value_usdt || 0, 2)}</td>
      <td class="${pnlCls}">${pnl >= 0 ? '+' : ''}$${fmtNum(pnl, 2)}<br><span style="font-size:9px">${pnl >= 0 ? '+' : ''}${pnlPct.toFixed(2)}%</span></td>
      <td style="color:var(--red)">$${fmtPrice(t.trailing_sl_price || 0)}</td>
      <td style="color:var(--green)">$${fmtPrice(t.partial_tp_price || 0)}</td>
      <td><span class="${ageClass}">${ageDays}d</span></td>
    </tr>`;
  }).join('');
}

// ── Watchlist ─────────────────────────────────────────────────────────────────
async function fetchWatchlist() {
  try {
    const d = await get('/api/watchlist');
    const coins = d.coins || [];
    setEl('wl-count', coins.length);
    setEl('wl-update', 'Updated ' + now());
    renderWatchlist(coins);
  } catch (_) {}
}

function renderWatchlist(coins) {
  const tbody = document.getElementById('watchlist-body');

  if (!coins.length) {
    tbody.innerHTML = `<tr class="empty-row"><td colspan="10"><div class="empty-state">
      <span class="empty-icon">⬡</span><span>Waiting for first scan...</span>
      <span class="empty-sub">Click "RUN SCAN NOW" to populate watchlist</span>
    </div></td></tr>`;
    return;
  }

  tbody.innerHTML = coins.map(c => {
    const score = c.momentum_score || 0;
    const scoreCls = score > 60 ? 'hi' : score > 35 ? 'md' : 'lo';
    const ch24 = c.price_change_24h || 0;
    const ch7d = c.price_change_7d || 0;
    const surge = c.volume_surge_pct || 0;
    const rs = c.rs_vs_btc || 0;
    const sector = c.sector || 'Other';

    return `<tr>
      <td class="td-rank">${c.rank}</td>
      <td><strong>${c.symbol?.replace('/USDT','')}</strong><span style="color:var(--text-2)">/USDT</span></td>
      <td><span class="sector-pill sp-${sector}">${sector}</span></td>
      <td>
        <div class="score-wrap">
          <span class="score-num">${score.toFixed(0)}</span>
          <div class="score-track"><div class="score-bar ${scoreCls}" style="width:${score}%"></div></div>
        </div>
      </td>
      <td>$${fmtPrice(c.price || 0)}</td>
      <td class="${ch24 >= 0 ? 'pos' : 'neg'}">${fmtPct(ch24)}</td>
      <td class="${ch7d >= 0 ? 'pos' : 'neg'}">${fmtPct(ch7d)}</td>
      <td class="${surge > 50 ? 'pos' : 'neu'}">${surge >= 0 ? '+' : ''}${surge.toFixed(0)}%</td>
      <td class="${rs >= 0 ? 'pos' : 'neg'}">${fmtPct(rs)}</td>
      <td><span class="sig-badge sig-${score > 55 ? 'buy' : score > 35 ? 'wait' : 'sell'}">${score > 55 ? 'BUY' : score > 35 ? 'WATCH' : 'SKIP'}</span></td>
    </tr>`;
  }).join('');
}

// ── Scanner Status ────────────────────────────────────────────────────────────
async function fetchScannerStatus() {
  try {
    const [latest, regime] = await Promise.all([
      get('/api/scanner/latest').catch(() => null),
      get('/api/scanner/regime').catch(() => null),
    ]);

    if (latest && !latest.message) {
      const scanTime = latest.scan_time ? new Date(latest.scan_time) : null;
      setEl('sc-last', scanTime ? scanTime.toUTCString().slice(5, 22) : '──');
      setEl('sc-count', `${latest.coins_scanned || 0} coins`);
      setEl('sc-selected', `${latest.coins_selected || 0} top coins`);
    }

    if (regime && !regime.error) {
      const r = regime.regime || 'unknown';
      const bigEl = document.getElementById('regime-big');
      bigEl.textContent = r.toUpperCase().replace('_', ' ');
      bigEl.className = `regime-badge-big ${r}`;

      setEl('reg-btcd', `${(regime.btc_dominance || 0).toFixed(1)}%`);
      setEl('reg-btc7d', fmtPct(regime.btc_change_7d || 0));
      setEl('reg-mult', `×${regime.position_multiplier || 1}`);
      setEl('reg-allowed', regime.allow_new_positions ? '✓ YES' : '✕ NO');
      setClass('reg-allowed', regime.allow_new_positions ? 'regime-val pos' : 'regime-val neg');
      setEl('regime-note', regime.notes || '');

      setEl('tick-regime', `REGIME ── ${r.toUpperCase()}`);
      setEl('tick-btcd', `BTC.D ── ${(regime.btc_dominance || 0).toFixed(1)}%`);
    }
  } catch (_) {}
}

async function refreshRegime() {
  feed('Refreshing market regime...', 'scan');
  await fetchScannerStatus();
}

// ── Trade History ─────────────────────────────────────────────────────────────
async function fetchHistory() {
  try {
    const d = await get('/api/trades?limit=30');
    const trades = d.trades || [];
    setEl('hist-count', `${trades.length} trades`);
    renderHistory(trades);
    buildPnlChart(trades);
  } catch (_) {}
}

function renderHistory(trades) {
  const tbody = document.getElementById('history-body');
  if (!trades.length) {
    tbody.innerHTML = `<tr class="empty-row"><td colspan="7"><div class="empty-state"><span>No closed trades yet</span></div></td></tr>`;
    return;
  }

  tbody.innerHTML = trades.map(t => {
    const pnl = t.pnl_usdt || 0;
    const pnlPct = ((t.pnl_pct || 0) * 100);
    const reason = t.exit_reason || 'manual';
    const exitDate = t.exit_time ? new Date(t.exit_time).toUTCString().slice(5, 17) : '──';

    return `<tr>
      <td><strong>${t.symbol?.replace('/USDT','') || t.symbol}</strong></td>
      <td>${t.side}</td>
      <td>$${fmtPrice(t.entry_price)}</td>
      <td>$${fmtPrice(t.exit_price || 0)}</td>
      <td class="${pnl >= 0 ? 'pos' : 'neg'}">
        ${pnl >= 0 ? '+' : ''}$${fmtNum(Math.abs(pnl), 2)}<br>
        <span style="font-size:9px">${pnl >= 0 ? '+' : ''}${pnlPct.toFixed(2)}%</span>
      </td>
      <td><span class="exit-badge ex-${reason}">${reason.replace('_',' ')}</span></td>
      <td style="color:var(--text-2);font-size:10px">${exitDate}</td>
    </tr>`;
  }).join('');
}

// ── Health ────────────────────────────────────────────────────────────────────
async function refreshHealth() {
  try {
    feed('Health check running...', 'system');
    const d = await get('/api/health');
    renderHealth(d);
    feed(`Health: ${d.overall?.toUpperCase()}`, d.overall === 'healthy' ? 'system' : 'warn');
    toast('Health check', d.overall?.toUpperCase(), d.overall === 'healthy' ? 'info' : 'warn', 3000);
  } catch (e) {
    feed(`Health check error: ${e.message}`, 'error');
  }
}

function renderHealth(data) {
  const comp = data.components || {};
  const map = { exchange_api: 'hp-api', websocket: 'hp-ws', database: 'hp-db', disk_space: 'hp-disk' };

  for (const [key, elId] of Object.entries(map)) {
    const el = document.getElementById(elId);
    if (!el) continue;
    const info = comp[key] || {};
    const s = info.status || 'unknown';
    el.textContent = s.toUpperCase();
    el.className = `health-pill ${s === 'healthy' ? 'ok' : s === 'degraded' ? 'degraded' : s === 'failed' ? 'failed' : ''}`;
    if (info.message) el.title = info.message;
  }

  const overall = document.getElementById('hp-overall');
  if (overall) {
    const s = data.overall || 'unknown';
    overall.textContent = s.toUpperCase();
    overall.className = `health-pill ${s === 'healthy' ? 'ok' : s === 'degraded' ? 'degraded' : 'failed'}`;
  }

  // LEDs
  const compStatus = comp['exchange_api']?.status;
  const wsStatus   = comp['websocket']?.status;
  const dbStatus   = comp['database']?.status;
  if (compStatus) setLed('led-api', compStatus === 'healthy' ? 'ok' : compStatus === 'degraded' ? 'warn' : 'error');
  if (wsStatus)   setLed('led-ws',  wsStatus   === 'healthy' ? 'ok' : wsStatus   === 'degraded' ? 'warn' : 'error');
  if (dbStatus)   setLed('led-db',  dbStatus   === 'healthy' ? 'ok' : 'error');
}

// ── Config ────────────────────────────────────────────────────────────────────
async function fetchConfig() {
  try {
    const d = await get('/api/config');
    setEl('cfg-strategy', d.default_strategy || '──');
    setEl('cfg-maxpos', `${((d.max_position_pct || 0) * 100).toFixed(0)}%`);
    setEl('cfg-tsl', `-${((d.trailing_sl_pct || 0) * 100).toFixed(0)}% from high`);
    setEl('cfg-ptp', `+${((d.partial_tp_trigger_pct || 0) * 100).toFixed(0)}% → sell 40%`);
    setEl('cfg-hs', `-${((d.hard_stop_pct || 0) * 100).toFixed(0)}% from entry`);
    setEl('cfg-time', `${d.time_exit_days || 7} days`);
    setEl('cfg-wl', `top ${d.watchlist_size || 25}`);
    setEl('cfg-btcd', `${d.btc_dominance_risk_off || 55}%`);

    setEl('tick-btc', `BTC ── $${fmtNum(d.btc_price || 0, 0)}`);
  } catch (_) {}
}

// ── Bot Controls ──────────────────────────────────────────────────────────────
async function botAction(action) {
  try {
    const d = await (await fetch(`${API}/api/bot/${action}`, { method: 'POST' })).json();
    botRunning = action === 'start';
    document.getElementById('btn-start').classList.toggle('hidden', botRunning);
    document.getElementById('btn-stop').classList.toggle('hidden', !botRunning);
    feed(`Bot ${action}ed: ${d.message}`, botRunning ? 'buy' : 'warn');
    toast(`Bot ${action}ed`, d.message, botRunning ? 'buy' : 'warn');
  } catch (e) {
    toast('Bot control error', e.message, 'error');
  }
}

// ── Scanner Trigger ───────────────────────────────────────────────────────────
async function triggerScan() {
  if (scanRunning) return;
  scanRunning = true;
  const btn = document.getElementById('btn-scan');
  const label = document.getElementById('scan-btn-label');
  btn.classList.add('running');
  label.textContent = '⟳ SCANNING...';
  feed('Manual scan triggered', 'scan');

  try {
    const d = await (await fetch(`${API}/api/scanner/run`, { method: 'POST' })).json();
    feed(`Scan complete: ${d.message}`, 'scan');
    toast('Scan complete', d.message, 'scan');
    await Promise.all([fetchWatchlist(), fetchScannerStatus()]);
  } catch (e) {
    feed(`Scan error: ${e.message}`, 'error');
    toast('Scan error', e.message, 'error');
  } finally {
    scanRunning = false;
    btn.classList.remove('running');
    label.textContent = '⬡ RUN SCAN NOW';
  }
}

// ── PnL Chart (Canvas) ────────────────────────────────────────────────────────
function initChart() {
  const canvas = document.getElementById('pnl-chart');
  if (!canvas) return;
  chartCtx = canvas.getContext('2d');
  canvas.width = canvas.parentElement.clientWidth - 24;
  canvas.height = 150;
}

function buildPnlChart(trades) {
  if (!chartCtx || !trades.length) {
    document.getElementById('chart-empty').style.display = 'flex';
    return;
  }
  document.getElementById('chart-empty').style.display = 'none';

  // Build cumulative PnL series (oldest first)
  const sorted = [...trades].reverse();
  let cumulative = 0;
  const points = [{ ts: 0, val: 0 }];
  sorted.forEach(t => {
    cumulative += (t.pnl_usdt || 0);
    points.push({ ts: t.exit_time ? new Date(t.exit_time).getTime() : Date.now(), val: cumulative });
  });

  const canvas = chartCtx.canvas;
  const W = canvas.width, H = canvas.height;
  const PAD = { t: 10, r: 10, b: 20, l: 50 };
  const w = W - PAD.l - PAD.r;
  const h = H - PAD.t - PAD.b;

  chartCtx.clearRect(0, 0, W, H);

  const vals = points.map(p => p.val);
  const minV = Math.min(0, ...vals);
  const maxV = Math.max(0, ...vals);
  const range = maxV - minV || 1;

  const toX = i => PAD.l + (i / (points.length - 1)) * w;
  const toY = v => PAD.t + h - ((v - minV) / range) * h;
  const zeroY = toY(0);

  // Grid lines
  chartCtx.strokeStyle = '#1a2438';
  chartCtx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = PAD.t + (i / 4) * h;
    chartCtx.beginPath();
    chartCtx.moveTo(PAD.l, y);
    chartCtx.lineTo(W - PAD.r, y);
    chartCtx.stroke();
    const v = maxV - (i / 4) * range;
    chartCtx.fillStyle = '#4a5a7a';
    chartCtx.font = '9px JetBrains Mono';
    chartCtx.textAlign = 'right';
    chartCtx.fillText((v >= 0 ? '+' : '') + v.toFixed(0), PAD.l - 4, y + 3);
  }

  // Zero line
  chartCtx.strokeStyle = '#243350';
  chartCtx.lineWidth = 1;
  chartCtx.setLineDash([4, 4]);
  chartCtx.beginPath();
  chartCtx.moveTo(PAD.l, zeroY);
  chartCtx.lineTo(W - PAD.r, zeroY);
  chartCtx.stroke();
  chartCtx.setLineDash([]);

  // Fill areas
  if (points.length >= 2) {
    // Positive fill
    chartCtx.beginPath();
    chartCtx.moveTo(toX(0), zeroY);
    points.forEach((p, i) => chartCtx.lineTo(toX(i), toY(p.val)));
    chartCtx.lineTo(toX(points.length - 1), zeroY);
    chartCtx.closePath();
    const gradPos = chartCtx.createLinearGradient(0, PAD.t, 0, zeroY);
    gradPos.addColorStop(0, '#00ff8844');
    gradPos.addColorStop(1, '#00ff8811');
    chartCtx.fillStyle = gradPos;
    chartCtx.fill();

    // Line
    chartCtx.beginPath();
    points.forEach((p, i) => i === 0 ? chartCtx.moveTo(toX(i), toY(p.val)) : chartCtx.lineTo(toX(i), toY(p.val)));
    const lineColor = cumulative >= 0 ? '#00ff88' : '#ff3d5a';
    chartCtx.strokeStyle = lineColor;
    chartCtx.lineWidth = 2;
    chartCtx.lineJoin = 'round';
    chartCtx.stroke();

    // Last dot
    const lastX = toX(points.length - 1);
    const lastY = toY(points[points.length - 1].val);
    chartCtx.beginPath();
    chartCtx.arc(lastX, lastY, 3, 0, Math.PI * 2);
    chartCtx.fillStyle = lineColor;
    chartCtx.fill();

    // Total label
    chartCtx.fillStyle = cumulative >= 0 ? '#00ff88' : '#ff3d5a';
    chartCtx.font = '10px JetBrains Mono';
    chartCtx.textAlign = 'right';
    chartCtx.fillText(`${cumulative >= 0 ? '+' : ''}$${cumulative.toFixed(2)}`, W - PAD.r, PAD.t + 12);
  }
}

// ── Utility ───────────────────────────────────────────────────────────────────
function setEl(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val;
}
function setClass(id, cls) {
  const el = document.getElementById(id);
  if (el) el.className = cls;
}
function setLed(id, status) {
  const el = document.getElementById(id);
  if (el) el.className = `conn-led ${status}`;
}
function setFlag(id, on) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = on ? 'ON' : 'OFF';
  el.className = on ? 'flag-on' : 'flag-off';
}

function fmtPrice(n) {
  n = parseFloat(n) || 0;
  if (n >= 1000) return n.toLocaleString('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (n >= 1)    return n.toFixed(4);
  if (n >= 0.01) return n.toFixed(6);
  return n.toFixed(8);
}
function fmtNum(n, dec = 2) {
  return (parseFloat(n) || 0).toLocaleString('en', { minimumFractionDigits: dec, maximumFractionDigits: dec });
}
function fmtMoney(n, signed = false) {
  const s = signed && n > 0 ? '+' : '';
  return `${s}$${fmtNum(Math.abs(n), 2)}`;
}
function fmtPct(n) {
  const v = parseFloat(n) || 0;
  return `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`;
}

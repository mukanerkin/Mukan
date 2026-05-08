'use strict';

import { setText, fmtNum, fmtDt } from './main.js';
import {
  initChart, loadCandles, loadTicker, stopAllWS,
  startKlineWS, startTickerWS, startAggWS, updatePositionLines,
} from './chart.js';

// ── State ─────────────────────────────────────────────────────────────────────

let currentSymbol    = 'BTC/USDT';
let currentTimeframe = '1h';
let tradesCache      = [];
let tradesPage       = 0;
const TRADES_PER_PAGE = 30;

// ── Log terminal ──────────────────────────────────────────────────────────────

function appendLog(level, msg) {
  const terminal = document.getElementById('log-terminal');
  if (!terminal) return;
  const now = new Date().toLocaleTimeString('tr-TR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  const div = document.createElement('div');
  div.className = 'log-line';
  div.innerHTML = `<span class="log-time">${now}</span>`
    + `<span class="log-level ${level}">${level.toUpperCase()}</span>`
    + `<span class="log-msg">${msg}</span>`;
  terminal.appendChild(div);
  terminal.scrollTop = terminal.scrollHeight;
}

document.getElementById('btn-clear-log')?.addEventListener('click', () => {
  const el = document.getElementById('log-terminal');
  if (el) el.innerHTML = '';
});

// Sunucu log mesajları
window.addEventListener('mukan-ws', e => {
  const msg = e.detail;
  if (msg.type === 'log') appendLog(msg.level || 'info', msg.message);
});

// ── Coin bar ──────────────────────────────────────────────────────────────────

async function switchChart(symbol, timeframe) {
  stopAllWS();
  initChart();                                // chart komple yeniden oluşur
  await loadCandles(symbol, timeframe);       // yeni coin+TF mumları
  await loadTicker(symbol);                   // ilk fiyat/hacim REST'ten
  startKlineWS(symbol, timeframe);            // mum güncellemeleri
  startTickerWS(symbol);                      // 24h ticker push
  startAggWS(symbol);                         // balina overlay
}

async function switchSymbol(symbol) {
  currentSymbol = symbol;
  await switchChart(symbol, currentTimeframe);
  loadPositions();
}

async function switchTimeframe(timeframe) {
  currentTimeframe = timeframe;
  await switchChart(currentSymbol, timeframe);  // tüm coinler için TF geçerli
}

document.getElementById('cb-symbol')?.addEventListener('change', e => switchSymbol(e.target.value));
document.getElementById('cb-tf')?.addEventListener('change', e => switchTimeframe(e.target.value));

// ── Coin listesini Binance'tan doldur ─────────────────────────────────────────

async function loadSymbolList() {
  const select = document.getElementById('cb-symbol');
  if (!select) return;
  try {
    const d = await fetch('https://api.binance.com/api/v3/exchangeInfo').then(r => r.json());
    const symbols = d.symbols
      .filter(s => s.quoteAsset === 'USDT' && s.status === 'TRADING' && s.isSpotTradingAllowed)
      .map(s => s.baseAsset + '/USDT')
      .sort();

    const prev = select.value;
    select.innerHTML = symbols
      .map(s => `<option value="${s}"${s === prev ? ' selected' : ''}>${s}</option>`)
      .join('');

    // Seçili değer listede yoksa BTC/USDT'ye dön
    if (!symbols.includes(select.value)) {
      select.value = 'BTC/USDT';
    }
  } catch (e) {
    console.warn('Sembol listesi yüklenemedi:', e);
  }
}

// ── Açık pozisyonlar ──────────────────────────────────────────────────────────

async function loadPositions() {
  try {
    const d = await fetch('/api/positions/open').then(r => r.json());
    setText('open-count', d.positions.length);
    renderOpenTable(d.positions);
    updatePositionLines(d.positions);
  } catch (e) {
    console.warn('loadPositions:', e);
  }
}

function renderOpenTable(positions) {
  const tbody = document.getElementById('open-body');
  if (!tbody) return;
  if (!positions.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-row">Açık pozisyon yok</td></tr>';
    return;
  }
  tbody.innerHTML = positions.map(p => {
    const pnl      = p.unrealized_pnl;
    const pnlClass = pnl == null ? '' : pnl >= 0 ? 'c-green' : 'c-red';
    const pnlStr   = pnl == null ? '—' : (pnl >= 0 ? '+' : '') + fmtNum(pnl);
    const conf     = p.confidence != null ? (p.confidence * 100).toFixed(0) + '%' : '—';
    return `<tr>
      <td>${p.symbol}</td>
      <td>${fmtNum(p.entry_price, 4)}</td>
      <td class="${pnlClass}">${pnlStr}</td>
      <td>${conf}</td>
      <td class="c-muted">${fmtDt(p.entry_time)}</td>
    </tr>`;
  }).join('');
}

// ── İşlem geçmişi ─────────────────────────────────────────────────────────────

async function loadTrades() {
  try {
    const mode = document.getElementById('trade-filter-mode')?.value || '';
    const side = document.getElementById('trade-filter-side')?.value || '';
    let url = '/api/trades?limit=500';
    if (mode) url += `&mode=${mode}`;
    if (side) url += `&side=${side}`;
    const d = await fetch(url).then(r => r.json());
    tradesCache = d.trades;
    tradesPage  = 0;
    renderTradesTable();
  } catch (e) {
    console.warn('loadTrades:', e);
  }
}

function renderTradesTable() {
  const tbody = document.getElementById('trades-body');
  if (!tbody) return;
  const total      = tradesCache.length;
  const totalPages = Math.ceil(total / TRADES_PER_PAGE);
  const start      = tradesPage * TRADES_PER_PAGE;
  const page       = tradesCache.slice(start, start + TRADES_PER_PAGE);

  if (!total) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty-row">Henüz işlem yok</td></tr>';
    renderPagination('trades-pagination', 0, 0, 0);
    return;
  }

  tbody.innerHTML = page.map(t => {
    const pnl      = t.pnl_usdt;
    const pnlClass = pnl == null ? '' : pnl >= 0 ? 'c-green' : 'c-red';
    const pnlStr   = pnl == null ? '—' : (pnl >= 0 ? '+' : '') + fmtNum(pnl);
    return `<tr>
      <td>${t.symbol}</td>
      <td class="${t.side === 'buy' ? 'c-green' : 'c-red'}">${t.side === 'buy' ? 'AL' : 'SAT'}</td>
      <td>${fmtNum(t.entry_price, 4)}</td>
      <td>${t.exit_price ? fmtNum(t.exit_price, 4) : '—'}</td>
      <td class="${pnlClass}">${pnlStr}</td>
      <td class="c-muted">${t.exit_reason || '—'}</td>
      <td class="c-muted">${fmtDt(t.exit_time)}</td>
    </tr>`;
  }).join('');

  renderPagination('trades-pagination', tradesPage, totalPages, total);
}

function renderPagination(containerId, page, totalPages, total) {
  const el = document.getElementById(containerId);
  if (!el) return;
  if (totalPages <= 1) { el.innerHTML = ''; return; }

  const lo = Math.max(0, page - 2);
  const hi = Math.min(totalPages - 1, page + 2);
  let html = '';
  if (page > 0)
    html += `<button class="pg-btn" data-p="${page - 1}">‹</button>`;
  for (let i = lo; i <= hi; i++)
    html += `<button class="pg-btn${i === page ? ' active' : ''}" data-p="${i}">${i + 1}</button>`;
  if (page < totalPages - 1)
    html += `<button class="pg-btn" data-p="${page + 1}">›</button>`;
  html += `<span class="pg-info">${page * TRADES_PER_PAGE + 1}–${Math.min((page + 1) * TRADES_PER_PAGE, total)} / ${total}</span>`;

  el.innerHTML = html;
  el.querySelectorAll('.pg-btn[data-p]').forEach(btn => {
    btn.addEventListener('click', () => { tradesPage = parseInt(btn.dataset.p); renderTradesTable(); });
  });
}

['trade-filter-mode', 'trade-filter-side'].forEach(id => {
  document.getElementById(id)?.addEventListener('change', loadTrades);
});

// ── Sağ panel ─────────────────────────────────────────────────────────────────

function applyStatusToPanel(d) {
  setText('rp-candles', Number(d.db.candles).toLocaleString('tr-TR'));
  setText('rp-symbols', d.db.symbols);
  const bf = d.backfill;
  setText('rp-bf-pct', bf.running ? 'Çalışıyor' : bf.symbols_done > 0 ? `${bf.symbols_done} sembol` : '—');
  const fill = document.getElementById('rp-bf-fill');
  if (fill) fill.style.width = bf.running ? '100%' : '0%';
  setText('rp-bf-last', bf.last_symbol ? `Son: ${bf.last_symbol}` : '');
}

function applyPnlStats(stats) {
  setText('rp-total', stats.total_trades || '—');
  const wr   = stats.win_rate;
  const wrEl = document.getElementById('rp-winrate');
  if (wrEl) {
    wrEl.textContent = wr != null ? fmtNum(wr * 100) + '%' : '—';
    wrEl.className   = 'kv-v ' + (wr >= 0.5 ? 'c-green' : 'c-red');
  }
  const pnlEl = document.getElementById('rp-total-pnl');
  if (pnlEl) {
    const pnl = stats.total_pnl;
    pnlEl.textContent = pnl != null ? (pnl >= 0 ? '+' : '') + fmtNum(pnl) + ' USDT' : '—';
    pnlEl.className   = 'kv-v ' + (pnl >= 0 ? 'c-green' : 'c-red');
  }
  setText('rp-avg-win',  stats.avg_win  != null ? '+' + fmtNum(stats.avg_win)  + ' USDT' : '—');
  setText('rp-avg-loss', stats.avg_loss != null ? fmtNum(stats.avg_loss)        + ' USDT' : '—');
  setText('rp-best',     stats.best_trade  != null ? '+' + fmtNum(stats.best_trade)  + ' USDT' : '—');
  setText('rp-worst',    stats.worst_trade != null ? fmtNum(stats.worst_trade)        + ' USDT' : '—');
  setText('rp-pf',       stats.profit_factor != null ? fmtNum(stats.profit_factor) : '—');
}

function applyModel(model) {
  setText('rp-model-status', model.status);
  setText('rp-model-steps', model.steps ? Number(model.steps).toLocaleString('tr-TR') : '—');
  if (model.log?.length) {
    const terminal = document.getElementById('log-terminal');
    if (terminal && terminal.childElementCount === 0) {
      model.log.forEach(line => {
        let level = 'info';
        if (line.includes('ERROR')) level = 'error';
        else if (line.includes('WARNING')) level = 'warn';
        else if (line.includes('tamamlandı') || line.includes('OK')) level = 'good';
        appendLog(level, line);
      });
    }
  }
}

async function loadPnlAndModel() {
  try {
    const [stats, model] = await Promise.all([
      fetch('/api/pnl/stats').then(r => r.json()),
      fetch('/api/model/status').then(r => r.json()),
    ]);
    applyPnlStats(stats);
    applyModel(model);
  } catch (e) {
    console.warn('loadPnlAndModel:', e);
  }
}

// mukan-status eventi — her 15sn pollStatus'tan gelir
// positions + trades'i de burada güncelle, ayrı interval gerekmez
window.addEventListener('mukan-status', e => {
  applyStatusToPanel(e.detail);
  loadPositions();
  loadTrades();
});

// ── Acil durdur ───────────────────────────────────────────────────────────────

document.getElementById('btn-emergency-stop')?.addEventListener('click', async () => {
  if (!confirm('ACİL DURDURMA — tüm işlemler durdurulacak. Emin misin?')) return;
  await fetch('/api/bot/emergency-stop', { method: 'POST' });
  appendLog('error', 'ACİL DURDURMA tetiklendi');
  loadPnlAndModel();
});

// ── Init ──────────────────────────────────────────────────────────────────────

async function init() {
  await loadSymbolList();              // önce listeyi doldur
  await switchSymbol(currentSymbol);
  await Promise.all([loadTrades(), loadPnlAndModel(), loadPositions()]);
  setInterval(loadPnlAndModel, 5 * 60_000);
}

init();

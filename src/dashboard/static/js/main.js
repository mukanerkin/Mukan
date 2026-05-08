'use strict';

// ── Yardımcılar ───────────────────────────────────────────────────────────────

export function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val;
}

export function fmtNum(n, dec = 2) {
  if (n == null || isNaN(n)) return '—';
  return Number(n).toLocaleString('tr-TR', {
    minimumFractionDigits: dec,
    maximumFractionDigits: dec,
  });
}

export function fmtDt(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('tr-TR', {
    month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
  });
}

export function fmtVol(v) {
  if (v == null) return '—';
  if (v >= 1e9) return (v / 1e9).toFixed(2) + 'B';
  if (v >= 1e6) return (v / 1e6).toFixed(2) + 'M';
  if (v >= 1e3) return (v / 1e3).toFixed(1) + 'K';
  return fmtNum(v, 0);
}

// ── Saat ──────────────────────────────────────────────────────────────────────

function updateClock() {
  setText('sb-clock', new Date().toUTCString().replace(' GMT', ' UTC'));
}
setInterval(updateClock, 1000);
updateClock();

// ── Uygulama WebSocket ────────────────────────────────────────────────────────

const proto = location.protocol === 'https:' ? 'wss' : 'ws';
let ws;

function setDot(id, state) {
  const el = document.getElementById(id);
  if (el) el.className = 'sb-dot ' + state;
}

function connectWS() {
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onopen  = () => setDot('sb-ws-dot', 'ok');
  ws.onclose = () => { setDot('sb-ws-dot', 'err'); setTimeout(connectWS, 3000); };
  ws.onerror = () => setDot('sb-ws-dot', 'err');
  ws.onmessage = e => {
    try {
      const msg = JSON.parse(e.data);
      window.dispatchEvent(new CustomEvent('mukan-ws', { detail: msg }));
    } catch {}
  };
}

// ── Statusbar fiyatları — watchlist'ten dinamik ───────────────────────────────

let sbTickerWs  = null;
let sbWatchlist = [];          // şu an bağlı olan semboller
const sbPrices  = {};          // sym → son fiyat

function buildSbPricesDOM(symbols) {
  const container = document.getElementById('sb-prices');
  if (!container) return;
  container.innerHTML = symbols.map(sym => {
    const id = 'sbp-' + sym.toLowerCase().replace('/', '');
    return `<span class="sb-price-item">${sym.replace('/USDT', '')} <span class="sb-price-val" id="${id}">—</span></span>`;
  }).join('');
}

function connectSbPrices(symbols) {
  // Aynı liste ise yeniden bağlanma
  const sorted = [...symbols].sort().join(',');
  if (sorted === [...sbWatchlist].sort().join(',') && sbTickerWs?.readyState === WebSocket.OPEN) return;

  if (sbTickerWs) {
    sbTickerWs._dead = true;
    sbTickerWs.close();
  }

  sbWatchlist = [...symbols];
  buildSbPricesDOM(symbols);

  if (!symbols.length) return;

  const streams = symbols
    .map(s => s.replace('/', '').toLowerCase() + '@miniTicker')
    .join('/');

  sbTickerWs = new WebSocket(`wss://stream.binance.com:9443/stream?streams=${streams}`);

  sbTickerWs.onmessage = e => {
    try {
      const { data } = JSON.parse(e.data);
      const sym = data.s?.toUpperCase();           // BTCUSDT
      const display = sym?.replace('USDT', '');    // BTC
      const id = 'sbp-' + sym?.toLowerCase();
      const el = document.getElementById(id);
      if (el) {
        const price = parseFloat(data.c);
        el.textContent = price.toLocaleString('tr-TR', { minimumFractionDigits: 2 });
        // Flaş rengi
        const prev = sbPrices[sym];
        if (prev != null) {
          el.style.color = price > prev ? 'var(--green)' : price < prev ? 'var(--red)' : '';
          setTimeout(() => { el.style.color = ''; }, 600);
        }
        sbPrices[sym] = price;
      }
    } catch {}
  };
  sbTickerWs.onerror = () => {};
  sbTickerWs.onclose = () => {
    if (!sbTickerWs._dead) setTimeout(() => connectSbPrices(sbWatchlist), 5000);
  };
}

// ── Config yükle (timeframes + watchlist) ────────────────────────────────────
// Tüm sayfalar bu event'i dinleyebilir

async function loadConfig() {
  try {
    const d = await fetch('/api/config').then(r => r.json());
    // Watchlist'i USDT formatına normalize et
    const symbols = (d.watchlist || ['BTC', 'ETH', 'SOL'])
      .map(s => s.includes('/') ? s : s + '/USDT');
    connectSbPrices(symbols);
    window.dispatchEvent(new CustomEvent('mukan-config', { detail: d }));
  } catch {}
}

// ── Mod yönetimi ──────────────────────────────────────────────────────────────

const MODE_COLORS = {
  idle: 'var(--text-muted)', testing: 'var(--yellow)',
  training: 'var(--blue)',   live: 'var(--green)',
};

export function applyMode(mode) {
  setText('nav-mode-label', mode?.toUpperCase() ?? '—');
  const dot = document.getElementById('nav-mode-dot');
  if (dot) {
    dot.className = 'mode-dot';
    dot.style.background = MODE_COLORS[mode] || 'var(--text-muted)';
  }
  document.querySelectorAll('.mode-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.mode === mode);
  });
}

document.querySelectorAll('.mode-btn').forEach(btn => {
  btn.addEventListener('click', async () => {
    const mode = btn.dataset.mode;
    if (mode === 'live') {
      if (!confirm('CANLI MOD — gerçek para ile işlem yapılacak. Emin misin?')) return;
    }
    await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode }),
    });
    applyMode(mode);
  });
});

// ── /api/status poller ────────────────────────────────────────────────────────

async function pollStatus() {
  try {
    const d = await fetch('/api/status').then(r => r.json());

    setDot('sb-db-dot', d.db.candles > 0 ? 'ok' : 'warn');
    setDot('sb-api-dot', 'ok');
    setText('sb-candles', Number(d.db.candles).toLocaleString('tr-TR') + ' mum');

    const bf = d.backfill;
    setText('sb-backfill', bf.running
      ? `BF: çalışıyor${bf.last_symbol ? ' · ' + bf.last_symbol : ''}`
      : bf.symbols_done > 0 ? `BF: ✓ ${bf.symbols_done} sembol` : 'BF: —'
    );

    applyMode(d.bot_mode);
    window.dispatchEvent(new CustomEvent('mukan-status', { detail: d }));
  } catch {
    setDot('sb-api-dot', 'err');
  }
}

// ── Ayarlar kaydedilince watchlist'i güncelle ─────────────────────────────────
// settings.js POST /api/settings yaptıktan sonra bu event'i atar

window.addEventListener('mukan-settings-saved', () => loadConfig());

// ── Bootstrap ─────────────────────────────────────────────────────────────────

connectWS();

document.addEventListener('DOMContentLoaded', () => {
  loadConfig();
  pollStatus();
  setInterval(pollStatus, 15_000);
  setInterval(loadConfig, 60_000);   // watchlist değişimini 1 dk'da yakala
});

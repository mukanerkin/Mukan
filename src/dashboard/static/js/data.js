// Data management page

// Tablo header'daki th'lerden TF listesini oku (tek kaynak: backend TIMEFRAMES)
const TIMEFRAMES = [...document.querySelectorAll('#data-table thead th')]
  .map(th => th.textContent.trim())
  .filter(t => t && t !== 'Sembol');

// ── State ──────────────────────────────────────────────────────────────────────
let summaryData  = {};
let bfSymbols    = [];
let bfTFs        = new Set();
let filterTF     = 'all';
let searchQuery  = '';
let pollTimer    = null;
let allSymbols   = [];   // Binance'tan gelen tüm semboller

// ── DOM refs ───────────────────────────────────────────────────────────────────
const tbody        = document.getElementById('data-tbody');
const symSearch    = document.getElementById('sym-search');
const filterTFGrid = document.getElementById('filter-tf-grid');
const refreshBtn   = document.getElementById('refresh-btn');
const lastRefresh  = document.getElementById('last-refresh');
const dsSymbols    = document.getElementById('ds-symbols');
const dsFiles      = document.getElementById('ds-files');
const dsRows       = document.getElementById('ds-rows');

// Backfill form
const bfSymSelect    = document.getElementById('bf-sym-select');
const bfSymAdd       = document.getElementById('bf-sym-add');
const bfCoinChips    = document.getElementById('bf-coin-chips');
const bfLoadWatchlist = document.getElementById('bf-load-watchlist');
const bfLoadAll      = document.getElementById('bf-load-all');
const bfSymSearch    = document.getElementById('bf-sym-search');
const bfTFGrid       = document.getElementById('bf-tf-grid');
const bfStartBtn     = document.getElementById('bf-start-btn');
const bfStopBtn      = document.getElementById('bf-stop-btn');
const bfStatusMsg    = document.getElementById('bf-status-msg');
const bfLogWrap      = document.getElementById('bf-log-wrap');
const bfTerminal     = document.getElementById('bf-terminal');

// ── Binance sembol listesi ──────────────────────────────────────────────────────
async function loadSymbolList() {
  try {
    const d = await fetch('https://api.binance.com/api/v3/exchangeInfo').then(r => r.json());
    allSymbols = d.symbols
      .filter(s => s.quoteAsset === 'USDT' && s.status === 'TRADING' && s.isSpotTradingAllowed)
      .map(s => s.baseAsset + '/USDT')
      .sort();
    renderSymSelect(allSymbols);
  } catch (e) {
    console.warn('Sembol listesi yüklenemedi:', e);
  }
}

function renderSymSelect(symbols) {
  if (!bfSymSelect) return;
  bfSymSelect.innerHTML = `<option value="">— seç —</option>`
    + symbols.map(s => `<option value="${s}">${s}</option>`).join('');
}

// Canlı arama filtresi
bfSymSearch?.addEventListener('input', () => {
  const q = bfSymSearch.value.trim().toUpperCase();
  const filtered = q ? allSymbols.filter(s => s.includes(q)) : allSymbols;
  renderSymSelect(filtered);
  bfSymSelect.size = Math.min(filtered.length + 1, 8);
});

bfSymAdd?.addEventListener('click', () => {
  const val = bfSymSelect?.value;
  if (val) addBfCoin(val);
});

bfSymSelect?.addEventListener('dblclick', () => {
  const val = bfSymSelect.value;
  if (val) addBfCoin(val);
});

// ── Summary load ───────────────────────────────────────────────────────────────
async function loadSummary() {
  try {
    const r = await fetch('/api/data/summary');
    const d = await r.json();
    summaryData = d.symbols || {};

    dsSymbols.textContent = Object.keys(summaryData).length.toLocaleString('tr-TR');
    dsFiles.textContent   = d.total_files.toLocaleString('tr-TR');
    dsRows.textContent    = d.total_rows >= 1_000_000
      ? (d.total_rows / 1_000_000).toFixed(1) + 'M'
      : d.total_rows.toLocaleString('tr-TR');

    lastRefresh.textContent = new Date().toLocaleTimeString('tr-TR');
    renderTable();
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-row">Yükleme hatası: ${e.message}</td></tr>`;
  }
}

// ── Table render ───────────────────────────────────────────────────────────────
function renderTable() {
  let symbols = Object.keys(summaryData).sort();

  if (searchQuery) {
    symbols = symbols.filter(s => s.toLowerCase().includes(searchQuery.toLowerCase()));
  }

  if (filterTF !== 'all') {
    symbols = symbols.filter(s => summaryData[s]?.[filterTF]?.rows > 0);
  }

  if (!symbols.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-row">Veri yok — backfill başlatın</td></tr>`;
    return;
  }

  tbody.innerHTML = symbols.map(sym => {
    const cells = TIMEFRAMES.map(tf => {
      const info = summaryData[sym]?.[tf];
      if (!info || !info.rows) {
        return `<td class="dt-cell dt-empty">—</td>`;
      }
      const rows = info.rows >= 1000 ? (info.rows / 1000).toFixed(1) + 'K' : info.rows;
      const age  = info.last ? daysSince(info.last) : null;
      const cls  = age === null ? '' : age <= 1 ? 'dt-fresh' : age <= 7 ? 'dt-ok' : 'dt-stale';
      return `<td class="dt-cell ${cls}" title="${info.first} → ${info.last} · ${info.size_kb}KB">
        <span class="dt-rows">${rows}</span>
        <span class="dt-date">${info.last || ''}</span>
      </td>`;
    }).join('');

    const hasAny = TIMEFRAMES.some(tf => (summaryData[sym]?.[tf]?.rows || 0) > 0);

    return `<tr>
      <td class="dt-sym">${sym}</td>
      ${cells}
      <td class="dt-actions">
        <button class="micro-btn dt-backfill-btn" data-sym="${sym}" title="Bu sembolü güncelle">↻</button>
        ${hasAny ? `<button class="micro-btn dt-delete-btn" data-sym="${sym}" title="Sil" style="color:var(--red)">✕</button>` : ''}
      </td>
    </tr>`;
  }).join('');

  tbody.querySelectorAll('.dt-backfill-btn').forEach(btn => {
    btn.addEventListener('click', () => quickBackfill(btn.dataset.sym));
  });
  tbody.querySelectorAll('.dt-delete-btn').forEach(btn => {
    btn.addEventListener('click', () => deleteSymbol(btn.dataset.sym));
  });
}

function daysSince(dateStr) {
  const d = new Date(dateStr);
  return Math.floor((Date.now() - d.getTime()) / 86_400_000);
}

// ── Filters ────────────────────────────────────────────────────────────────────
symSearch.addEventListener('input', () => {
  searchQuery = symSearch.value.trim();
  renderTable();
});

filterTFGrid.querySelectorAll('.tf-multi-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    filterTFGrid.querySelectorAll('.tf-multi-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    filterTF = btn.dataset.tf;
    renderTable();
  });
});

refreshBtn.addEventListener('click', loadSummary);

// ── Backfill — coin chip yönetimi ──────────────────────────────────────────────
function addBfCoin(raw) {
  let sym = raw.toUpperCase().trim().replace(/[^A-Z0-9/]/g, '');
  if (!sym) return;
  if (!sym.includes('/')) sym = sym + '/USDT';
  if (bfSymbols.includes(sym)) return;
  bfSymbols.push(sym);
  renderBfChips();
}

function renderBfChips() {
  bfCoinChips.innerHTML = bfSymbols.map(sym => `
    <span class="coin-chip">
      ${sym}
      <button class="chip-remove" data-sym="${sym}">×</button>
    </span>
  `).join('');
  bfCoinChips.querySelectorAll('.chip-remove').forEach(btn => {
    btn.addEventListener('click', () => {
      bfSymbols = bfSymbols.filter(s => s !== btn.dataset.sym);
      renderBfChips();
    });
  });
}

bfLoadWatchlist?.addEventListener('click', async () => {
  const r = await fetch('/api/settings');
  const d = await r.json();
  bfSymbols = (d.watchlist || []).map(s => s.includes('/') ? s : s + '/USDT');
  renderBfChips();
});

bfLoadAll?.addEventListener('click', () => {
  if (!allSymbols.length) { showMsg(bfStatusMsg, 'Liste henüz yüklenmedi', 'warn'); return; }
  if (!confirm(`Tüm ${allSymbols.length} USDT çifti eklencek. Emin misin?`)) return;
  bfSymbols = [...allSymbols];
  renderBfChips();
});

bfTFGrid.querySelectorAll('.tf-multi-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const tf = btn.dataset.tf;
    if (bfTFs.has(tf)) { bfTFs.delete(tf); btn.classList.remove('active'); }
    else               { bfTFs.add(tf);    btn.classList.add('active'); }
  });
});

// ── Backfill başlat / durdur ───────────────────────────────────────────────────
bfStartBtn.addEventListener('click', async () => {
  const payload = {
    symbols:    bfSymbols,
    timeframes: [...bfTFs],
    // days: gönderilmiyor → backend None alır → en eski mumdan başlar
  };
  try {
    const r = await fetch('/api/data/backfill', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    if (d.status === 'already_running') {
      showMsg(bfStatusMsg, 'Zaten çalışıyor', 'warn');
      setBackfillRunning(true);
      bfLogWrap.style.display = '';
      startLogPoll();
    } else if (d.status === 'started') {
      showMsg(bfStatusMsg, `Başlatıldı (PID: ${d.pid})`, 'ok');
      setBackfillRunning(true);
      bfLogWrap.style.display = '';
      startLogPoll();
    }
  } catch {
    showMsg(bfStatusMsg, 'Başlatılamadı', 'err');
  }
});

bfStopBtn.addEventListener('click', async () => {
  try {
    await fetch('/api/data/backfill/stop', { method: 'POST' });
    setBackfillRunning(false);
    stopLogPoll();
    showMsg(bfStatusMsg, 'Durduruldu', 'ok');
  } catch {
    showMsg(bfStatusMsg, 'Durdurma hatası', 'err');
  }
});

function setBackfillRunning(running) {
  bfStartBtn.style.display = running ? 'none' : '';
  bfStopBtn.style.display  = running ? '' : 'none';
}

// ── Log polling ────────────────────────────────────────────────────────────────
function startLogPoll() {
  stopLogPoll();
  pollTimer = setInterval(pollLog, 3000);
  pollLog();
}

function stopLogPoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

async function pollLog() {
  try {
    const r = await fetch('/api/data/backfill/log');
    const d = await r.json();
    if (d.lines.length) {
      bfTerminal.innerHTML = d.lines.map(line => {
        const lvl = /error/i.test(line) ? 'error' : /warn/i.test(line) ? 'warn'
                  : /tamamlandı|complete/i.test(line) ? 'good' : 'info';
        const msg = line.replace(/^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}[.,\d]*\s*\|\s*\w+\s*\|\s*/, '');
        return `<div class="log-line"><span class="log-level ${lvl}">${lvl.slice(0,4).toUpperCase()}</span><span class="log-msg">${escHtml(msg)}</span></div>`;
      }).join('');
      bfTerminal.scrollTop = bfTerminal.scrollHeight;
    }
    setBackfillRunning(d.running);
    if (!d.running) {
      stopLogPoll();
      loadSummary();
    }
  } catch { /* ignore */ }
}

// ── Quick actions ──────────────────────────────────────────────────────────────
async function quickBackfill(symbol) {
  await fetch('/api/data/backfill', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbols: [symbol] }),
  });
  bfLogWrap.style.display = '';
  startLogPoll();
}

async function deleteSymbol(symbol) {
  if (!confirm(`${symbol} için tüm CSV dosyaları silinsin mi?`)) return;
  const r = await fetch('/api/data/symbol/delete', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol }),
  });
  const d = await r.json();
  showMsg(bfStatusMsg, `${d.deleted.length} dosya silindi`, 'ok');
  loadSummary();
}

// ── Helpers ────────────────────────────────────────────────────────────────────
function showMsg(el, text, type) {
  el.textContent = text;
  el.className = 's-status-msg ' + type;
  setTimeout(() => { el.textContent = ''; el.className = 's-status-msg'; }, 3500);
}

function escHtml(s) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// ── Init ───────────────────────────────────────────────────────────────────────
async function init() {
  await Promise.all([loadSummary(), loadSymbolList()]);
  // Sayfa açılırken backfill zaten çalışıyor olabilir
  const r = await fetch('/api/data/backfill/log');
  const d = await r.json();
  if (d.running) {
    setBackfillRunning(true);
    bfLogWrap.style.display = '';
    if (d.lines.length) {
      bfTerminal.innerHTML = d.lines.map(line => {
        const lvl = /error/i.test(line) ? 'error' : /warn/i.test(line) ? 'warn' : 'info';
        const msg = line.replace(/^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}[.,\d]*\s*\|\s*\w+\s*\|\s*/, '');
        return `<div class="log-line"><span class="log-level ${lvl}">${lvl.slice(0,4).toUpperCase()}</span><span class="log-msg">${escHtml(msg)}</span></div>`;
      }).join('');
    }
    startLogPoll();
  }
}

init();

// Model/Training page logic

// TF listesi DOM'dan (tek kaynak: backend TIMEFRAMES)
const TIMEFRAMES = [...document.querySelectorAll('#train-tf-grid .tf-multi-btn')]
  .map(b => b.dataset.tf);

// ── State ──────────────────────────────────────────────────────────────────────
let trainSymbols   = ['BTC/USDT'];
let selectedTF     = '1h';
let pollTimer      = null;
let totalTimesteps = 0;  // 0 = otomatik (backend TF'ye göre seçer)
let knownTotal     = 0;  // eğitim başladıktan sonra öğrenilen gerçek toplam adım
let knownSteps     = 0;  // görülen en yüksek adım — geri gidişi önler

// ── DOM refs ───────────────────────────────────────────────────────────────────
const coinInput      = document.getElementById('train-coin-input');
const coinAddBtn     = document.getElementById('train-coin-add');
const coinChips      = document.getElementById('train-coin-chips');
const loadWatchlist  = document.getElementById('load-watchlist-btn');
const tfGrid         = document.getElementById('train-tf-grid');
const timestepsInput = document.getElementById('timesteps-input');
const trainBtn       = document.getElementById('train-btn');
const stopBtn        = document.getElementById('stop-btn');
const trainStatusMsg = document.getElementById('train-status-msg');
const trainBadge     = document.getElementById('train-badge');
const trainTerminal  = document.getElementById('train-terminal');
const trainFill      = document.getElementById('train-progress-fill');
const tmSteps        = document.getElementById('tm-steps');
const tmPct          = document.getElementById('tm-pct');
const tmReward       = document.getElementById('tm-reward');
const tmCheckpoint   = document.getElementById('tm-checkpoint');
const msStatus       = document.getElementById('ms-status');
const msSteps        = document.getElementById('ms-steps');
const btRunBtn       = document.getElementById('bt-run-btn');
const btStatus       = document.getElementById('bt-status');
const btResults      = document.getElementById('bt-results');
const btSymbol       = document.getElementById('bt-symbol');

// ── Coin chips ─────────────────────────────────────────────────────────────────
function addCoin(raw) {
  let sym = raw.toUpperCase().trim().replace(/[^A-Z0-9]/g, '');
  if (!sym) return;
  if (!sym.endsWith('USDT')) sym = sym + 'USDT';
  const display = sym.replace('USDT', '/USDT');
  if (trainSymbols.includes(display)) return;
  trainSymbols.push(display);
  renderChips();
}

function removeCoin(sym) {
  trainSymbols = trainSymbols.filter(s => s !== sym);
  renderChips();
}

function renderChips() {
  coinChips.innerHTML = trainSymbols.map(sym => `
    <span class="coin-chip">
      ${sym}
      <button class="chip-remove" data-sym="${sym}">×</button>
    </span>
  `).join('');
  coinChips.querySelectorAll('.chip-remove').forEach(btn => {
    btn.addEventListener('click', () => removeCoin(btn.dataset.sym));
  });
}

coinAddBtn.addEventListener('click', () => {
  coinInput.value.split(/[\s,;]+/).forEach(addCoin);
  coinInput.value = '';
});

coinInput.addEventListener('keydown', e => {
  if (e.key === 'Enter' || e.key === ',') {
    e.preventDefault();
    coinInput.value.split(/[\s,;]+/).forEach(addCoin);
    coinInput.value = '';
  }
});

loadWatchlist.addEventListener('click', async () => {
  try {
    const r = await fetch('/api/settings');
    const d = await r.json();
    const wl = d.watchlist || [];
    if (!wl.length) { showMsg(trainStatusMsg, 'Ayarlarda watchlist boş', 'err'); return; }
    trainSymbols = [];
    wl.forEach(sym => {
      const display = sym.includes('/') ? sym : sym + '/USDT';
      trainSymbols.push(display);
    });
    renderChips();
  } catch {
    showMsg(trainStatusMsg, 'Ayarlar yüklenemedi', 'err');
  }
});

// ── TF selection ───────────────────────────────────────────────────────────────
tfGrid.querySelectorAll('.tf-multi-btn').forEach(btn => {
  if (btn.dataset.tf === selectedTF) btn.classList.add('active');
  btn.addEventListener('click', () => {
    tfGrid.querySelectorAll('.tf-multi-btn').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    selectedTF = btn.dataset.tf;
  });
});

// ── Model type radio ───────────────────────────────────────────────────────────
document.querySelectorAll('input[name="model_type"]').forEach(radio => {
  radio.addEventListener('change', () => {
    document.querySelectorAll('.model-type-card').forEach(c => c.classList.remove('selected'));
    radio.closest('.model-type-card').classList.add('selected');
  });
});
// init
document.querySelector('input[name="model_type"]:checked')
  ?.closest('.model-type-card')?.classList.add('selected');

// ── Timestep presets ───────────────────────────────────────────────────────────
document.querySelectorAll('.timestep-presets .ts-preset').forEach(btn => {
  if (!btn.dataset.val) return;
  btn.addEventListener('click', () => {
    document.querySelectorAll('.timestep-presets .ts-preset').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    const v = parseInt(btn.dataset.val);
    totalTimesteps = v;
    timestepsInput.value = v === 0 ? '' : v;
    timestepsInput.placeholder = v === 0 ? 'TF\'ye göre otomatik' : '';
  });
});

// ── Tarih aralığı presets ─────────────────────────────────────────────────────
const startDateInput = document.getElementById('train-start-date');
const endDateInput   = document.getElementById('train-end-date');

document.querySelectorAll('.date-presets .ts-preset').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('.date-presets .ts-preset').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    const months = parseInt(btn.dataset.months);
    if (months === 0) {
      startDateInput.value = '';
      endDateInput.value   = '';
      return;
    }
    const end   = new Date();
    const start = new Date();
    start.setMonth(start.getMonth() - months);
    endDateInput.value   = end.toISOString().slice(0, 10);
    startDateInput.value = start.toISOString().slice(0, 10);
  });
});

timestepsInput.addEventListener('input', () => {
  totalTimesteps = parseInt(timestepsInput.value) || 0;
  document.querySelectorAll('.timestep-presets .ts-preset').forEach(b => b.classList.remove('active'));
});

// ── Feature checkboxes ─────────────────────────────────────────────────────────
function getFeatures() {
  return [...document.querySelectorAll('.feature-chip-label input:checked')]
    .map(c => c.value);
}

// ── Train button ───────────────────────────────────────────────────────────────
trainBtn.addEventListener('click', async () => {
  if (!trainSymbols.length) {
    showMsg(trainStatusMsg, 'En az bir sembol seçin', 'err');
    return;
  }

  const modelType = document.querySelector('input[name="model_type"]:checked').value;
  const payload = {
    symbols:           trainSymbols,
    timeframe:         selectedTF,
    model_type:        modelType,
    features:          getFeatures(),
    timesteps:         totalTimesteps,
    start_date:        startDateInput?.value || null,
    end_date:          endDateInput?.value   || null,
    continue_training: document.getElementById('train-continue')?.checked || false,
  };

  try {
    const r = await fetch('/api/model/train', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    if (d.status === 'started') {
      knownSteps = 0;
      knownTotal = 0;
      setTraining(true);
      showMsg(trainStatusMsg, 'Eğitim başlatıldı', 'ok');
      startPolling();
    }
  } catch {
    showMsg(trainStatusMsg, 'Başlatılamadı', 'err');
  }
});

stopBtn.addEventListener('click', async () => {
  try {
    await fetch('/api/bot/emergency-stop', { method: 'POST' });
    setTraining(false);
    showMsg(trainStatusMsg, 'Durduruldu', 'ok');
  } catch {
    showMsg(trainStatusMsg, 'Durdurma hatası', 'err');
  }
});

// ── WS: anlık eğitim push ─────────────────────────────────────────────────────
window.addEventListener('mukan-ws', e => {
  const msg = e.detail;
  if (msg.type !== 'train_progress') return;
  // WS'ten gelen anlık veriyi doğrudan uygula
  applyModelStatus({
    status:      msg.running ? 'eğitiliyor' : 'hazır',
    training:    msg.running,
    steps:       msg.steps,
    total_steps: msg.total_steps,
    last_reward: msg.last_reward,
  });
  if (!msg.running) {
    setTraining(false);
    stopPolling();
    pollModelStatus(); // son durumu bir kere daha çek (log vs.)
  }
});

// ── Polling (fallback — WS yoksa veya sayfa yenilenince) ──────────────────────
function startPolling() {
  stopPolling();
  pollTimer = setInterval(pollModelStatus, 10_000);  // WS varken 10s yeterli
  pollModelStatus();
}

function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
}

async function pollModelStatus() {
  try {
    const r = await fetch('/api/model/status');
    const d = await r.json();
    applyModelStatus(d);
  } catch { /* ignore */ }
}

function applyModelStatus(d) {
  const stateMap = { hazır: 'ok', eğitiliyor: 'training', eğitilmedi: 'idle' };
  if (d.status) {
    trainBadge.textContent = d.status;
    trainBadge.className = 'train-state-badge ' + (stateMap[d.status] || 'idle');
  }

  const steps = d.steps || 0;
  // total_steps geliyorsa güncelle, gelmiyorsa önceki bilinen değeri kullan
  if (d.total_steps) knownTotal = d.total_steps;
  const total = knownTotal;

  // Adım sayısı asla geri gitmemeli — polling/WS çakışmasında eski değer gelirse yoksay
  if (steps > knownSteps) knownSteps = steps;
  const pct = total > 0 ? Math.min(100, (knownSteps / total * 100)).toFixed(1) : 0;

  if (knownSteps) tmSteps.textContent = knownSteps.toLocaleString('tr-TR');
  tmPct.textContent    = total > 0 ? pct + '%' : '—';
  if (d.last_reward != null) tmReward.textContent = d.last_reward.toFixed(4);
  tmCheckpoint.textContent = total > 0
    ? `${Math.floor(knownSteps / 100_000)} / ${Math.ceil(total / 100_000)}`
    : '—';

  trainFill.style.width = pct + '%';

  msStatus.textContent = d.status;
  msSteps.textContent  = knownSteps ? knownSteps.toLocaleString('tr-TR') : '—';

  if (d.log?.length) renderLog(d.log);
  if (d.last_backtest) applyBacktest(d.last_backtest);

  if (d.training) {
    setTraining(true);
  } else if (d.status !== 'eğitiliyor') {
    setTraining(false);
  }
}

function renderLog(lines) {
  trainTerminal.innerHTML = lines.map(line => {
    const lvl = /ERROR/i.test(line) ? 'error'
              : /WARN/i.test(line)  ? 'warn'
              : /tamamlandı|başlat|hazır/i.test(line) ? 'good'
              : 'info';
    const time = (line.match(/\d{2}:\d{2}:\d{2}/) || [''])[0];
    const msg  = line.replace(/^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}[.,\d]*\s*\|\s*\w+\s*\|\s*/, '');
    return `<div class="log-line">
      <span class="log-time">${time}</span>
      <span class="log-level ${lvl}">${lvl.toUpperCase()}</span>
      <span class="log-msg">${escHtml(msg)}</span>
    </div>`;
  }).join('');
  trainTerminal.scrollTop = trainTerminal.scrollHeight;
}

// ── Backtest ───────────────────────────────────────────────────────────────────
btRunBtn.addEventListener('click', async () => {
  showMsg(btStatus, 'Çalışıyor…', '');
  btResults.style.display = 'none';
  try {
    const r = await fetch('/api/model/backtest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol: btSymbol.value }),
    });
    const d = await r.json();
    if (d.status === 'started') {
      showMsg(btStatus, 'Backtest başlatıldı…', 'ok');
      // 8 saniye sonra sonuçları çek
      setTimeout(pollModelStatus, 8000);
    }
  } catch {
    showMsg(btStatus, 'Başlatılamadı', 'err');
  }
});

function applyBacktest(bt) {
  if (!bt) return;
  btResults.style.display = '';
  document.getElementById('bt-winrate').textContent  = bt.win_rate != null ? (bt.win_rate * 100).toFixed(1) + '%' : '—';
  document.getElementById('bt-pf').textContent       = bt.profit_factor != null ? bt.profit_factor.toFixed(2) : '—';
  document.getElementById('bt-pnl').textContent      = bt.total_pnl != null ? '$' + bt.total_pnl.toFixed(2) : '—';
  document.getElementById('bt-dd').textContent       = bt.max_drawdown != null ? (bt.max_drawdown * 100).toFixed(1) + '%' : '—';
  document.getElementById('bt-trades').textContent   = bt.n_trades ?? '—';
  document.getElementById('bt-sharpe').textContent   = bt.sharpe != null ? bt.sharpe.toFixed(2) : '—';

  const conf = bt.confidence ?? bt.win_rate ?? 0;
  const confBadge   = document.getElementById('bt-confidence-badge');
  const confVal     = document.getElementById('bt-confidence-val');
  const confVerdict = document.getElementById('bt-confidence-verdict');

  confVal.textContent = (conf * 100).toFixed(1) + '%';
  btStatus.textContent = '';

  // threshold'u ayarlardan çek (yoksa 0.65 varsayılan)
  fetch('/api/settings').then(r => r.json()).then(s => {
    const threshold = s.confidence_threshold ?? 0.65;
    const pass = conf >= threshold;
    confBadge.className   = 'confidence-badge ' + (pass ? 'pass' : 'fail');
    confVerdict.textContent = pass ? 'Onaylı — Live\'a geçebilir' : `Yetersiz (eşik: ${(threshold * 100).toFixed(0)}%)`;
  });
}

// ── Helpers ────────────────────────────────────────────────────────────────────
function setTraining(active) {
  trainBtn.style.display = active ? 'none' : '';
  stopBtn.style.display  = active ? '' : 'none';
  if (!active) stopPolling();
}

function showMsg(el, text, type) {
  el.textContent = text;
  el.className = 's-status-msg ' + type;
  if (type) setTimeout(() => { el.textContent = ''; el.className = 's-status-msg'; }, 3500);
}

function escHtml(s) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// ── Model listesi ──────────────────────────────────────────────────────────────
const modelListWrap = document.getElementById('model-list-wrap');
const mlRefreshBtn  = document.getElementById('ml-refresh');

async function loadModelList() {
  try {
    const r = await fetch('/api/model/list');
    const d = await r.json();
    renderModelList(d.models || []);
  } catch { /* ignore */ }
}

function renderModelList(models) {
  if (!models.length) {
    modelListWrap.innerHTML = '<div class="ml-empty">Henüz model yok</div>';
    return;
  }
  modelListWrap.innerHTML = models.map(m => `
    <div class="ml-item">
      <div class="ml-item-main">
        <span class="ml-name">${escHtml(m.name)}</span>
        <span class="ml-tags">
          <span class="ml-tag">${escHtml(m.timeframe)}</span>
          <span class="ml-tag">${escHtml(m.model_type)}</span>
          <span class="ml-tag">${m.size_mb} MB</span>
        </span>
      </div>
      <div class="ml-item-meta">
        <span>${escHtml(m.symbol)}</span>
        <span>${escHtml(m.data_range)}</span>
        <span>${m.total_steps !== '—' ? Number(m.total_steps).toLocaleString('tr-TR') + ' adım' : '—'}</span>
      </div>
      <div class="ml-item-actions">
        <button class="s-btn s-btn-secondary s-btn-xs ml-delete-btn" data-name="${escHtml(m.name)}">Sil</button>
      </div>
    </div>
  `).join('');

  modelListWrap.querySelectorAll('.ml-delete-btn').forEach(btn => {
    btn.addEventListener('click', async () => {
      if (!confirm(`"${btn.dataset.name}" silinsin mi?`)) return;
      try {
        const r = await fetch('/api/model/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: btn.dataset.name }),
        });
        const d = await r.json();
        if (d.deleted) loadModelList();
      } catch { /* ignore */ }
    });
  });
}

mlRefreshBtn.addEventListener('click', loadModelList);

// Eğitim bitince listeyi yenile
window.addEventListener('mukan-ws', e => {
  const msg = e.detail;
  if (msg.type === 'train_progress' && !msg.running) {
    setTimeout(loadModelList, 2000);
  }
});

// ── Init ───────────────────────────────────────────────────────────────────────
async function init() {
  renderChips();
  try {
    const r = await fetch('/api/model/status');
    const d = await r.json();
    applyModelStatus(d);
    if (d.training) {
      setTraining(true);
      startPolling();
    }
  } catch { /* ignore */ }
  loadModelList();
}

// Otomatik preset varsayılan — input boş, placeholder göster
timestepsInput.value = '';
timestepsInput.placeholder = "TF'ye göre otomatik";

init();

// Settings page logic

const API = '/api/settings';

// ── State ──────────────────────────────────────────────────────────────────────
let watchlist = [];
let activeTFs = new Set();

// ── DOM refs ───────────────────────────────────────────────────────────────────
const coinInput    = document.getElementById('coin-input');
const coinAddBtn   = document.getElementById('coin-add-btn');
const coinChips    = document.getElementById('coin-chips');
const confInput    = document.getElementById('conf-threshold');
const confBar      = document.getElementById('conf-bar');
const confMarker   = document.getElementById('conf-marker');
const posPct       = document.getElementById('pos-pct');
const maxPositions = document.getElementById('max-positions');
const maxDrawdown  = document.getElementById('max-drawdown');
const defaultSL    = document.getElementById('default-sl');
const defaultTP    = document.getElementById('default-tp');
const rrDisplay    = document.getElementById('rr-display');
const tfGrid       = document.getElementById('tf-grid');
const defaultTF    = document.getElementById('default-tf');
const tgEnabled    = document.getElementById('tg-enabled');
const tgTestBtn    = document.getElementById('tg-test-btn');
const tgStatus     = document.getElementById('tg-status');
const saveBtn      = document.getElementById('save-btn');
const saveStatus   = document.getElementById('save-status');
const emergencyBtn = document.getElementById('emergency-btn');
const emergencySt  = document.getElementById('emergency-status');

// ── Coin chips ─────────────────────────────────────────────────────────────────
function addCoin(raw) {
  const sym = raw.toUpperCase().trim().replace(/[^A-Z0-9]/g, '');
  if (!sym || watchlist.includes(sym)) return;
  watchlist.push(sym);
  renderChips();
}

function removeCoin(sym) {
  watchlist = watchlist.filter(s => s !== sym);
  renderChips();
}

function renderChips() {
  coinChips.innerHTML = watchlist.map(sym => `
    <span class="coin-chip">
      ${sym}
      <button class="chip-remove" data-sym="${sym}" title="Kaldır">×</button>
    </span>
  `).join('');
  coinChips.querySelectorAll('.chip-remove').forEach(btn => {
    btn.addEventListener('click', () => removeCoin(btn.dataset.sym));
  });
}

coinAddBtn.addEventListener('click', () => {
  const parts = coinInput.value.split(/[\s,;]+/);
  parts.forEach(addCoin);
  coinInput.value = '';
});

coinInput.addEventListener('keydown', e => {
  if (e.key === 'Enter' || e.key === ',') {
    e.preventDefault();
    const parts = coinInput.value.split(/[\s,;]+/);
    parts.forEach(addCoin);
    coinInput.value = '';
  }
});

// ── Confidence bar ─────────────────────────────────────────────────────────────
function updateConfBar() {
  const v = Math.min(1, Math.max(0, parseFloat(confInput.value) || 0));
  confBar.style.width    = `${v * 100}%`;
  confMarker.style.left  = `${v * 100}%`;
  confBar.style.background = v >= 0.7 ? 'var(--green)' : v >= 0.5 ? 'var(--yellow)' : 'var(--red)';
}
confInput.addEventListener('input', updateConfBar);

// ── R:R display ────────────────────────────────────────────────────────────────
function updateRR() {
  const sl = parseFloat(defaultSL.value) || 1;
  const tp = parseFloat(defaultTP.value) || 1;
  const rr = (tp / sl).toFixed(2);
  rrDisplay.textContent = `R:R  ${rr} : 1`;
  rrDisplay.className = 'rr-display ' + (parseFloat(rr) >= 2 ? 'rr-good' : parseFloat(rr) >= 1 ? 'rr-ok' : 'rr-bad');
}
defaultSL.addEventListener('input', updateRR);
defaultTP.addEventListener('input', updateRR);

// ── TF multi-select ────────────────────────────────────────────────────────────
tfGrid.querySelectorAll('.tf-multi-btn').forEach(btn => {
  btn.addEventListener('click', () => {
    const tf = btn.dataset.tf;
    if (activeTFs.has(tf)) {
      activeTFs.delete(tf);
      btn.classList.remove('active');
    } else {
      activeTFs.add(tf);
      btn.classList.add('active');
    }
  });
});

// ── Telegram test ──────────────────────────────────────────────────────────────
tgTestBtn.addEventListener('click', async () => {
  tgStatus.textContent = 'Gönderiliyor…';
  tgStatus.className = 's-status-msg';
  try {
    const r = await fetch('/api/telegram/test', { method: 'POST' });
    const d = await r.json();
    if (d.status === 'sent') {
      showMsg(tgStatus, 'Gönderildi ✓', 'ok');
    } else {
      showMsg(tgStatus, d.detail || 'Hata', 'err');
    }
  } catch {
    showMsg(tgStatus, 'Bağlantı hatası', 'err');
  }
});

// ── Emergency stop ─────────────────────────────────────────────────────────────
emergencyBtn.addEventListener('click', async () => {
  if (!confirm('Bot durdurulsun mu? Açık pozisyonlar kapatılmaz.')) return;
  try {
    const r = await fetch('/api/bot/emergency-stop', { method: 'POST' });
    const d = await r.json();
    showMsg(emergencySt, 'Bot durduruldu', 'ok');
  } catch {
    showMsg(emergencySt, 'Hata', 'err');
  }
});

// ── Save ───────────────────────────────────────────────────────────────────────
saveBtn.addEventListener('click', async () => {
  const payload = {
    watchlist,
    confidence_threshold: parseFloat(confInput.value),
    position_pct:         parseFloat(posPct.value),
    max_open_positions:   parseInt(maxPositions.value),
    max_drawdown_pct:     parseFloat(maxDrawdown.value),
    default_sl_pct:       parseFloat(defaultSL.value),
    default_tp_pct:       parseFloat(defaultTP.value),
    active_timeframes:    [...activeTFs],
    default_tf:           defaultTF.value,
    telegram_enabled:     tgEnabled.checked,
  };
  try {
    const r = await fetch(API, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const d = await r.json();
    if (d.status === 'ok') {
      showMsg(saveStatus, 'Kaydedildi ✓', 'ok');
      window.dispatchEvent(new CustomEvent('mukan-settings-saved'));
    } else {
      showMsg(saveStatus, 'Sunucu hatası', 'err');
    }
  } catch {
    showMsg(saveStatus, 'Bağlantı hatası', 'err');
  }
});

// ── Load ───────────────────────────────────────────────────────────────────────
async function loadSettings() {
  try {
    const r = await fetch(API);
    const d = await r.json();

    watchlist = d.watchlist || [];
    renderChips();

    confInput.value = d.confidence_threshold ?? 0.65;
    updateConfBar();

    posPct.value       = d.position_pct       ?? 5;
    maxPositions.value = d.max_open_positions  ?? 5;
    maxDrawdown.value  = d.max_drawdown_pct    ?? 15;
    defaultSL.value    = d.default_sl_pct      ?? 2;
    defaultTP.value    = d.default_tp_pct      ?? 4;
    updateRR();

    activeTFs = new Set(d.active_timeframes || ['1h', '4h']);
    tfGrid.querySelectorAll('.tf-multi-btn').forEach(btn => {
      btn.classList.toggle('active', activeTFs.has(btn.dataset.tf));
    });

    if (d.default_tf) defaultTF.value = d.default_tf;
    tgEnabled.checked = d.telegram_enabled ?? false;
  } catch (e) {
    console.error('Ayarlar yüklenemedi:', e);
  }
}

// ── Helpers ────────────────────────────────────────────────────────────────────
function showMsg(el, text, type) {
  el.textContent = text;
  el.className = 's-status-msg ' + type;
  setTimeout(() => { el.textContent = ''; el.className = 's-status-msg'; }, 3000);
}

loadSettings();

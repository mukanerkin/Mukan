'use strict';

// LightweightCharts 4.x — mum grafiği, S/R çizgileri, balina overlay

const THEME = {
  layout:          { background: { color: '#0b0d12' }, textColor: '#5a6380' },
  grid:            { vertLines: { color: '#13161f' }, horzLines: { color: '#13161f' } },
  crosshair:       { mode: 1 },
  rightPriceScale: { borderColor: '#252a3a' },
  timeScale:       { borderColor: '#252a3a', timeVisible: true, secondsVisible: false },
};

let chart        = null;
let candleSeries = null;
let srLines      = [];
let priceLines   = [];     // açık pozisyon hedef çizgileri
let klineWs      = null;
let tickerWs     = null;
let aggWs        = null;

// Kasıtlı kapatmalarda reconnect'i engelle
function _closeWS(ws) {
  if (!ws) return null;
  ws._dead = true;
  ws.close();
  return null;
}

export function stopAllWS() {
  klineWs  = _closeWS(klineWs);
  tickerWs = _closeWS(tickerWs);
  aggWs    = _closeWS(aggWs);
  whaleTrades = [];
}


// Balina overlay
const WHALE_MAX_AGE = 120;
const WHALE_MAX_R   = 26;
const WHALE_MIN_R   = 5;
let whaleCanvas  = null;
let whaleCtx     = null;
let whaleTrades  = [];
let whaleThresh  = 50_000;
let whaleScale   = 500_000;

export function initChart(containerId = 'chart-container') {
  const container = document.getElementById(containerId);
  container.innerHTML = '';
  if (chart) { chart.remove(); chart = null; }
  candleSeries = null;

  chart = LightweightCharts.createChart(container, {
    ...THEME,
    width:  container.clientWidth,
    height: container.clientHeight,
  });

  candleSeries = chart.addCandlestickSeries({
    upColor:        '#22c55e', downColor:        '#ef4444',
    borderUpColor:  '#22c55e', borderDownColor:  '#ef4444',
    wickUpColor:    '#22c55e', wickDownColor:    '#ef4444',
  });

  // Crosshair → OHLCV güncelle
  chart.subscribeCrosshairMove(p => {
    if (!p?.seriesData?.size) return;
    const d = p.seriesData.get(candleSeries);
    if (!d) return;
    document.getElementById('cb-open')?.setAttribute('data-cross', d.open);
    document.getElementById('cb-high')?.setAttribute('data-cross', d.high);
    document.getElementById('cb-low')?.setAttribute('data-cross', d.low);
    document.getElementById('cb-close')?.setAttribute('data-cross', d.close);
    _updateCrosshairDisplay(d);
  });

  new ResizeObserver(() => {
    if (chart) chart.applyOptions({
      width:  container.clientWidth,
      height: container.clientHeight,
    });
  }).observe(container);

  _initWhaleCanvas();
}

function _updateCrosshairDisplay(d) {
  const fmt = v => v?.toLocaleString('tr-TR', { minimumFractionDigits: 2, maximumFractionDigits: 8 });
  const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = fmt(v) ?? '—'; };
  set('cb-open',  d.open);
  set('cb-high',  d.high);
  set('cb-low',   d.low);
  set('cb-close', d.close);
}

export async function loadCandles(symbol, timeframe, limit = 1000) {
  try {
    const sym  = symbol.replace('/', '');
    const url  = `https://api.binance.com/api/v3/klines?symbol=${sym}&interval=${timeframe}&limit=${limit}`;
    const rows = await fetch(url).then(r => r.json());

    const seen = new Set();
    const deduped = [];
    for (const r of rows) {
      const time = Math.floor(r[0] / 1000);
      if (!seen.has(time)) {
        seen.add(time);
        deduped.push({ time, open: parseFloat(r[1]), high: parseFloat(r[2]), low: parseFloat(r[3]), close: parseFloat(r[4]) });
      }
    }

    if (!deduped.length) return;
    candleSeries.setData(deduped);
    chart.timeScale().scrollToRealTime();
    drawSupportResistance(deduped);
  } catch (e) {
    console.warn('loadCandles hata:', e);
  }
}

// ── S/R çizgileri ─────────────────────────────────────────────────────────────

function drawSupportResistance(candles) {
  srLines.forEach(l => candleSeries.removePriceLine(l));
  srLines = [];
  if (candles.length < 20) return;

  const left = 5, right = 5;
  const highs = [], lows = [];

  for (let i = left; i < candles.length - right; i++) {
    const c = candles[i];
    let isH = true, isL = true;
    for (let j = i - left; j <= i + right; j++) {
      if (j === i) continue;
      if (candles[j].high >= c.high) isH = false;
      if (candles[j].low  <= c.low)  isL = false;
    }
    if (isH) highs.push(c.high);
    if (isL) lows.push(c.low);
  }

  const cur   = candles[candles.length - 1].close;
  const thr   = cur * 0.003;

  function cluster(pivots) {
    const sorted = [...pivots].sort((a, b) => a - b);
    const groups = [];
    for (const p of sorted) {
      const last = groups[groups.length - 1];
      if (last && p - last[last.length - 1] <= thr) last.push(p);
      else groups.push([p]);
    }
    return groups
      .filter(g => g.length >= 2)
      .map(g => g.reduce((s, v) => s + v, 0) / g.length);
  }

  const near = levels => [...levels]
    .map(p => ({ p, d: Math.abs(p - cur) }))
    .sort((a, b) => a.d - b.d)
    .slice(0, 4)
    .map(x => x.p);

  near(cluster(highs)).forEach(price => {
    srLines.push(candleSeries.createPriceLine({
      price, color: 'rgba(239,68,68,0.5)', lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: false, title: 'R',
    }));
  });

  near(cluster(lows)).forEach(price => {
    srLines.push(candleSeries.createPriceLine({
      price, color: 'rgba(34,197,94,0.5)', lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dashed,
      axisLabelVisible: false, title: 'S',
    }));
  });
}

// ── Açık pozisyon çizgileri ───────────────────────────────────────────────────

export function updatePositionLines(positions) {
  if (!candleSeries) return;
  priceLines.forEach(l => candleSeries.removePriceLine(l));
  priceLines = [];
  positions.forEach(p => {
    priceLines.push(candleSeries.createPriceLine({
      price: p.entry_price,
      color: 'rgba(99,102,241,0.7)',
      lineWidth: 1,
      lineStyle: LightweightCharts.LineStyle.Dotted,
      axisLabelVisible: true,
      title: p.symbol,
    }));
  });
}

// ── Binance kline WebSocket ───────────────────────────────────────────────────

export function startKlineWS(symbol, timeframe) {
  klineWs = _closeWS(klineWs);
  const sym = symbol.replace('/', '').toLowerCase();
  const ws  = new WebSocket(`wss://stream.binance.com:9443/ws/${sym}@kline_${timeframe}`);
  klineWs   = ws;
  ws.onmessage = e => {
    const k = JSON.parse(e.data).k;
    if (!candleSeries) return;
    const candle = {
      time:  Math.floor(parseInt(k.t, 10) / 1000),
      open:  parseFloat(k.o), high: parseFloat(k.h),
      low:   parseFloat(k.l), close: parseFloat(k.c),
    };
    try { candleSeries.update(candle); } catch (_) {}
    const fmt = v => parseFloat(v).toLocaleString('tr-TR', { minimumFractionDigits: 2, maximumFractionDigits: 8 });
    document.getElementById('cb-close') && (document.getElementById('cb-close').textContent = fmt(k.c));
    document.getElementById('cb-high')  && (document.getElementById('cb-high').textContent  = fmt(k.h));
    document.getElementById('cb-low')   && (document.getElementById('cb-low').textContent   = fmt(k.l));
  };
  ws.onerror  = () => {};
  ws.onclose  = () => { if (!ws._dead) setTimeout(() => startKlineWS(symbol, timeframe), 5000); };
}

// ── Binance ticker (24s) — WebSocket stream ──────────────────────────────────

function _applyTicker(t) {
  const fmt    = v => parseFloat(v).toLocaleString('tr-TR', { minimumFractionDigits: 2, maximumFractionDigits: 8 });
  const change = parseFloat(t.P ?? t.priceChangePercent);
  const last   = t.c ?? t.lastPrice;
  const open24 = t.o ?? t.openPrice;
  const high24 = t.h ?? t.highPrice;
  const low24  = t.l ?? t.lowPrice;
  const vol    = t.q ?? t.quoteVolume;

  document.getElementById('cb-price') && (document.getElementById('cb-price').textContent = fmt(last));
  const chEl = document.getElementById('cb-change');
  if (chEl) {
    chEl.textContent = (change >= 0 ? '+' : '') + change.toFixed(2) + '%';
    chEl.className   = 'cb-change ' + (change >= 0 ? 'c-green' : 'c-red');
  }
  document.getElementById('cb-open')  && (document.getElementById('cb-open').textContent  = fmt(open24));
  document.getElementById('cb-vol')   && (document.getElementById('cb-vol').textContent   = _fmtVol(parseFloat(vol)));
  document.getElementById('cb-h24')   && (document.getElementById('cb-h24').textContent   = fmt(high24));
  document.getElementById('cb-l24')   && (document.getElementById('cb-l24').textContent   = fmt(low24));

  whaleThresh = Math.max(5_000,  parseFloat(vol) * 0.0001);
  whaleScale  = Math.max(50_000, parseFloat(vol) * 0.005);
}

export function startTickerWS(symbol) {
  tickerWs = _closeWS(tickerWs);
  const sym = symbol.replace('/', '').toLowerCase();
  const ws  = new WebSocket(`wss://stream.binance.com:9443/ws/${sym}@ticker`);
  tickerWs  = ws;
  ws.onmessage = e => _applyTicker(JSON.parse(e.data));
  ws.onerror   = () => {};
  ws.onclose   = () => { if (!ws._dead) setTimeout(() => startTickerWS(symbol), 5000); };
}

export async function loadTicker(symbol) {
  const sym = symbol.replace('/', '');
  try {
    const t = await fetch(`https://api.binance.com/api/v3/ticker/24hr?symbol=${sym}`).then(r => r.json());
    _applyTicker(t);
  } catch {}
}

function _fmtVol(v) {
  if (v >= 1e9) return (v / 1e9).toFixed(2) + 'B';
  if (v >= 1e6) return (v / 1e6).toFixed(2) + 'M';
  return v.toFixed(0);
}

// ── Balina overlay ────────────────────────────────────────────────────────────

function _initWhaleCanvas() {
  whaleCanvas = document.getElementById('whale-canvas');
  if (!whaleCanvas) return;
  whaleCtx = whaleCanvas.getContext('2d');

  const container = document.getElementById('chart-container');
  const resize = () => {
    whaleCanvas.width  = container.clientWidth;
    whaleCanvas.height = container.clientHeight;
  };
  resize();
  new ResizeObserver(resize).observe(container);
  _renderWhales();
}

function _renderWhales() {
  requestAnimationFrame(_renderWhales);
  if (!whaleCtx || !chart || !candleSeries) return;

  const W = whaleCanvas.width, H = whaleCanvas.height;
  whaleCtx.clearRect(0, 0, W, H);

  const now = Date.now() / 1000;
  whaleTrades = whaleTrades.filter(t => now - t.ts < WHALE_MAX_AGE);

  for (const t of whaleTrades) {
    const x = chart.timeScale().timeToCoordinate(Math.floor(t.ts));
    const y = candleSeries.priceToCoordinate(t.price);
    if (x == null || y == null) continue;

    const age   = now - t.ts;
    const fade  = Math.max(0, 1 - age / WHALE_MAX_AGE);
    const ratio = Math.min(t.usdt / whaleScale, 1);
    const r     = WHALE_MIN_R + (WHALE_MAX_R - WHALE_MIN_R) * ratio;
    const alpha = fade * (t.buy ? 0.7 : 0.6);

    whaleCtx.beginPath();
    whaleCtx.arc(x, y, r, 0, Math.PI * 2);
    whaleCtx.fillStyle   = t.buy ? `rgba(34,197,94,${alpha})` : `rgba(239,68,68,${alpha})`;
    whaleCtx.fill();
    whaleCtx.strokeStyle = t.buy ? `rgba(34,197,94,${Math.min(1, alpha * 1.4)})` : `rgba(239,68,68,${Math.min(1, alpha * 1.4)})`;
    whaleCtx.lineWidth   = 1.5;
    whaleCtx.stroke();
  }
}

export function startAggWS(symbol) {
  aggWs = _closeWS(aggWs);
  whaleTrades = [];   // eski coin'in balina izlerini temizle
  const sym = symbol.replace('/', '').toLowerCase();
  const ws  = new WebSocket(`wss://stream.binance.com:9443/ws/${sym}@aggTrade`);
  aggWs = ws;
  ws.onmessage = e => {
    const t     = JSON.parse(e.data);
    const price = parseFloat(t.p);
    const usdt  = price * parseFloat(t.q);
    if (usdt < whaleThresh) return;
    whaleTrades.push({ price, usdt, buy: !t.m, ts: Date.now() / 1000 });
    if (whaleTrades.length > 500) whaleTrades.shift();
  };
  ws.onerror  = () => {};
  ws.onclose  = () => { if (!ws._dead) setTimeout(() => startAggWS(symbol), 5000); };
}

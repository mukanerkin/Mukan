import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

import bcrypt
import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from loguru import logger
from sqlalchemy import text

load_dotenv("/opt/mukan/.env")

from src.data.database import db

app = FastAPI(title="Mukan Dashboard")

BASE_DIR      = Path(__file__).parent
STATIC_DIR    = BASE_DIR / "static"
TMPL_DIR      = BASE_DIR / "templates"
SETTINGS_FILE = Path("/opt/mukan/data/settings.json")
SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TMPL_DIR))

VERSION = "0.1.0"

try:
    import subprocess as _sp
    _git_hash = _sp.check_output(["git", "rev-parse", "--short", "HEAD"], cwd="/opt/mukan", text=True).strip()
except Exception:
    _git_hash = "dev"

import time as _time
BUILD_T = f"{_git_hash}-{int(_time.time())}"

from src.data.fetcher import TIMEFRAMES as _TIMEFRAMES
templates.env.globals["TIMEFRAMES"] = _TIMEFRAMES
templates.env.globals["t"] = BUILD_T

# ── Auth ──────────────────────────────────────────────────────────────────────

SECRET_KEY          = os.environ["SECRET_KEY"]
_PASSWORD_HASH      = os.environ["ADMIN_PASSWORD_HASH"].encode()
_signer             = URLSafeTimedSerializer(SECRET_KEY)
SESSION_COOKIE      = "mukan_session"
SESSION_MAX_AGE     = 60 * 60 * 12   # 12 saat

def _check_password(plain: str) -> bool:
    return bcrypt.checkpw(plain.encode(), _PASSWORD_HASH)

def _make_token() -> str:
    return _signer.dumps("authenticated")

def _verify_token(token: str) -> bool:
    try:
        _signer.loads(token, max_age=SESSION_MAX_AGE)
        return True
    except (BadSignature, SignatureExpired):
        return False

def require_auth(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if not token or not _verify_token(token):
        raise HTTPException(status_code=307, headers={"Location": "/login"})

def ws_auth(token: str | None) -> bool:
    return bool(token and _verify_token(token))


# ── WebSocket ─────────────────────────────────────────────────────────────────

class ConnectionManager:
    def __init__(self):
        self._clients: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._clients.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self._clients:
            self._clients.remove(ws)

    async def broadcast(self, data: dict):
        dead = []
        for ws in self._clients:
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.remove(ws)


manager = ConnectionManager()


# ── Settings helpers (erken tanımlanmalı — config endpoint kullanır) ──────────

def _load_settings() -> dict:
    if SETTINGS_FILE.exists():
        return json.loads(SETTINGS_FILE.read_text())
    return {}


TRAIN_STATUS_FILE = Path("/opt/mukan/logs/training_status.json")

async def _watch_training_status():
    """training_status.json değişince WS üzerinden anlık push yapar."""
    import asyncio
    last_mtime = 0
    while True:
        await asyncio.sleep(0.5)
        try:
            if not TRAIN_STATUS_FILE.exists():
                continue
            mtime = TRAIN_STATUS_FILE.stat().st_mtime
            if mtime == last_mtime:
                continue
            last_mtime = mtime
            data = json.loads(TRAIN_STATUS_FILE.read_text())
            await manager.broadcast({"type": "train_progress", **data})
        except Exception:
            pass

@app.on_event("startup")
async def startup():
    db.connect()
    import asyncio
    asyncio.create_task(_watch_training_status())


# ── Login ─────────────────────────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if token and _verify_token(token):
        return RedirectResponse("/", status_code=302)
    return templates.TemplateResponse("login.html", {"request": request, "error": None})

@app.post("/login", response_class=HTMLResponse)
async def login_submit(request: Request):
    form = await request.form()
    password = form.get("password", "")
    if _check_password(password):
        response = RedirectResponse("/", status_code=302)
        response.set_cookie(
            SESSION_COOKIE, _make_token(),
            max_age=SESSION_MAX_AGE, httponly=True,
            samesite="lax", secure=request.url.scheme == "https",
            domain=request.url.hostname,
        )
        return response
    return templates.TemplateResponse("login.html", {"request": request, "error": "Hatalı şifre"})

@app.post("/logout")
async def logout():
    response = RedirectResponse("/login", status_code=302)
    response.delete_cookie(SESSION_COOKIE)
    return response


# ── Pages ─────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index(request: Request, _=Depends(require_auth)):
    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "version": VERSION,
        "active_page": "dashboard",
    })


@app.get("/data", response_class=HTMLResponse)
async def data_page(request: Request, _=Depends(require_auth)):
    return templates.TemplateResponse("data.html", {
        "request": request,
        "version": VERSION,
        "active_page": "data",
    })


@app.get("/model", response_class=HTMLResponse)
async def model_page(request: Request, _=Depends(require_auth)):
    return templates.TemplateResponse("model.html", {
        "request": request,
        "version": VERSION,
        "active_page": "model",
    })


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, _=Depends(require_auth)):
    return templates.TemplateResponse("settings.html", {
        "request": request,
        "version": VERSION,
        "active_page": "settings",
    })


# ── API: Config (timeframes + watchlist — her sayfanın ortak kaynağı) ────────

@app.get("/api/config")
async def get_config(_=Depends(require_auth)):
    from src.data.fetcher import TIMEFRAMES
    settings = _load_settings()
    return {
        "timeframes": TIMEFRAMES,
        "watchlist":  settings.get("watchlist", ["BTC", "ETH", "SOL"]),
    }


# ── API: Status ───────────────────────────────────────────────────────────────

@app.get("/api/status")
async def status(_=Depends(require_auth)):
    # Backfill: PID dosyasından gerçek durum
    last_symbol = ""
    log_path = Path("/opt/mukan/logs/backfill.log")
    if log_path.exists():
        try:
            import subprocess
            tail = subprocess.check_output(["tail", "-50", str(log_path)], text=True)
            for line in reversed(tail.splitlines()):
                if "Backfill:" in line:
                    last_symbol = line.split("Backfill:")[-1].strip()
                    break
        except Exception:
            pass

    # CSV istatistikleri
    from src.data.fetcher import CSV_DIR
    csv_files    = list(CSV_DIR.glob("**/*.csv"))
    symbol_count = len(set(f.stem for f in csv_files))
    candle_count = sum(
        max(0, f.stat().st_size // 60)
        for f in csv_files
    )

    with db.engine.connect() as conn:
        trade_count = conn.execute(text("SELECT COUNT(*) FROM trades")).scalar() or 0

    settings = _load_settings()
    return {
        "backfill": {
            "symbols_done": symbol_count,
            "last_symbol":  last_symbol,
            "running":      _backfill_running(),
        },
        "db":       {"candles": candle_count, "symbols": symbol_count, "trades": trade_count},
        "bot_mode": settings.get("mode", "idle"),
        "timestamp": datetime.utcnow().isoformat(),
    }



# ── API: Trades ───────────────────────────────────────────────────────────────

@app.get("/api/trades")
async def trades(limit: int = 500, mode: str = "", side: str = "", _=Depends(require_auth)):
    where = "WHERE 1=1"
    params: dict = {"l": limit}
    if mode: where += " AND mode=:mode"; params["mode"] = mode
    if side: where += " AND side=:side"; params["side"] = side

    with db.engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT mode, symbol, side, entry_price, exit_price, quantity, "
            f"pnl_usdt, pnl_pct, entry_time, exit_time, exit_reason, ai_confidence "
            f"FROM trades {where} ORDER BY created_at DESC LIMIT :l"
        ), params).fetchall()

    return {"trades": [
        {
            "mode": r[0], "symbol": r[1], "side": r[2],
            "entry_price": r[3], "exit_price": r[4], "quantity": r[5],
            "pnl_usdt": r[6], "pnl_pct": r[7],
            "entry_time":  r[8].isoformat() if r[8] else None,
            "exit_time":   r[9].isoformat() if r[9] else None,
            "exit_reason": r[10], "confidence": r[11],
        }
        for r in rows
    ]}


# ── API: Open positions ───────────────────────────────────────────────────────

@app.get("/api/positions/open")
async def open_positions(_=Depends(require_auth)):
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT symbol, side, entry_price, quantity, pnl_usdt, entry_time, ai_confidence "
                "FROM trades WHERE exit_time IS NULL ORDER BY entry_time DESC"
            )).fetchall()
        return {"positions": [
            {
                "symbol": r[0], "side": r[1], "entry_price": r[2],
                "quantity": r[3], "unrealized_pnl": r[4],
                "entry_time": r[5].isoformat() if r[5] else None,
                "confidence": r[6],
            }
            for r in rows
        ]}
    except Exception as e:
        return {"positions": [], "error": str(e)}


# ── API: PnL ──────────────────────────────────────────────────────────────────

@app.get("/api/pnl/daily")
async def pnl_daily(days: int = 30, _=Depends(require_auth)):
    since = datetime.utcnow() - timedelta(days=days)
    with db.engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT DATE(exit_time) as day, SUM(pnl_usdt) as pnl, COUNT(*) as trades "
            "FROM trades WHERE exit_time >= :since AND pnl_usdt IS NOT NULL "
            "GROUP BY day ORDER BY day"
        ), {"since": since}).fetchall()
    return {"daily": [{"day": str(r[0]), "pnl": round(r[1], 2), "trades": r[2]} for r in rows]}


@app.get("/api/pnl/stats")
async def pnl_stats(_=Depends(require_auth)):
    with db.engine.connect() as conn:
        row = conn.execute(text(
            "SELECT COUNT(*) as total, "
            "SUM(CASE WHEN pnl_usdt > 0 THEN 1 ELSE 0 END) as wins, "
            "SUM(CASE WHEN pnl_usdt <= 0 THEN 1 ELSE 0 END) as losses, "
            "SUM(pnl_usdt) as total_pnl, "
            "AVG(CASE WHEN pnl_usdt > 0 THEN pnl_usdt END) as avg_win, "
            "AVG(CASE WHEN pnl_usdt <= 0 THEN pnl_usdt END) as avg_loss, "
            "MAX(pnl_usdt) as best_trade, "
            "MIN(pnl_usdt) as worst_trade "
            "FROM trades WHERE exit_time IS NOT NULL"
        )).fetchone()
    total = row[0] or 0
    wins  = row[1] or 0
    return {
        "total_trades": total,
        "wins":         wins,
        "losses":       row[2] or 0,
        "win_rate":     wins / total if total else 0,
        "total_pnl":    round(row[3] or 0, 2),
        "avg_win":      round(row[4] or 0, 2),
        "avg_loss":     round(row[5] or 0, 2),
        "best_trade":   round(row[6] or 0, 2),
        "worst_trade":  round(row[7] or 0, 2),
        "profit_factor": abs(row[4] / row[5]) if row[5] and row[5] != 0 else None,
    }


# ── API: Model ────────────────────────────────────────────────────────────────

TRAINING_PID_FILE = Path("/opt/mukan/logs/training.pid")

def _training_running() -> bool:
    if not TRAINING_PID_FILE.exists():
        return False
    try:
        pid = int(TRAINING_PID_FILE.read_text().strip())
        return Path(f"/proc/{pid}").exists()
    except Exception:
        return False

@app.get("/api/model/status")
async def model_status(_=Depends(require_auth)):
    model_dir = Path("/opt/mukan/data/models")
    best_exists = (model_dir / "best" / "best_model.zip").exists()

    # Anlık adımı log'dan parse et (ProgressCallback her 10K'da yazar)
    log_path = Path("/opt/mukan/logs/training.log")
    log_lines = []
    current_steps = 0
    total_steps   = 0
    last_reward   = None
    training      = _training_running()

    if log_path.exists():
        lines = log_path.read_text(errors="replace").splitlines()
        # UserWarning / warnings.warn satırlarını filtrele
        lines = [l for l in lines if not (
            "UserWarning" in l or "warnings.warn" in l or l.strip().startswith("warnings.")
        )]
        log_lines = lines[-50:]
        for line in reversed(lines):
            # "Eğitim: 10,000 adım | Ödül ort: 0.0012"
            if "adım | Ödül" in line:
                m = re.search(r"Eğitim:\s*([\d,]+)\s*adım.*Ödül ort:\s*([-\d.]+)", line)
                if m:
                    current_steps = int(m.group(1).replace(",", ""))
                    last_reward   = float(m.group(2))
                break
            # "Eğitim başlıyor: 100,000 adım"
            if not total_steps and "Eğitim başlıyor:" in line:
                m2 = re.search(r"Eğitim başlıyor:\s*([\d,]+)\s*adım", line)
                if m2:
                    total_steps = int(m2.group(1).replace(",", ""))

    # Checkpoint'ten en yüksek adımı da kontrol et (eğitim bitmişse)
    checkpoint_steps = 0
    checkpoint_dir = model_dir / "checkpoints"
    if checkpoint_dir.exists():
        zips = list(checkpoint_dir.glob("*.zip"))
        if zips:
            try:
                checkpoint_steps = max(int(f.stem.split("_steps")[0].split("_")[-1]) for f in zips)
            except Exception:
                pass

    steps = current_steps or checkpoint_steps

    if training:
        status = "eğitiliyor"
    elif best_exists or checkpoint_steps > 0:
        status = "hazır"
    else:
        status = "eğitilmedi"

    bt_path = Path("/opt/mukan/data/last_backtest.json")
    last_backtest = json.loads(bt_path.read_text()) if bt_path.exists() else None

    return {
        "status":        status,
        "training":      training,
        "steps":         steps,
        "total_steps":   total_steps,
        "last_reward":   last_reward,
        "last_backtest": last_backtest,
        "log":           log_lines,
    }


@app.post("/api/model/train")
async def start_training(body: dict, _=Depends(require_auth)):
    symbols            = body.get("symbols", ["BTC/USDT"])
    timeframe          = body.get("timeframe", "1h")
    model_type         = body.get("model_type", "general")
    features           = body.get("features", [])
    timesteps          = int(body.get("timesteps", 2_000_000))
    start_date         = body.get("start_date") or None
    end_date           = body.get("end_date") or None
    continue_training  = bool(body.get("continue_training", False))

    import subprocess, textwrap

    train_script = textwrap.dedent(f"""\
        import asyncio, pathlib
        from dotenv import load_dotenv
        load_dotenv('/opt/mukan/.env')
        from src.modes.training import run_training
        asyncio.run(run_training(
            symbols={symbols!r},
            timeframe={timeframe!r},
            model_type={model_type!r},
            feature_set={features!r},
            total_timesteps={timesteps},
            start_date={start_date!r},
            end_date={end_date!r},
            continue_training={continue_training!r},
        ))
        pathlib.Path('/opt/mukan/logs/training.pid').unlink(missing_ok=True)
    """)

    train_script_path = Path("/opt/mukan/logs/_train_run.py")
    train_script_path.parent.mkdir(parents=True, exist_ok=True)
    train_script_path.write_text(train_script)

    proc = subprocess.Popen(
        ["bash", "-c",
         f"cd /opt/mukan && source venv/bin/activate && "
         f"PYTHONPATH=/opt/mukan python {train_script_path} 2>&1 | tee logs/training.log"],
        start_new_session=True,
    )
    TRAINING_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    TRAINING_PID_FILE.write_text(str(proc.pid))
    return {"status": "started", "symbols": symbols, "timeframe": timeframe, "model_type": model_type}


@app.post("/api/model/backtest")
async def run_backtest(body: dict, _=Depends(require_auth)):
    symbol = body.get("symbol", "BTC/USDT")
    import subprocess
    subprocess.Popen(
        ["bash", "-c",
         f"cd /opt/mukan && source venv/bin/activate && "
         f"python -c \""
         f"import asyncio, json; "
         f"from dotenv import load_dotenv; load_dotenv('/opt/mukan/.env'); "
         f"from src.data.database import db; db.connect(); "
         f"from src.modes.testing import run_backtest; "
         f"r = asyncio.run(run_backtest('{symbol}')); "
         f"open('/opt/mukan/data/last_backtest.json','w').write(json.dumps(r))"
         f"\" 2>&1 | tee logs/backtest.log"],
        start_new_session=True,
    )
    return {"status": "started", "symbol": symbol}


# ── API: Model list / delete ─────────────────────────────────────────────────

@app.get("/api/model/list")
async def model_list(_=Depends(require_auth)):
    models_dir = Path("/opt/mukan/data/models")
    result = []
    for zip_file in sorted(models_dir.glob("*.zip")):
        name      = zip_file.stem
        size_mb   = round(zip_file.stat().st_size / 1_048_576, 1)
        meta_path = models_dir / f"{name}_meta.json"
        meta      = json.loads(meta_path.read_text()) if meta_path.exists() else {}
        result.append({
            "name":         name,
            "size_mb":      size_mb,
            "symbol":       meta.get("symbol", "—"),
            "timeframe":    meta.get("timeframe", "—"),
            "model_type":   meta.get("model_type", "—"),
            "data_range":   meta.get("data_range", "—"),
            "rows":         meta.get("rows", "—"),
            "total_steps":  meta.get("total_steps", "—"),
            "saved_at":     meta.get("saved_at", "—"),
        })
    return {"models": result}


@app.post("/api/model/delete")
async def model_delete(body: dict, _=Depends(require_auth)):
    name = body.get("name", "").strip()
    if not name or "/" in name or ".." in name:
        return JSONResponse({"error": "Geçersiz model adı"}, status_code=400)
    models_dir = Path("/opt/mukan/data/models")
    deleted = []
    for suffix in [".zip", "_vecnorm.pkl", "_meta.json"]:
        p = models_dir / f"{name}{suffix}"
        if p.exists():
            p.unlink()
            deleted.append(p.name)
    if not deleted:
        return JSONResponse({"error": "Model bulunamadı"}, status_code=404)
    return {"deleted": deleted}


# ── API: Data management ──────────────────────────────────────────────────────

@app.get("/api/data/summary")
async def data_summary(_=Depends(require_auth)):
    """Her TF × sembol için CSV istatistiği döner."""
    from src.data.fetcher import CSV_DIR, TIMEFRAMES
    result = {}
    total_rows = 0
    total_files = 0

    for tf in TIMEFRAMES:
        tf_dir = CSV_DIR / tf
        if not tf_dir.exists():
            continue
        for csv_file in sorted(tf_dir.glob("*.csv")):
            symbol = csv_file.stem.replace("-", "/")
            try:
                df = pd.read_csv(csv_file, usecols=["open_time"], parse_dates=["open_time"])
                row_count = len(df)
                first = str(df["open_time"].min())[:10] if row_count else None
                last  = str(df["open_time"].max())[:10] if row_count else None
                size_kb = round(csv_file.stat().st_size / 1024, 1)
            except Exception:
                row_count, first, last, size_kb = 0, None, None, 0

            if symbol not in result:
                result[symbol] = {}
            result[symbol][tf] = {
                "rows":    row_count,
                "first":   first,
                "last":    last,
                "size_kb": size_kb,
            }
            total_rows  += row_count
            total_files += 1

    return {
        "symbols":     result,
        "total_files": total_files,
        "total_rows":  total_rows,
        "timeframes":  TIMEFRAMES,
    }


BACKFILL_PID_FILE = Path("/opt/mukan/logs/backfill.pid")


def _backfill_running() -> bool:
    if not BACKFILL_PID_FILE.exists():
        return False
    try:
        pid = int(BACKFILL_PID_FILE.read_text().strip())
        Path(f"/proc/{pid}").stat()   # process yaşıyor mu?
        return True
    except (ValueError, FileNotFoundError, OSError):
        BACKFILL_PID_FILE.unlink(missing_ok=True)
        return False


@app.post("/api/data/backfill")
async def start_backfill(body: dict, _=Depends(require_auth)):
    if _backfill_running():
        return {"status": "already_running"}

    symbols    = body.get("symbols", [])
    timeframes = body.get("timeframes", [])
    days_raw   = body.get("days", None)
    days       = int(days_raw) if days_raw is not None else None  # None = en başından al

    import subprocess, tempfile, textwrap

    script = textwrap.dedent(f"""\
        import asyncio, pathlib
        from dotenv import load_dotenv
        load_dotenv('/opt/mukan/.env')
        from src.data.fetcher import backfill_all, fetch_all_usdt_symbols, make_exchange

        async def _run():
            syms = {repr(symbols)}
            if not syms:
                ex = make_exchange()
                syms = await fetch_all_usdt_symbols(ex)
                await ex.close()
            tfs  = {repr(timeframes) if timeframes else 'None'}
            days = {repr(days)}
            await backfill_all(syms, timeframes=tfs or None, days=days)
            pathlib.Path('/opt/mukan/logs/backfill.pid').unlink(missing_ok=True)

        asyncio.run(_run())
    """)

    script_path = Path("/opt/mukan/logs/_backfill_run.py")
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(script)

    proc = subprocess.Popen(
        ["bash", "-c",
         f"cd /opt/mukan && source venv/bin/activate && "
         f"PYTHONPATH=/opt/mukan python {script_path} 2>&1 | tee logs/backfill.log"],
        start_new_session=True,
    )
    BACKFILL_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    BACKFILL_PID_FILE.write_text(str(proc.pid))
    return {"status": "started", "pid": proc.pid, "symbols": symbols or "all", "days": days}


@app.post("/api/data/backfill/stop")
async def stop_backfill(_=Depends(require_auth)):
    if not BACKFILL_PID_FILE.exists():
        return {"status": "not_running"}
    try:
        pid = int(BACKFILL_PID_FILE.read_text().strip())
        import signal, os
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except Exception:
        pass
    BACKFILL_PID_FILE.unlink(missing_ok=True)
    return {"status": "stopped"}


@app.post("/api/data/symbol/delete")
async def delete_symbol_data(body: dict, _=Depends(require_auth)):
    from src.data.fetcher import CSV_DIR, TIMEFRAMES
    symbol    = body.get("symbol", "")
    timeframe = body.get("timeframe", "")
    slug = symbol.replace("/", "-")
    deleted = []
    tfs = [timeframe] if timeframe else TIMEFRAMES
    for tf in tfs:
        p = CSV_DIR / tf / f"{slug}.csv"
        if p.exists():
            p.unlink()
            deleted.append(f"{tf}/{slug}.csv")
    return {"deleted": deleted}


@app.get("/api/data/backfill/log")
async def backfill_log(_=Depends(require_auth)):
    log_path = Path("/opt/mukan/logs/backfill.log")
    if not log_path.exists():
        return {"lines": [], "running": False}
    lines = log_path.read_text(errors="replace").splitlines()[-100:]
    running = _backfill_running()
    return {"lines": lines, "running": running}


# ── API: Settings ─────────────────────────────────────────────────────────────

@app.get("/api/settings")
async def get_settings(_=Depends(require_auth)):
    return _load_settings()


@app.post("/api/settings")
async def save_settings(body: dict, _=Depends(require_auth)):
    existing = _load_settings()
    existing.update(body)
    SETTINGS_FILE.write_text(json.dumps(existing, indent=2))
    return {"status": "ok"}


# ── API: Bot control ──────────────────────────────────────────────────────────

@app.post("/api/bot/emergency-stop")
async def emergency_stop(_=Depends(require_auth)):
    settings = _load_settings()
    settings["mode"] = "idle"
    settings["emergency_stop"] = True
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2))
    logger.warning("ACİL DURDURMA — dashboard üzerinden tetiklendi")
    return {"status": "stopped"}


# ── API: Telegram ─────────────────────────────────────────────────────────────

@app.post("/api/telegram/test")
async def telegram_test(_=Depends(require_auth)):
    try:
        from src.monitoring.telegram import notifier
        await notifier.setup()
        notifier.notify("Mukan dashboard test mesajı ✓")
        return {"status": "sent"}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    # Cookie üzerinden token al
    token = ws.cookies.get(SESSION_COOKIE)
    if not ws_auth(token):
        await ws.close(code=4401)
        return
    await manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(ws)

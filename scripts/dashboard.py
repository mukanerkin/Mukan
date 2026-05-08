"""
Dashboard başlatıcı.
Kullanım: python scripts/dashboard.py [--host 127.0.0.1] [--port 8765]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import uvicorn
import click


@click.command()
@click.option("--host", default="127.0.0.1")
@click.option("--port", default=8765)
@click.option("--reload", is_flag=True)
def main(host, port, reload):
    uvicorn.run(
        "src.dashboard.app:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()

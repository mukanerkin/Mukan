import os
from contextlib import contextmanager
from datetime import datetime

from loguru import logger
from sqlalchemy import (
    Boolean, Column, DateTime, Float, BigInteger,
    String, Text, create_engine, text
)
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class Trade(Base):
    __tablename__ = "trades"

    id               = Column(BigInteger, primary_key=True, autoincrement=True)
    mode             = Column(String(20), nullable=False)
    symbol           = Column(String(20), nullable=False)
    side             = Column(String(10), nullable=False)
    order_type       = Column(String(20))
    entry_price      = Column(Float)
    exit_price       = Column(Float)
    quantity         = Column(Float)
    pnl_usdt         = Column(Float)
    pnl_pct          = Column(Float)
    fee_usdt         = Column(Float)
    tp_price         = Column(Float)
    sl_price         = Column(Float)
    entry_time       = Column(DateTime)
    exit_time        = Column(DateTime)
    exit_reason      = Column(String(50))
    binance_order_id = Column(String(50))
    ai_confidence    = Column(Float)
    created_at       = Column(DateTime, default=datetime.utcnow)


class DatabaseManager:
    def __init__(self):
        self.engine  = None
        self.Session = None

    def connect(self):
        url = (
            f"postgresql+psycopg2://"
            f"{os.getenv('DB_USER', 'mukan')}:{os.getenv('DB_PASSWORD')}@"
            f"{os.getenv('DB_HOST', 'localhost')}:{os.getenv('DB_PORT', '5432')}/"
            f"{os.getenv('DB_NAME', 'mukan')}"
        )
        self.engine  = create_engine(url, pool_size=5, max_overflow=10, pool_pre_ping=True)
        self.Session = sessionmaker(bind=self.engine)
        logger.info("Veritabanı bağlantısı kuruldu")

    def create_tables(self):
        Base.metadata.create_all(self.engine)
        logger.info("Tablolar oluşturuldu (trades)")

    @contextmanager
    def session(self):
        s = self.Session()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()


db = DatabaseManager()

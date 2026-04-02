"""Database models and async engine setup using SQLAlchemy 2.0."""

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Enum,
    Integer,
    String,
    Text,
    Date,
    func,
)
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase

from config import get_settings

settings = get_settings()

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_size=20,
    max_overflow=10,
    pool_pre_ping=True,
)

async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class UserStatus(str, enum.Enum):
    NEW = "NEW"
    AWAITING_NAME = "AWAITING_NAME"
    AWAITING_PINCODE = "AWAITING_PINCODE"
    REGISTERED = "REGISTERED"
    UNSUBSCRIBED = "UNSUBSCRIBED"


class DeliveryStatus(str, enum.Enum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    RETRYING = "RETRYING"


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    chat_id = Column(BigInteger, primary_key=True, index=True)
    name = Column(String(255), nullable=True)
    pincode = Column(String(10), nullable=True)
    city = Column(String(255), nullable=True)
    state = Column(String(255), nullable=True)
    status = Column(
        Enum(UserStatus, name="user_status"),
        default=UserStatus.NEW,
        nullable=False,
    )
    language = Column(String(10), default="hi", nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    last_delivered = Column(DateTime(timezone=True), nullable=True)


class DeliveryLog(Base):
    __tablename__ = "delivery_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    chat_id = Column(BigInteger, nullable=False, index=True)
    city = Column(String(255), nullable=True)
    delivered_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    status = Column(
        Enum(DeliveryStatus, name="delivery_status"),
        nullable=False,
    )
    error = Column(Text, nullable=True)


class CityCache(Base):
    __tablename__ = "city_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    city = Column(String(255), nullable=False, index=True)
    state = Column(String(255), nullable=True)
    script = Column(Text, nullable=True)
    audio_path = Column(String(512), nullable=True)
    cache_date = Column(Date, nullable=False, index=True)
    generated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


# ---------------------------------------------------------------------------
# DB lifecycle helpers
# ---------------------------------------------------------------------------

async def init_db() -> None:
    """Create all tables if they don't exist."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def close_db() -> None:
    """Dispose the engine connection pool."""
    await engine.dispose()

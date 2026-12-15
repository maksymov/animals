import os
from sqlalchemy import String, Integer, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

class Base(DeclarativeBase):
    pass

class PlayerProfile(Base):
    __tablename__ = "player_profiles"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    animal: Mapped[str] = mapped_column(String(32), default="fox")
    score: Mapped[int] = mapped_column(Integer, default=0)

url = os.getenv("DATABASE_URL")
engine = create_async_engine(url, pool_pre_ping=True) if url else None
sessions = async_sessionmaker(engine, expire_on_commit=False) if engine else None

async def check_database():
    if engine is None:
        return "not_configured"
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
        await connection.execute(text("SELECT id FROM player_profiles LIMIT 1"))
    return "ok"

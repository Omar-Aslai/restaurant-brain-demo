"""Database connection. Reads DATABASE_URL from the environment (or a local .env file)."""
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

load_dotenv()


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set. Copy .env.example to .env and fill it in.")
    # Hosted Postgres gives postgresql://...; SQLAlchemy needs to be told to use the psycopg 3 driver.
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    elif url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    return url


# pool_timeout: a caller waits at most 10 s for a free connection instead of the default 30 s
# (the brain gives each query 3 s; a stuck wait would otherwise hold a worker thread longer).
engine = create_engine(database_url(), pool_pre_ping=True, pool_timeout=10)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

# Pomoc AI przy przygotowaniu konfiguracji testów
import os
from pathlib import Path
import psycopg
import pytest


# testy działają na osobnej bazie, żeby nie zmieniać danych aplikacji
os.environ["DB_NAME"] = "wizyty_test"
import main
from main import redis_client
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

INIT_SQL = (Path(__file__).resolve().parents[2] / "db" / "init.sql").read_text(encoding="utf-8")

def polacz(baza):
    return psycopg.connect(
        host=main.DB_HOST, port=main.DB_PORT, dbname=baza,
        user=main.DB_USER, password=main.DB_PASSWORD, autocommit=True,
    )


@pytest.fixture(scope="session", autouse=True)
def baza_testowa():
    # świeża baza testowa ze schematem z init.sql
    with polacz("postgres") as conn:
        conn.execute("DROP DATABASE IF EXISTS wizyty_test WITH (FORCE)")
        conn.execute("CREATE DATABASE wizyty_test")
    with polacz("wizyty_test") as conn:
        conn.execute(INIT_SQL)
    yield
    # po wszystkich testach baza testowa jest usuwana
    with polacz("postgres") as conn:
        conn.execute("DROP DATABASE IF EXISTS wizyty_test WITH (FORCE)")


@pytest.fixture(autouse=True)
def dane_startowe():
    # przed każdym testem: dane startowe od nowa, id znowu od 1
    with polacz("wizyty_test") as conn:
        conn.execute("TRUNCATE historia_wizyt, wizyty, lekarze RESTART IDENTITY")
        conn.execute(INIT_SQL)
    try:
        redis_client.flushdb()
    except RedisError:
        pass


@pytest.fixture
def db():
    # bezpośredni dostęp do bazy testowej, np. żeby dezaktywować lekarza
    with polacz("wizyty_test") as conn:
        yield conn


@pytest.fixture
def client():
    return TestClient(main.app)
import os
import json
from typing import Optional
from fastapi import FastAPI, HTTPException, status, Query, Response
from pydantic import BaseModel, Field
import psycopg
from psycopg.rows import dict_row
from datetime import time
from psycopg import errors
from psycopg.types.json import Jsonb
from redis import Redis, RedisError

# Pomoc AI przy przejściu na postgreSQL z redis
DB_HOST = os.getenv("DB_HOST", "db")
DB_PORT = int(os.getenv("DB_PORT", 5432))
DB_NAME = os.getenv("DB_NAME", "wizyty")
DB_USER = os.getenv("DB_USER", "wizyty")
DB_PASSWORD = os.getenv("DB_PASSWORD", "wizyty")

app = FastAPI(title="Panel umawiania wizyt API")

raw_redis_port = os.getenv("REDIS_PORT", "6379")
redis_port = int(raw_redis_port.rsplit(":", 1)[-1])

redis_client = Redis(
    host=os.getenv("REDIS_HOST", "redis"),
    port=redis_port,
    decode_responses=True,
)


def polacz():
    # Nowe polaczenie przy kazdym zapytaniu (mala skala, wiec wystaarcza)
    # dict_row sprawia ze wiersze wracaja jako slowniki, wiec fastAPI od razu zamienia je na json
    return psycopg.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD,
        row_factory=dict_row,
        connect_timeout=3,
    )


class AppointmentCreate(BaseModel):
    lekarz_id: int = Field(..., gt=0, description="ID lekarza z tabeli lekarze")
    godzina: str = Field(..., pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$", description="Format HH:MM")
    dostepna: bool = True


class AppointmentUpdate(BaseModel):
    lekarz_id: Optional[int] = Field(None, gt=0)
    godzina: Optional[str] = Field(None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    dostepna: Optional[bool] = None


# Pomoc AI przy dodaniu tabeli lekarze i JOIN-a
# Wizyta razem z danymi lekarza; pole "lekarz" zostaje, żeby frontend dalej je wyświetlał
WIZYTA_SELECT = """
    SELECT w.id,
           w.lekarz_id,
           l.imie || ' ' || l.nazwisko AS lekarz,
           l.specjalizacja,
           l.gabinet,
           w.godzina,
           w.dostepna
    FROM wizyty w
    JOIN lekarze l ON l.id = w.lekarz_id
"""

def klucz_wizyt(tylko_dostepne: bool) -> str:
    return f"appointments:tylko_dostepne={tylko_dostepne}"

def wyczysc_cache_wizyt() -> None:
    try:
        redis_client.delete(klucz_wizyt(True), klucz_wizyt(False))
    except RedisError:
        pass

def zapisz_historie(conn, wizyta_id: int, operacja: str, autor: str, przed=None, po=None):
    # wpis w tej samej transakcji co zmiana wizyty
    conn.execute(
        "INSERT INTO historia_wizyt (wizyta_id, operacja, autor, dane_przed, dane_po) "
        "VALUES (%s, %s, %s, %s, %s)",
        (wizyta_id, operacja, autor, Jsonb(przed) if przed else None, Jsonb(po) if po else None),
    )


def sprawdz_lekarza(conn, lekarz_id: int, godzina: str):
    # lekarz musi istnieć, być aktywny, a godzina mieścić się w godzinach pracy
    lekarz = conn.execute(
        "SELECT godzina_od, godzina_do, aktywny FROM lekarze WHERE id = %s",
        (lekarz_id,),
    ).fetchone()
    if lekarz is None or not lekarz["aktywny"]:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lekarz o ID {lekarz_id} nie istnieje.",
        )
    if not (lekarz["godzina_od"] <= time.fromisoformat(godzina) < lekarz["godzina_do"]):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Lekarz przyjmuje w godzinach "
                   f"{lekarz['godzina_od']:%H:%M}-{lekarz['godzina_do']:%H:%M}.",
        )

@app.get("/health", status_code=status.HTTP_200_OK)
def health_check():
    try:
        with polacz() as conn:
            conn.execute("SELECT 1")
        return {"status": "healthy", "database": "connected"}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Baza danych niedostępna: {e}",
        )


@app.get("/appointments")
def get_all_appointments(response: Response, tylko_dostepne: bool = Query(False)):
    cache_key = klucz_wizyt(tylko_dostepne)

    try:
        cached = redis_client.get(cache_key)
        if cached is not None:
            response.headers["X-Cache"] = "HIT"
            return json.loads(cached)
    except RedisError:
        pass

    sql = WIZYTA_SELECT
    if tylko_dostepne:
        sql += " WHERE w.dostepna = TRUE"
    sql += " ORDER BY w.id"

    with polacz() as conn:
        wynik = conn.execute(sql).fetchall()

    try:
        redis_client.setex(cache_key, 60, json.dumps(wynik))  # cache na 60 sekund
    except RedisError:
        pass

    response.headers["X-Cache"] = "MISS"
    return wynik


@app.get("/appointments/{appointment_id}")
def get_appointment(appointment_id: int):
    with polacz() as conn:
        wizyta = conn.execute(WIZYTA_SELECT + " WHERE w.id = %s", (appointment_id,)).fetchone()

    if wizyta is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Wizyta o ID {appointment_id} nie istnieje.",
        )
    return wizyta


# Pomoc AI w przerobieniu POSTa po zmianie działania bazy
@app.post("/appointments", status_code=status.HTTP_201_CREATED)
def create_appointment(payload: AppointmentCreate, autor: str = Query(..., min_length=1, max_length=80)):
    with polacz() as conn:
        sprawdz_lekarza(conn, payload.lekarz_id, payload.godzina)
        try:
            nowa = conn.execute(
                "INSERT INTO wizyty (lekarz_id, godzina, dostepna) VALUES (%s, %s, %s) RETURNING *",
                (payload.lekarz_id, payload.godzina, payload.dostepna),
            ).fetchone()
        except errors.UniqueViolation:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Lekarz ma już wizytę o godzinie {payload.godzina}.",
            )
        zapisz_historie(conn, nowa["id"], "DODANIE", autor, po=nowa)
        wynik = conn.execute(WIZYTA_SELECT + " WHERE w.id = %s", (nowa["id"],)).fetchone()

    wyczysc_cache_wizyt()
    return wynik


@app.delete("/appointments/{appointment_id}", status_code=status.HTTP_200_OK)
def delete_appointment(appointment_id: int, autor: str = Query(..., min_length=1, max_length=80)):
    with polacz() as conn:
        usunieta = conn.execute(
            "DELETE FROM wizyty WHERE id = %s RETURNING *",
            (appointment_id,),
        ).fetchone()
        if usunieta is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Wizyta o ID {appointment_id} nie istnieje.",
            )
        zapisz_historie(conn, appointment_id, "USUNIECIE", autor, przed=usunieta)

    wyczysc_cache_wizyt()
    return {"message": f"Wizyta o ID {appointment_id} została usunięta."}


@app.get("/doctors")
def get_all_doctors(response: Response, tylko_aktywni: bool = Query(True)):
    cache_key = f"doctors:tylko_aktywni={tylko_aktywni}"

    try:
        cached = redis_client.get(cache_key)
        if cached is not None:
            response.headers["X-Cache"] = "HIT"
            return json.loads(cached)
    except RedisError:
        pass

    # to_char, żeby godziny w JSON-ie miały format "08:00", a nie "08:00:00"
    sql = """
        SELECT id, imie, nazwisko, specjalizacja,
               to_char(godzina_od, 'HH24:MI') AS godzina_od,
               to_char(godzina_do, 'HH24:MI') AS godzina_do,
               gabinet, aktywny
        FROM lekarze
    """
    if tylko_aktywni:
        sql += " WHERE aktywny = TRUE"
    sql += " ORDER BY nazwisko, imie"

    with polacz() as conn:
        wynik = conn.execute(sql).fetchall()

    try:
        redis_client.setex(cache_key, 60, json.dumps(wynik))
    except RedisError:
        pass

    response.headers["X-Cache"] = "MISS"
    return wynik


@app.get("/doctors/{doctor_id}")
def get_doctor(doctor_id: int):
    with polacz() as conn:
        lekarz = conn.execute(
            """
            SELECT id, imie, nazwisko, specjalizacja,
                   to_char(godzina_od, 'HH24:MI') AS godzina_od,
                   to_char(godzina_do, 'HH24:MI') AS godzina_do,
                   gabinet, aktywny
            FROM lekarze WHERE id = %s
            """,
            (doctor_id,),
        ).fetchone()

    if lekarz is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lekarz o ID {doctor_id} nie istnieje.",
        )
    return lekarz


# Przygotowane przy pomocy AI
@app.patch("/appointments/{appointment_id}")
def update_appointment(appointment_id: int, payload: AppointmentUpdate,
                       autor: str = Query(..., min_length=1, max_length=80)):
    if payload.lekarz_id is None and payload.godzina is None and payload.dostepna is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Nie podano żadnych pól do zmiany.",
        )

    with polacz() as conn:
        przed = conn.execute("SELECT * FROM wizyty WHERE id = %s", (appointment_id,)).fetchone()
        if przed is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Wizyta o ID {appointment_id} nie istnieje.",
            )

        # pola, których nie wysłano, zostają takie jak były
        lekarz_id = payload.lekarz_id if payload.lekarz_id is not None else przed["lekarz_id"]
        godzina = payload.godzina if payload.godzina is not None else przed["godzina"]
        dostepna = payload.dostepna if payload.dostepna is not None else przed["dostepna"]

        sprawdz_lekarza(conn, lekarz_id, godzina)

        try:
            po = conn.execute(
                "UPDATE wizyty SET lekarz_id = %s, godzina = %s, dostepna = %s WHERE id = %s RETURNING *",
                (lekarz_id, godzina, dostepna, appointment_id),
            ).fetchone()
        except errors.UniqueViolation:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Lekarz ma już wizytę o godzinie {godzina}.",
            )

        zapisz_historie(conn, appointment_id, "ZMIANA", autor, przed=przed, po=po)
        wynik = conn.execute(WIZYTA_SELECT + " WHERE w.id = %s", (appointment_id,)).fetchone()

    wyczysc_cache_wizyt()  # po zmianie wizyty trzeba wyczyścić cache
    return wynik

# Przygotowane przy pomocy AI
@app.get("/appointments/{appointment_id}/history")
def get_appointment_history(appointment_id: int):
    with polacz() as conn:
        wpisy = conn.execute(
            """
            SELECT id, wizyta_id, operacja, autor,
                   to_char(czas AT TIME ZONE 'Europe/Warsaw', 'YYYY-MM-DD HH24:MI:SS') AS czas,
                   dane_przed, dane_po
            FROM historia_wizyt
            WHERE wizyta_id = %s
            ORDER BY id
            """,
            (appointment_id,),
        ).fetchall()

    # wizyta której nigdy nie było
    if not wpisy:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Brak historii dla wizyty o ID {appointment_id}.",
        )
    return wpisy

#Pomoc AI przy napisaniu walidacji danych.
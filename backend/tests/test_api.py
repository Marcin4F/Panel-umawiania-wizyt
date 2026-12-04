# Pomoc AI przy napisaniu testów endpointów
import pytest
import main

AUTOR = {"autor": "Tester"}

# ---------- GET /health ----------

def test_health(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "healthy", "database": "connected"}

def test_health_baza_niedostepna(client, monkeypatch):
    # monkeypatch podmienia wartość tylko na czas tego testu
    monkeypatch.setattr(main, "DB_PORT", 1)
    assert client.get("/health").status_code == 503


# ---------- GET /appointments ----------

def test_lista_wizyt(client):
    res = client.get("/appointments")
    assert res.status_code == 200
    wizyty = res.json()
    assert [w["id"] for w in wizyty] == list(range(1, 12))  # 11 wizyt, posortowane po id
    assert wizyty[0] == {
        "id": 1, "lekarz_id": 1, "lekarz": "Jan Kowalski", "specjalizacja": "Internista",
        "gabinet": "101", "godzina": "08:00", "dostepna": False,
    }


def test_lista_tylko_dostepnych(client):
    wizyty = client.get("/appointments", params={"tylko_dostepne": True}).json()
    assert len(wizyty) == 7
    assert all(w["dostepna"] for w in wizyty)


def test_lista_zly_parametr(client):
    assert client.get("/appointments", params={"tylko_dostepne": "abc"}).status_code == 422


# ---------- GET /appointments/{id} ----------

def test_pobranie_wizyty(client):
    res = client.get("/appointments/4")
    assert res.status_code == 200
    assert res.json()["lekarz"] == "Anna Nowak"


def test_pobranie_nieistniejacej_wizyty(client):
    assert client.get("/appointments/999").status_code == 404


def test_pobranie_wizyty_zle_id(client):
    assert client.get("/appointments/abc").status_code == 422

# ---------- POST /appointments ----------

def test_dodanie_wizyty(client):
    res = client.post("/appointments", params=AUTOR, json={"lekarz_id": 2, "godzina": "12:00"})
    assert res.status_code == 201
    assert res.json() == {
        "id": 12, "lekarz_id": 2, "lekarz": "Anna Nowak", "specjalizacja": "Dermatolog",
        "gabinet": "204", "godzina": "12:00", "dostepna": True,  # dostepna domyślnie true
    }


@pytest.mark.parametrize("dane", [
    {"godzina": "12:00"},                  # brak lekarz_id
    {"lekarz_id": 2},                      # brak godziny
    {"lekarz_id": 0, "godzina": "12:00"},  # lekarz_id nie jest dodatnie
    {"lekarz_id": 2, "godzina": "25:99"},  # godzina spoza zakresu
    {"lekarz_id": 2, "godzina": "9:00"},   # zły format (brak zera)
])
def test_dodanie_zle_dane(client, dane):
    assert client.post("/appointments", params=AUTOR, json=dane).status_code == 422


def test_dodanie_poza_godzinami_pracy(client):
    res = client.post("/appointments", params=AUTOR, json={"lekarz_id": 2, "godzina": "09:00"})
    assert res.status_code == 422
    assert res.json()["detail"] == "Lekarz przyjmuje w godzinach 10:00-16:00."


def test_dodanie_nieistniejacy_lekarz(client):
    res = client.post("/appointments", params=AUTOR, json={"lekarz_id": 99, "godzina": "12:00"})
    assert res.status_code == 404


def test_dodanie_nieaktywny_lekarz(client, db):
    db.execute("UPDATE lekarze SET aktywny = FALSE WHERE id = 2")
    res = client.post("/appointments", params=AUTOR, json={"lekarz_id": 2, "godzina": "12:00"})
    assert res.status_code == 404


def test_dodanie_zajeta_godzina(client):
    res = client.post("/appointments", params=AUTOR, json={"lekarz_id": 1, "godzina": "08:00"})
    assert res.status_code == 409


@pytest.mark.parametrize("parametry", [{}, {"autor": ""}, {"autor": "a" * 81}])
def test_dodanie_zly_autor(client, parametry):
    # brak autora, pusty autor, autor dłuższy niż 80 znaków
    res = client.post("/appointments", params=parametry, json={"lekarz_id": 2, "godzina": "12:00"})
    assert res.status_code == 422


# ---------- PATCH /appointments/{id} ----------

def test_zmiana_wizyty(client):
    res = client.patch("/appointments/2", params=AUTOR, json={"godzina": "09:30"})
    assert res.status_code == 200
    assert res.json()["godzina"] == "09:30"
    assert res.json()["dostepna"] is True  # pole, którego nie wysłano, zostaje bez zmian


def test_zmiana_lekarza(client):
    res = client.patch("/appointments/2", params=AUTOR, json={"lekarz_id": 2, "godzina": "12:00"})
    assert res.status_code == 200
    assert res.json()["lekarz"] == "Anna Nowak"


def test_zmiana_nieistniejacej_wizyty(client):
    assert client.patch("/appointments/999", params=AUTOR, json={"dostepna": False}).status_code == 404


def test_zmiana_na_nieistniejacego_lekarza(client):
    assert client.patch("/appointments/2", params=AUTOR, json={"lekarz_id": 99}).status_code == 404


def test_zmiana_wizyty_nieaktywnego_lekarza(client, db):
    db.execute("UPDATE lekarze SET aktywny = FALSE WHERE id = 1")
    assert client.patch("/appointments/2", params=AUTOR, json={"dostepna": False}).status_code == 404


def test_zmiana_na_zajeta_godzine(client):
    # wizyta 1 jest u tego samego lekarza o 08:00
    assert client.patch("/appointments/2", params=AUTOR, json={"godzina": "08:00"}).status_code == 409


def test_zmiana_poza_godzinami_pracy(client):
    # lekarz 1 przyjmuje 08:00-14:00
    assert client.patch("/appointments/2", params=AUTOR, json={"godzina": "15:00"}).status_code == 422


@pytest.mark.parametrize("dane", [{}, {"godzina": "25:99"}, {"lekarz_id": 0}, {"dostepna": "abc"}])
def test_zmiana_zle_dane(client, dane):
    assert client.patch("/appointments/2", params=AUTOR, json=dane).status_code == 422


def test_zmiana_bez_autora(client):
    assert client.patch("/appointments/2", json={"dostepna": False}).status_code == 422


# ---------- DELETE /appointments/{id} ----------

def test_usuniecie_wizyty(client):
    res = client.delete("/appointments/2", params=AUTOR)
    assert res.status_code == 200
    assert client.get("/appointments/2").status_code == 404


def test_usuniecie_nieistniejacej_wizyty(client):
    assert client.delete("/appointments/999", params=AUTOR).status_code == 404


def test_usuniecie_zle_id(client):
    assert client.delete("/appointments/abc", params=AUTOR).status_code == 422


def test_usuniecie_bez_autora(client):
    assert client.delete("/appointments/2").status_code == 422


# ---------- GET /appointments/{id}/history (zmiana od klienta) ----------

def test_historia_danych_startowych(client):
    res = client.get("/appointments/1/history")
    assert res.status_code == 200
    [wpis] = res.json()  # dokładnie jeden wpis
    assert wpis["operacja"] == "DODANIE"
    assert wpis["autor"] == "system (dane startowe)"
    assert wpis["dane_przed"] is None
    assert wpis["dane_po"] == {"id": 1, "lekarz_id": 1, "godzina": "08:00", "dostepna": False}


def test_historia_dodanie_zmiana_usuniecie(client):
    # kto i kiedy dodał, zmienił i usunął rekord; polskie znaki w autorze
    nowa = client.post("/appointments", params={"autor": "Łucja Wiśniewska"},
                       json={"lekarz_id": 2, "godzina": "12:00"}).json()
    client.patch(f"/appointments/{nowa['id']}", params={"autor": "Piotr"}, json={"dostepna": False})
    client.delete(f"/appointments/{nowa['id']}", params={"autor": "Ewa"})

    res = client.get(f"/appointments/{nowa['id']}/history")
    assert res.status_code == 200  # historia zostaje po usunięciu wizyty
    wpisy = res.json()
    assert [(w["operacja"], w["autor"]) for w in wpisy] == [
        ("DODANIE", "Łucja Wiśniewska"), ("ZMIANA", "Piotr"), ("USUNIECIE", "Ewa"),
    ]
    assert wpisy[0]["dane_przed"] is None
    assert wpisy[1]["dane_przed"]["dostepna"] is True
    assert wpisy[1]["dane_po"]["dostepna"] is False
    assert wpisy[2]["dane_przed"]["dostepna"] is False
    assert wpisy[2]["dane_po"] is None
    assert all(w["czas"] for w in wpisy)


def test_nieudana_operacja_nie_zapisuje_historii(client):
    przed = client.get("/appointments/2/history").json()
    assert client.patch("/appointments/2", params=AUTOR, json={"godzina": "08:00"}).status_code == 409
    assert client.delete("/appointments/2").status_code == 422
    assert client.get("/appointments/2/history").json() == przed


def test_historia_nieistniejacej_wizyty(client):
    assert client.get("/appointments/999/history").status_code == 404


def test_historia_zle_id(client):
    assert client.get("/appointments/abc/history").status_code == 422


# ---------- GET /doctors ----------

def test_lista_lekarzy(client):
    res = client.get("/doctors")
    assert res.status_code == 200
    lekarze = res.json()
    assert [l["id"] for l in lekarze] == [5, 1, 2, 3, 4]  # Kamiński, Kowalski, Nowak, Wiśniewski, Wójcik
    assert lekarze[1]["godzina_od"] == "08:00"            # format HH:MM, nie HH:MM:SS


def test_lista_lekarzy_bez_nieaktywnych(client, db):
    db.execute("UPDATE lekarze SET aktywny = FALSE WHERE id = 3")
    assert 3 not in [l["id"] for l in client.get("/doctors").json()]
    assert 3 in [l["id"] for l in client.get("/doctors", params={"tylko_aktywni": False}).json()]


def test_lista_lekarzy_zly_parametr(client):
    assert client.get("/doctors", params={"tylko_aktywni": "abc"}).status_code == 422


# ---------- GET /doctors/{id} ----------

def test_pobranie_lekarza(client):
    res = client.get("/doctors/2")
    assert res.status_code == 200
    assert res.json() == {
        "id": 2, "imie": "Anna", "nazwisko": "Nowak", "specjalizacja": "Dermatolog",
        "godzina_od": "10:00", "godzina_do": "16:00", "gabinet": "204", "aktywny": True,
    }


def test_pobranie_nieistniejacego_lekarza(client):
    assert client.get("/doctors/99").status_code == 404


def test_pobranie_lekarza_zle_id(client):
    assert client.get("/doctors/abc").status_code == 422


# --- Testy cache (Redis) ---


def test_cache_wizyt_hit_i_uniewaznianie(client):
    # 1. Pierwsze zapytanie -> brak w Redis (MISS)
    res1 = client.get("/appointments")
    assert res1.status_code == 200
    assert res1.headers["X-Cache"] == "MISS"

    # 2. Drugie zapytanie -> odpowiedź z Redis (HIT)
    res2 = client.get("/appointments")
    assert res2.status_code == 200
    assert res2.headers["X-Cache"] == "HIT"
    assert res2.json() == res1.json()

    # 3. Dodanie wizyty (POST) unieważnia cache
    post_res = client.post(
        "/appointments?autor=Jan%20Kowalski",
        json={"lekarz_id": 1, "godzina": "13:00", "dostepna": True},
    )
    assert post_res.status_code == 201

    res3 = client.get("/appointments")
    assert res3.status_code == 200
    assert res3.headers["X-Cache"] == "MISS"
    assert len(res3.json()) == len(res1.json()) + 1

    # 4. Edycja (PATCH) i usunięcie (DELETE) również unieważniają cache
    nowe_id = post_res.json()["id"]
    client.get("/appointments")  # rozgrzanie cache (HIT)

    patch_res = client.patch(
        f"/appointments/{nowe_id}?autor=Jan%20Kowalski",
        json={"dostepna": False},
    )
    assert patch_res.status_code == 200
    assert client.get("/appointments").headers["X-Cache"] == "MISS"

    del_res = client.delete(f"/appointments/{nowe_id}?autor=Jan%20Kowalski")
    assert del_res.status_code == 200
    assert client.get("/appointments").headers["X-Cache"] == "MISS"


def test_cache_lekarzy_hit_i_miss(client):
    res1 = client.get("/doctors")
    assert res1.status_code == 200
    assert res1.headers["X-Cache"] == "MISS"

    res2 = client.get("/doctors")
    assert res2.status_code == 200
    assert res2.headers["X-Cache"] == "HIT"
    assert res2.json() == res1.json()

#testy redis zrealizowane przy pomocy AI
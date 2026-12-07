# Projekt numer 31 - System umawiania wizyt u lekarza

Aplikacja opiera się na architekturze trójwarstwowej, w której każdy z elementów działa w wyizolowanym kontenerze Docker lub jako niezależny Pod w klastrze Kubernetes (Minikube). Dodatkowo backend korzysta z pamięci podręcznej Redis (osobny kontener / Pod).

## Architektura i użyte technologie

```
frontend (Streamlit)  --HTTP/JSON-->  backend (FastAPI)  --SQL-->  db (PostgreSQL)
        └──── siec_frontend ────┘             │    └──── siec_bazy ────┘
                                              └──cache──>  redis (Redis)   (też w siec_bazy)
```

Frontend nigdy nie łączy się bezpośrednio z bazą danych ani z Redisem - cała komunikacja przechodzi przez API backendu. W wariancie Docker Compose wymusza to podział na dwie sieci (`siec_bazy` z `db` i `redis` oraz `siec_frontend`), natomiast w klastrze Kubernetes komunikacja odbywa się przez wewnętrzne usługi DNS (`ClusterIP`: `db`, `redis` oraz `backend`), a na zewnątrz wystawiony jest wyłącznie `frontend` (`NodePort`).

1. **Warstwa prezentacji (Frontend)**
   * Technologia: `Python` + `Streamlit`
   * Działanie: Komunikuje się wyłącznie z API backendu (biblioteka `requests`, dane w formacie JSON). Składa się z czterech ekranów (aplikacja wielostronicowa Streamlit, przełączanie przyciskami lub z menu bocznego):
     * **Panel umawiania wizyt** ([frontend/app.py](frontend/app.py)):
       * pole „Twoje imię i nazwisko” - wpisana wartość jest wysyłana jako `autor` przy każdej zmianie i trafia do historii; dopóki pole jest puste, przyciski dodawania, edycji i usuwania są nieaktywne,
       * formularz dodawania wizyty, w którym lekarza wybiera się z listy pobranej z `GET /doctors` (wysyłane jest `lekarz_id`),
       * filtr „Pokaż tylko dostępne wizyty” (`GET /appointments?tylko_dostepne=true`),
       * tabela wizyt (ID, lekarz, godzina, specjalizacja, gabinet, dostępność) z trzema przyciskami przy każdej wizycie: „Edytuj” (okienko z edycją godziny i dostępności, `PATCH /appointments/{id}`), „Usuń” (`DELETE /appointments/{id}`) i „Historia” (przejście do ekranu historii tej wizyty),
       * po dodaniu, edycji lub usunięciu wizyty strona odświeża się i pokazuje komunikat o powodzeniu.
     * **Wyszukaj wizytę** ([frontend/pages/wizyta.py](frontend/pages/wizyta.py)) - wyszukiwanie wizyt po frazie: po wpisaniu tekstu pokazuje się tabela wszystkich wizyt, w których fraza występuje w imieniu i nazwisku lekarza, godzinie, specjalizacji lub gabinecie (bez rozróżniania wielkości liter). Dane pochodzą z `GET /appointments`, a filtrowanie odbywa się na frontendzie.
     * **Szczegóły lekarza** ([frontend/pages/lekarze.py](frontend/pages/lekarze.py)) - wybór lekarza z listy i wyświetlenie jego danych: godzin pracy, gabinetu i statusu (`GET /doctors/{id}`).
     * **Historia zmian wizyty** ([frontend/pages/historia.py](frontend/pages/historia.py)) - tabela wpisów historii wybranej wizyty: kiedy, jaka operacja, kto oraz stan wizyty przed i po zmianie (`GET /appointments/{id}/history`). Działa także dla wizyt już usuniętych.
   * Każdy ekran sprawdza na starcie połączenie z backendem (`GET /health`).
   * Kontener budowany z własnego [frontend/Dockerfile](frontend/Dockerfile) (obraz `python:3.13-alpine`, kod kopiowany do obrazu).
   * Dostępny lokalnie pod adresem: `http://localhost:8501` (Docker Compose) lub przez tunel `minikube service frontend` (Kubernetes).

2. **Warstwa logiki biznesowej (Backend)**
   * Technologia: `Python` + `FastAPI` + `Uvicorn` + `psycopg` + `redis`
   * Działanie: Wystawia REST API (opisane niżej), waliduje dane wejściowe i wykonuje zapytania SQL do bazy. Każde dodanie, zmiana i usunięcie wizyty zapisuje wpis w historii zmian w tej samej transakcji co sama operacja (opis w sekcji [Historia zmian](#historia-zmian)). Listy wizyt i lekarzy są przechowywane w cache Redis (opis w sekcji [Cache odpowiedzi (Redis)](#cache-odpowiedzi-redis)).
   * Kontener budowany z własnego [backend/Dockerfile](backend/Dockerfile). Do kontenera montowany jest też katalog `db/` (tylko do odczytu), z którego testy wczytują schemat bazy.
   * Testy automatyczne endpointów: [backend/tests/](backend/tests/) (opis w sekcji [Testy](#testy)).
   * Dostępny lokalnie pod adresem: `http://localhost:8000` (interaktywna dokumentacja API: `http://localhost:8000/docs`)

3. **Warstwa danych (Baza danych)**
   * Technologia: `PostgreSQL 17` (oficjalny obraz `postgres:17-alpine` z Docker Hub)
   * Działanie: Relacyjna baza danych z tabelami `lekarze`, `wizyty` i `historia_wizyt` (opis w sekcji [Model danych](#model-danych)).
   * Skrypt inicjalizujący [db/init.sql](db/init.sql) przy pierwszym uruchomieniu tworzy schemat i wstawia dane startowe (5 lekarzy, 11 wizyt i 11 wpisów historii). W Kubernetes skrypt ten jest przekazywany jako `ConfigMap` (`postgres-init-sql`).
   * Dane są zapisywane w nazwanym wolumenie `pgdata` (Docker Compose) lub `PersistentVolumeClaim` `pgdata-pvc` (Kubernetes), więc przetrwają restart kontenerów / Podów.
   * Baza nie ma opublikowanego portu - nie da się z nią połączyć z komputera hosta. Backend łączy się z nią przez wewnętrzną sieć / DNS klastra pod nazwą hosta `db`.

4. **Pamięć podręczna (Redis)**
   * Technologia: `Redis 7` (oficjalny obraz `redis:7-alpine` z Docker Hub)
   * Działanie: Przechowuje przez 60 sekund gotowe odpowiedzi `GET /appointments` i `GET /doctors`, żeby kolejne odczyty nie musiały pytać bazy (opis w sekcji [Cache odpowiedzi (Redis)](#cache-odpowiedzi-redis)).
   * Dane w Redisie nie są trwałe (brak wolumenu) - to tylko kopia danych z bazy, więc ich utrata nie ma znaczenia.
   * Redis nie ma opublikowanego portu; backend łączy się z nim przez sieć `siec_bazy` / DNS klastra pod nazwą hosta `redis`.

### Kolejność uruchamiania i healthchecki

Kolejność startu kontenerów jest wymuszona w [docker-compose.yml](docker-compose.yml) przez `depends_on` z `condition: service_healthy` (oraz przez `readinessProbe` w manifestach Kubernetes):

1. `db` - healthcheck / readinessProbe: `pg_isready` (baza przyjmuje połączenia),
2. `redis` - healthcheck / readinessProbe: `redis-cli ping`,
3. `backend` - startuje dopiero, gdy `db` i `redis` są zdrowe; healthcheck / readinessProbe: zapytanie `GET /health` (lub `GET /docs`),
4. `frontend` - startuje dopiero, gdy `backend` jest zdrowy.

`GET /health` sprawdza tylko bazę danych, nie Redisa - backend działa także bez cache (patrz [Cache odpowiedzi (Redis)](#cache-odpowiedzi-redis)).

## Jak uruchomić projekt?

Projekt można uruchomić na dwa sposoby: w klastrze **Kubernetes (Minikube)** lub klasycznie przez **Docker Compose**.

### Wariant 1: Kubernetes (Minikube)

Upewnij się, że masz zainstalowane narzędzia **Minikube**, **kubectl** oraz uruchomiony **Docker Desktop**. Manifesty znajdują się w katalogu [k8s/](k8s/):

* [k8s/db-secret.yaml](k8s/db-secret.yaml) - `Secret` (`postgres-secret`) z danymi logowania do bazy,
* [k8s/db.yaml](k8s/db.yaml) - `PersistentVolumeClaim` (`pgdata-pvc`), `StatefulSet` (`postgres`) oraz wewnętrzny `Service` (`db`),
* [k8s/redis.yaml](k8s/redis.yaml) - `Deployment` (`redis`) oraz wewnętrzny `Service` (`redis`),
* [k8s/backend.yaml](k8s/backend.yaml) - `Deployment` (`backend`) oraz wewnętrzny `Service` (`backend`),
* [k8s/frontend.yaml](k8s/frontend.yaml) - `Deployment` (`frontend`) oraz zewnętrzny `Service` typu `NodePort` (`frontend`, port `30501`).

1. **Uruchom klaster i zbuduj obrazy bezpośrednio w Minikube:**

```bash
minikube start
minikube image build -t wizyty-backend:v1 ./backend
minikube image build -t wizyty-frontend:v1 ./frontend
```

2. **Utwórz ConfigMap ze skryptem inicjalizującym bazę i zastosuj manifesty:**

```bash
kubectl create configmap postgres-init-sql --from-file=init.sql=./db/init.sql
kubectl apply -f k8s/db-secret.yaml
kubectl apply -f k8s/db.yaml
kubectl apply -f k8s/redis.yaml
kubectl apply -f k8s/backend.yaml
kubectl apply -f k8s/frontend.yaml
```

3. **Sprawdź stan Podów i otwórz aplikację w przeglądarce:**

```bash
kubectl get pods
minikube service frontend
```

Przydatne polecenia Kubernetes:

```bash
kubectl logs -f deployment/backend                                            # podgląd logów backendu
kubectl exec -it postgres-0 -- psql -U wizyty -d wizyty                      # konsola SQL bazy
kubectl exec -it postgres-0 -- psql -U wizyty -d wizyty -c "SELECT * FROM lekarze;"         # podgląd lekarzy
kubectl exec -it postgres-0 -- psql -U wizyty -d wizyty -c "SELECT * FROM historia_wizyt;"  # podgląd historii zmian
kubectl delete -f k8s/                                                        # usunięcie zasobów (PVC zachowuje dane)
kubectl delete pvc pgdata-pvc && kubectl delete configmap postgres-init-sql   # całkowite usunięcie danych i konfiguracji bazy
```

### Wariant 2: Docker Compose

Upewnij się, że masz zainstalowane środowisko **Docker Desktop**. Następnie otwórz terminal w głównym folderze projektu i wpisz polecenie:

```bash
docker compose up --build
```

Po zbudowaniu obrazów i uruchomieniu kontenerów, interfejs użytkownika będzie dostępny w przeglądarce pod adresem: `http://localhost:8501`

Przydatne polecenia Docker Compose:

```bash
docker compose logs -f backend                                  # podgląd logów backendu
docker compose exec db psql -U wizyty -d wizyty                 # konsola SQL bazy
docker compose exec db psql -U wizyty -d wizyty -c "SELECT * FROM lekarze;"   # podgląd lekarzy
docker compose exec db psql -U wizyty -d wizyty -c "SELECT * FROM historia_wizyt;"   # podgląd historii zmian
docker compose exec redis redis-cli KEYS '*'                    # podgląd kluczy w cache
docker compose down                                             # zatrzymanie kontenerów (dane zostają)
docker compose down -v                                          # zatrzymanie i usunięcie danych z bazy
```

Skrypt `db/init.sql` wykonuje się tylko wtedy, gdy wolumen z danymi (`pgdata` / `pgdata-pvc`) jest pusty. Po zmianie schematu lub danych startowych należy zresetować bazę (`docker compose down -v` lub usunięcie `pgdata-pvc` i odtworzenie `ConfigMap`).

## Testy

Testy automatyczne endpointów backendu (`pytest`) uruchamia jedno polecenie w głównym folderze projektu:

```bash
docker compose run --rm --build backend pytest
```

Polecenie buduje obraz backendu (instaluje `pytest` i `httpx2` z [backend/requirements.txt](backend/requirements.txt)), w razie potrzeby uruchamia bazę danych i Redisa, wykonuje testy w osobnym, tymczasowym kontenerze i usuwa go po zakończeniu. Działa zarówno przy uruchomionej aplikacji, jak i bez niej. Oczekiwany wynik to `50 passed`.

Jak to działa:

* Testy nie zmieniają danych aplikacji w bazie. Na początku tworzona jest osobna baza `wizyty_test` (na tym samym serwerze PostgreSQL) ze schematem z [db/init.sql](db/init.sql), a po zakończeniu testów jest usuwana.
* Przed każdym testem dane startowe są przywracane (`TRUNCATE ... RESTART IDENTITY` i ponowne wczytanie `init.sql`), a cache Redis jest czyszczony (`FLUSHDB`), więc każdy test zaczyna od tych samych 5 lekarzy i 11 wizyt i pustego cache, a testy nie zależą od siebie nawzajem.
* Testy używają tego samego Redisa co aplikacja, więc czyszczą też jej cache. Nie powoduje to utraty danych (aplikacja przy następnym odczycie pobierze dane z bazy), ale nie należy korzystać z aplikacji w trakcie testów, bo jej odpowiedzi mogłyby trafić do cache testów i odwrotnie.
* Endpointy są wywoływane przez `TestClient` z FastAPI, bez uruchamiania serwera HTTP, ale na prawdziwej bazie.

Pliki:

* [backend/pytest.ini](backend/pytest.ini) - konfiguracja `pytest`,
* [backend/tests/conftest.py](backend/tests/conftest.py) - przygotowanie bazy testowej i wspólne fixture'y (`client`, `db`),
* [backend/tests/test_api.py](backend/tests/test_api.py) - testy endpointów.

Co jest testowane:

| Endpoint | Przypadki poprawne | Przypadki błędów |
|---|---|---|
| `GET /health` | `200` | `503` (baza niedostępna) |
| `GET /appointments` | `200`, filtr `tylko_dostepne`, cache (`X-Cache: MISS` → `HIT`, czyszczenie po `POST` / `PATCH` / `DELETE`) | `422` (zły parametr) |
| `GET /appointments/{id}` | `200` | `404`, `422` (zły `id`) |
| `POST /appointments` | `201` (z domyślnym `dostepna`) | `404` (lekarz nie istnieje / nieaktywny), `409` (zajęta godzina), `422` (brak pól, zły format, `lekarz_id` ≤ 0, godzina poza godzinami pracy, brak / pusty / za długi `autor`) |
| `PATCH /appointments/{id}` | `200` (zmiana godziny, zmiana lekarza) | `404` (wizyta / lekarz nie istnieje, lekarz nieaktywny), `409`, `422` (puste body, złe dane, godzina poza godzinami pracy, brak `autor`) |
| `DELETE /appointments/{id}` | `200` | `404`, `422` (zły `id`, brak `autor`) |
| `GET /appointments/{id}/history` | `200` (historia danych startowych) | `404`, `422` (zły `id`) |
| `GET /doctors` | `200` (sortowanie, filtr `tylko_aktywni`), cache (`X-Cache: MISS` → `HIT`) | `422` (zły parametr) |
| `GET /doctors/{id}` | `200` | `404`, `422` (zły `id`) |

Testy zmiany od klienta (historia zmian):

* `test_historia_dodanie_zmiana_usuniecie` - dodaje, zmienia i usuwa wizytę jako trzech różnych autorów (także z polskimi znakami) i sprawdza, że historia zawiera trzy wpisy w kolejności `DODANIE`, `ZMIANA`, `USUNIECIE` z właściwymi autorami, czasem oraz stanem przed i po; historia jest dostępna także po usunięciu wizyty,
* `test_historia_danych_startowych` - wizyta z danych startowych ma wpis `DODANIE` autora `system (dane startowe)`,
* `test_nieudana_operacja_nie_zapisuje_historii` - operacja zakończona błędem (`409`, `422`) nie zostawia wpisu w historii.

Testy cache (Redis):

* `test_cache_wizyt_hit_i_uniewaznianie` - pierwsze `GET /appointments` zwraca `X-Cache: MISS`, drugie `HIT` z tymi samymi danymi; po `POST`, `PATCH` i `DELETE` kolejny odczyt znowu jest `MISS` i zawiera aktualne dane,
* `test_cache_lekarzy_hit_i_miss` - pierwsze `GET /doctors` zwraca `MISS`, drugie `HIT` z tymi samymi danymi.

## Konfiguracja (zmienne środowiskowe)

Wszystkie ustawienia są przekazywane przez zmienne środowiskowe zdefiniowane w `docker-compose.yml` lub w manifestach Kubernetes (`postgres-secret` oraz `env` w `k8s/backend.yaml` i `k8s/frontend.yaml`). Zmienne, których nie ustawiono, przyjmują w backendzie wartości domyślne z kolumny „Wartość”.

| Kontener / Pod | Zmienna | Wartość | Źródło w Kubernetes | Opis |
|---|---|---|---|---|
| `db` (`postgres-0`) | `POSTGRES_DB` | `wizyty` | `Secret: postgres-secret` | nazwa tworzonej bazy |
| `db` (`postgres-0`) | `POSTGRES_USER` | `wizyty` | `Secret: postgres-secret` | użytkownik bazy |
| `db` (`postgres-0`) | `POSTGRES_PASSWORD` | `wizyty` | `Secret: postgres-secret` | hasło użytkownika |
| `backend` | `DB_HOST` | `db` | `Deployment` (`env`) | adres serwera bazy (nazwa usługi `Service`) |
| `backend` | `DB_PORT` | `5432` | `Deployment` (`env`) | port bazy |
| `backend` | `DB_NAME` | `wizyty` | `Secret: postgres-secret` | nazwa bazy |
| `backend` | `DB_USER` | `wizyty` | `Secret: postgres-secret` | użytkownik bazy |
| `backend` | `DB_PASSWORD` | `wizyty` | `Secret: postgres-secret` | hasło użytkownika |
| `backend` | `REDIS_HOST` | `redis` | nieustawiona (wartość domyślna) | adres serwera Redis (nazwa usługi `Service`) |
| `backend` | `REDIS_PORT` | `6379` | ustawiana automatycznie przez Kubernetes | port Redisa (patrz uwaga niżej) |
| `frontend` | `BACKEND_URL` | `http://backend:8000` | `Deployment` (`env`) | adres API backendu |

**Uwaga o `REDIS_PORT`:** Kubernetes dla każdej usługi `Service` automatycznie dodaje do Podów zmienne środowiskowe, a dla usługi o nazwie `redis` jest to m.in. `REDIS_PORT=tcp://<adres IP usługi>:6379`. Dlatego backend bierze z tej zmiennej tylko część po ostatnim dwukropku, więc działa zarówno z samym numerem portu (`6379`), jak i z wartością w formacie Kubernetes.

## Model danych

Schemat i dane startowe są zdefiniowane w [db/init.sql](db/init.sql). Tabele `lekarze` i `wizyty` są połączone relacją jeden do wielu: jeden lekarz może mieć wiele wizyt, każda wizyta należy do dokładnie jednego lekarza. Tabela `historia_wizyt` przechowuje wpisy historii zmian; jedna wizyta ma wiele wpisów, powiązanych przez kolumnę `wizyta_id`.

```
lekarze (1) ────< (N) wizyty (1) ─ ─ ─< (N) historia_wizyt
   id  ◄──────────── lekarz_id
                        id  ◄ ─ ─ ─ ─ ─ ─ ─ ─ wizyta_id   (bez klucza obcego, patrz niżej)
```

### Tabela `lekarze`

| Kolumna | Typ | Opis |
|---|---|---|
| `id` | `SERIAL PRIMARY KEY` | identyfikator nadawany automatycznie przez bazę |
| `imie` | `VARCHAR(50) NOT NULL` | imię lekarza |
| `nazwisko` | `VARCHAR(80) NOT NULL` | nazwisko lekarza |
| `specjalizacja` | `VARCHAR(80) NOT NULL` | np. `Dermatolog`, `Kardiolog` |
| `godzina_od` | `TIME NOT NULL` | początek godzin pracy |
| `godzina_do` | `TIME NOT NULL` | koniec godzin pracy |
| `gabinet` | `VARCHAR(10)` | numer gabinetu (może być pusty) |
| `aktywny` | `BOOLEAN NOT NULL DEFAULT TRUE` | czy lekarz przyjmuje pacjentów; pozwala „wyłączyć” lekarza bez usuwania jego wizyt |

Ograniczenie: `CHECK (godzina_od < godzina_do)`.

### Tabela `wizyty`

| Kolumna | Typ | Opis |
|---|---|---|
| `id` | `SERIAL PRIMARY KEY` | identyfikator nadawany automatycznie przez bazę |
| `lekarz_id` | `INTEGER NOT NULL` | klucz obcy do `lekarze(id)` |
| `godzina` | `VARCHAR(5) NOT NULL` | godzina wizyty w formacie `HH:MM` |
| `dostepna` | `BOOLEAN NOT NULL DEFAULT TRUE` | czy termin jest wolny |

Ograniczenia:

* `REFERENCES lekarze(id) ON DELETE RESTRICT` - nie można dodać wizyty u nieistniejącego lekarza ani usunąć lekarza, który ma wizyty,
* `UNIQUE (lekarz_id, godzina)` - lekarz nie może mieć dwóch wizyt o tej samej godzinie,
* `CHECK` z wyrażeniem regularnym na kolumnie `godzina` - format `HH:MM` jest sprawdzany także po stronie bazy, nie tylko w backendzie.

### Tabela `historia_wizyt`

| Kolumna | Typ | Opis |
|---|---|---|
| `id` | `SERIAL PRIMARY KEY` | identyfikator wpisu; rośnie w kolejności zapisu |
| `wizyta_id` | `INTEGER NOT NULL` | `id` wizyty, której dotyczy wpis (indeks `historia_wizyt_wizyta_idx`) |
| `operacja` | `VARCHAR(10) NOT NULL` | `DODANIE`, `ZMIANA` albo `USUNIECIE` |
| `autor` | `VARCHAR(80) NOT NULL` | kto wykonał operację (parametr `autor` z żądania) |
| `czas` | `TIMESTAMPTZ NOT NULL DEFAULT now()` | kiedy wykonano operację; ustawia baza, nie klient |
| `dane_przed` | `JSONB` | stan wizyty przed operacją (`NULL` przy dodaniu) |
| `dane_po` | `JSONB` | stan wizyty po operacji (`NULL` przy usunięciu) |

Ograniczenia:

* `CHECK` na kolumnie `operacja` - dozwolone są tylko trzy wartości wymienione wyżej,
* `CHECK` na parze `dane_przed` / `dane_po` - dodanie ma tylko stan „po”, usunięcie tylko stan „przed”, a zmiana oba.

**Dlaczego bez klucza obcego do `wizyty(id)`:** usunięcie wizyty naprawdę kasuje jej wiersz, a historia musi to przetrwać. `ON DELETE RESTRICT` zablokowałby usuwanie wizyt, `ON DELETE CASCADE` skasowałby ich historię, a `ON DELETE SET NULL` zgubiłby informację, której wizyty dotyczył wpis. Dlatego powiązanie z zasobem jest realizowane przez kolumnę `wizyta_id` z indeksem.

### Dane startowe

| id | Lekarz | Specjalizacja | Godziny pracy | Gabinet |
|---|---|---|---|---|
| 1 | Jan Kowalski | Internista | 08:00-14:00 | 101 |
| 2 | Anna Nowak | Dermatolog | 10:00-16:00 | 204 |
| 3 | Piotr Wiśniewski | Kardiolog | 12:00-18:00 | 305 |
| 4 | Katarzyna Wójcik | Pediatra | 07:30-13:30 | 102 |
| 5 | Tomasz Kamiński | Okulista | 09:00-15:00 | 210 |

Do tego 11 wizyt (po 2-3 na lekarza), wszystkie w godzinach pracy danego lekarza, część oznaczona jako zajęta. Każda z nich ma w historii wpis `DODANIE` z autorem `system (dane startowe)`, więc historia każdej wizyty zaczyna się od informacji, kto ją dodał.

## Historia zmian

Wymaganie klienta: *„Klient chce wiedzieć kto i kiedy zmienił, dodał lub usunął każdy rekord”*. Historia jest prowadzona dla wizyt, bo tylko je można zmieniać przez API.

* **Kto** - aplikacja nie ma logowania, więc każde żądanie zmieniające dane (`POST`, `PATCH`, `DELETE` na `/appointments`) musi zawierać parametr `autor` w adresie URL, np. `?autor=Jan%20Kowalski`. Bez niego backend zwraca `422`. Parametr w URL zamiast nagłówka HTTP pozwala używać polskich znaków, a w odróżnieniu od treści żądania działa też przy `DELETE`. Na frontendzie autora wpisuje się w polu na górze panelu.
* **Kiedy** - czas ustawia baza (`DEFAULT now()`), więc klient nie może go podać ani podrobić. API zwraca go w strefie `Europe/Warsaw`.
* **Co** - wpis zawiera rodzaj operacji oraz pełny stan wizyty przed i po niej (kolumny `JSONB`).
* **Spójność** - operacja na wizycie i zapis do historii wykonują się w jednej transakcji. Jeśli operacja się nie powiedzie (np. `404`, `409`), nie zostaje też żaden wpis w historii.
* **Usunięte wizyty** - historia zostaje po usunięciu wizyty, więc `GET /appointments/{id}/history` działa także dla nich.

## Cache odpowiedzi (Redis)

Odpowiedzi list, które frontend pobiera najczęściej, są przechowywane w Redisie:

| Endpoint | Klucz w Redisie | Czas życia | Kiedy jest czyszczony |
|---|---|---|---|
| `GET /appointments` | `appointments:tylko_dostepne=False` / `appointments:tylko_dostepne=True` | 60 s | po każdym udanym `POST`, `PATCH` i `DELETE` na `/appointments` (oba klucze) |
| `GET /doctors` | `doctors:tylko_aktywni=True` / `doctors:tylko_aktywni=False` | 60 s | tylko po upływie czasu życia (API nie zmienia lekarzy) |

* Odpowiedź tych endpointów ma nagłówek `X-Cache`: `HIT` - dane pochodzą z Redisa, `MISS` - dane pobrano z bazy i zapisano w Redisie.
* Cache jest czyszczony dopiero po zatwierdzeniu transakcji, więc nie zostaje w nim stan sprzed zmiany. Operacja zakończona błędem (np. `404`, `409`) nie czyści cache.
* Zmiany wprowadzone bezpośrednio w bazie (np. dezaktywacja lekarza przez `psql`) będą widoczne w listach dopiero po wygaśnięciu klucza, czyli najpóźniej po 60 sekundach.
* Jeśli Redis jest niedostępny, backend nie zwraca błędu - pomija cache i za każdym razem pobiera dane z bazy (wtedy nagłówek ma wartość `MISS`).
* Pojedyncze rekordy (`GET /appointments/{id}`, `GET /doctors/{id}`) oraz historia zmian zawsze są pobierane z bazy.

## API backendu

Wszystkie dane są przesyłane w formacie **JSON** (nagłówek `Content-Type: application/json`).

### Obiekt wizyty

Backend łączy tabele `wizyty` i `lekarze` (`JOIN`), więc w odpowiedzi oprócz `lekarz_id` są też imię i nazwisko, specjalizacja i gabinet lekarza.

```json
{
  "id": 1,
  "lekarz_id": 1,
  "lekarz": "Jan Kowalski",
  "specjalizacja": "Internista",
  "gabinet": "101",
  "godzina": "08:00",
  "dostepna": false
}
```

| Pole | Typ | Wymagane przy tworzeniu | Walidacja |
|---|---|---|---|
| `id` | liczba całkowita | nie (nadaje baza) | - |
| `lekarz_id` | liczba całkowita | tak | liczba > 0; lekarz musi istnieć i być aktywny |
| `lekarz` | tekst | nie (tylko w odpowiedzi) | - |
| `specjalizacja` | tekst | nie (tylko w odpowiedzi) | - |
| `gabinet` | tekst lub `null` | nie (tylko w odpowiedzi) | - |
| `godzina` | tekst | tak | format `HH:MM`, zakres `00:00`-`23:59`; musi mieścić się w godzinach pracy lekarza (`godzina_od` ≤ godzina < `godzina_do`) i nie może być zajęta u tego lekarza |
| `dostepna` | wartość logiczna | nie (domyślnie `true`) | `true` / `false` |

Przy edycji (`PATCH`) wszystkie pola są opcjonalne, ale trzeba podać co najmniej jedno z `lekarz_id`, `godzina`, `dostepna`. Pola, których nie podano, zostają bez zmian. Walidacja jest taka sama jak przy tworzeniu; lekarz wizyty jest sprawdzany przy każdej edycji, także gdy zmienia się tylko `dostepna`.

### Obiekt lekarza

```json
{
  "id": 1,
  "imie": "Jan",
  "nazwisko": "Kowalski",
  "specjalizacja": "Internista",
  "godzina_od": "08:00",
  "godzina_do": "14:00",
  "gabinet": "101",
  "aktywny": true
}
```

### Obiekt wpisu historii

```json
{
  "id": 12,
  "wizyta_id": 1,
  "operacja": "ZMIANA",
  "autor": "Jan Kowalski",
  "czas": "2026-11-28 19:16:38",
  "dane_przed": { "id": 1, "lekarz_id": 1, "godzina": "08:00", "dostepna": false },
  "dane_po": { "id": 1, "lekarz_id": 1, "godzina": "10:00", "dostepna": false }
}
```

| Pole | Typ | Opis |
|---|---|---|
| `id` | liczba całkowita | identyfikator wpisu |
| `wizyta_id` | liczba całkowita | wizyta, której dotyczy wpis |
| `operacja` | tekst | `DODANIE`, `ZMIANA` albo `USUNIECIE` |
| `autor` | tekst | kto wykonał operację |
| `czas` | tekst | data i godzina operacji (`RRRR-MM-DD GG:MM:SS`, czas polski) |
| `dane_przed` | obiekt lub `null` | stan wizyty przed operacją; `null` przy `DODANIE` |
| `dane_po` | obiekt lub `null` | stan wizyty po operacji; `null` przy `USUNIECIE` |

### Lista endpointów

Endpointy oznaczone **(autor)** wymagają parametru `?autor=...` (1-80 znaków), który jest zapisywany w historii zmian.

| Metoda | Ścieżka | Opis | Kody odpowiedzi |
|---|---|---|---|
| `GET` | `/health` | stan backendu i połączenia z bazą | `200`, `503` |
| `GET` | `/appointments` | lista wszystkich wizyt, posortowana po `id` (cache, nagłówek `X-Cache`) | `200` |
| `GET` | `/appointments?tylko_dostepne=true` | lista tylko wolnych terminów (cache, nagłówek `X-Cache`) | `200` |
| `GET` | `/appointments/{id}` | pojedyncza wizyta | `200`, `404`, `422` |
| `POST` | `/appointments?autor=...` | dodanie nowej wizyty **(autor)** | `201`, `404`, `409`, `422` |
| `PATCH` | `/appointments/{id}?autor=...` | zmiana wybranych pól wizyty **(autor)** | `200`, `404`, `409`, `422` |
| `DELETE` | `/appointments/{id}?autor=...` | usunięcie wizyty **(autor)** | `200`, `404`, `422` |
| `GET` | `/appointments/{id}/history` | historia zmian wizyty (także usuniętej), w kolejności zapisu | `200`, `404`, `422` |
| `GET` | `/doctors` | lista aktywnych lekarzy, posortowana po nazwisku i imieniu (cache, nagłówek `X-Cache`) | `200` |
| `GET` | `/doctors?tylko_aktywni=false` | lista wszystkich lekarzy, także nieaktywnych (cache, nagłówek `X-Cache`) | `200` |
| `GET` | `/doctors/{id}` | pojedynczy lekarz | `200`, `404`, `422` |

### Przykłady

**`GET /health`** → `200 OK`

```json
{ "status": "healthy", "database": "connected" }
```

Gdy baza jest niedostępna → `503 Service Unavailable`:

```json
{ "detail": "Baza danych niedostępna: ..." }
```

**`GET /appointments`** → `200 OK` (nagłówek `X-Cache: MISS` przy pierwszym odczycie, `X-Cache: HIT` przy kolejnych w ciągu 60 s)

```json
[
  { "id": 1, "lekarz_id": 1, "lekarz": "Jan Kowalski", "specjalizacja": "Internista", "gabinet": "101", "godzina": "08:00", "dostepna": false },
  { "id": 2, "lekarz_id": 1, "lekarz": "Jan Kowalski", "specjalizacja": "Internista", "gabinet": "101", "godzina": "08:30", "dostepna": true }
]
```

**`GET /appointments/1`** → `200 OK`

```json
{ "id": 1, "lekarz_id": 1, "lekarz": "Jan Kowalski", "specjalizacja": "Internista", "gabinet": "101", "godzina": "08:00", "dostepna": false }
```

**`POST /appointments?autor=Jan%20Kowalski`**

Treść żądania:

```json
{ "lekarz_id": 2, "godzina": "12:00", "dostepna": true }
```

Odpowiedź → `201 Created` (zapisana wizyta razem z nadanym `id` i danymi lekarza):

```json
{ "id": 12, "lekarz_id": 2, "lekarz": "Anna Nowak", "specjalizacja": "Dermatolog", "gabinet": "204", "godzina": "12:00", "dostepna": true }
```

W historii pojawia się wpis `DODANIE` z autorem `Jan Kowalski`.

**`PATCH /appointments/1?autor=Jan%20Kowalski`**

Treść żądania (tylko pola, które mają się zmienić):

```json
{ "godzina": "10:00" }
```

Odpowiedź → `200 OK` (wizyta po zmianie):

```json
{ "id": 1, "lekarz_id": 1, "lekarz": "Jan Kowalski", "specjalizacja": "Internista", "gabinet": "101", "godzina": "10:00", "dostepna": false }
```

W historii pojawia się wpis `ZMIANA` ze stanem przed (`08:00`) i po (`10:00`).

**`DELETE /appointments/1?autor=Jan%20Kowalski`** → `200 OK`

```json
{ "message": "Wizyta o ID 1 została usunięta." }
```

W historii pojawia się wpis `USUNIECIE` ze stanem wizyty sprzed usunięcia.

**`GET /appointments/1/history`** → `200 OK` (po wykonaniu powyższych `PATCH` i `DELETE`)

```json
[
  { "id": 1, "wizyta_id": 1, "operacja": "DODANIE", "autor": "system (dane startowe)", "czas": "2026-11-28 19:15:04",
    "dane_przed": null, "dane_po": { "id": 1, "lekarz_id": 1, "godzina": "08:00", "dostepna": false } },
  { "id": 12, "wizyta_id": 1, "operacja": "ZMIANA", "autor": "Jan Kowalski", "czas": "2026-11-28 19:16:38",
    "dane_przed": { "id": 1, "lekarz_id": 1, "godzina": "08:00", "dostepna": false },
    "dane_po": { "id": 1, "lekarz_id": 1, "godzina": "10:00", "dostepna": false } },
  { "id": 13, "wizyta_id": 1, "operacja": "USUNIECIE", "autor": "Jan Kowalski", "czas": "2026-11-28 19:20:51",
    "dane_przed": { "id": 1, "lekarz_id": 1, "godzina": "10:00", "dostepna": false }, "dane_po": null }
]
```

**`GET /doctors`** → `200 OK`

```json
[
  { "id": 5, "imie": "Tomasz", "nazwisko": "Kamiński", "specjalizacja": "Okulista", "godzina_od": "09:00", "godzina_do": "15:00", "gabinet": "210", "aktywny": true },
  { "id": 1, "imie": "Jan", "nazwisko": "Kowalski", "specjalizacja": "Internista", "godzina_od": "08:00", "godzina_do": "14:00", "gabinet": "101", "aktywny": true }
]
```

**`GET /doctors/2`** → `200 OK`

```json
{ "id": 2, "imie": "Anna", "nazwisko": "Nowak", "specjalizacja": "Dermatolog", "godzina_od": "10:00", "godzina_do": "16:00", "gabinet": "204", "aktywny": true }
```

### Obsługa błędów

**`404 Not Found`** - wizyta lub lekarz o podanym `id` nie istnieje (`GET`/`PATCH`/`DELETE /appointments/{id}`, `GET /doctors/{id}`), w `POST` lub `PATCH /appointments` podano `lekarz_id` nieistniejącego lub nieaktywnego lekarza (albo edytowana wizyta należy do nieaktywnego lekarza), albo wizyta o podanym `id` nigdy nie istniała (`GET /appointments/{id}/history`):

```json
{ "detail": "Wizyta o ID 999 nie istnieje." }
```

```json
{ "detail": "Lekarz o ID 99 nie istnieje." }
```

```json
{ "detail": "Brak historii dla wizyty o ID 999." }
```

**`409 Conflict`** - lekarz ma już wizytę o tej godzinie, przy dodawaniu lub edycji (naruszenie `UNIQUE (lekarz_id, godzina)` w bazie):

```json
{ "detail": "Lekarz ma już wizytę o godzinie 08:00." }
```

**`422 Unprocessable Entity`** - niepoprawne dane wejściowe. Są dwa rodzaje takich odpowiedzi.

1. Błąd walidacji modelu: brak wymaganego pola, brak parametru `autor` (lub pusty albo dłuższy niż 80 znaków), `lekarz_id` niebędące dodatnią liczbą, zły format godziny, treść żądania niebędąca JSON-em albo `id` w ścieżce niebędące liczbą. Odpowiedź wskazuje, które pole jest błędne, np. dla `"godzina": "25:99"`:

```json
{
  "detail": [
    {
      "type": "string_pattern_mismatch",
      "loc": ["body", "godzina"],
      "msg": "String should match pattern '^(?:[01]\\d|2[0-3]):[0-5]\\d$'",
      "input": "25:99"
    }
  ]
}
```

2. Błąd logiki z tekstowym komunikatem: godzina poza godzinami pracy lekarza, np. `{ "lekarz_id": 2, "godzina": "09:00" }`:

```json
{ "detail": "Lekarz przyjmuje w godzinach 10:00-16:00." }
```

albo `PATCH` bez żadnego pola do zmiany (`{}`):

```json
{ "detail": "Nie podano żadnych pól do zmiany." }
```

## Wykorzystanie AI

Projekt powstawał z pomocą asystenta AI. W kodzie każde takie miejsce jest oznaczone komentarzem (np. `# Pomoc AI ...`, `# przygotowane przy wsparciu AI`).

| Część projektu | Do czego użyto AI |
|---|---|
| Struktura projektu | zaplanowanie układu plików i trzech kontenerów |
| [docker-compose.yml](docker-compose.yml), [backend/Dockerfile](backend/Dockerfile), [frontend/Dockerfile](frontend/Dockerfile) | przygotowanie konfiguracji kontenerów, sieci i healthchecków |
| [k8s/](k8s/) (`db-secret.yaml`, `db.yaml`, `redis.yaml`, `backend.yaml`, `frontend.yaml`) | przygotowanie manifestów Kubernetes (`StatefulSet`, `Deployment`, `Service`, `Secret`, `PersistentVolumeClaim`) dla Minikube, w tym `Deployment` i `Service` Redisa |
| [db/init.sql](db/init.sql) | schemat bazy (w tym tabela `historia_wizyt`) i dane startowe |
| [backend/main.py](backend/main.py) | przejście z Redisa na PostgreSQL, tabela lekarzy i `JOIN`, walidacja danych, `POST` po zmianie bazy, endpoint `PATCH` i historia zmian |
| [frontend/app.py](frontend/app.py) | układ tabeli (`st.columns`), funkcja wyświetlająca błędy z backendu, okienko edycji wizyty, komunikaty po odświeżeniu strony |
| [frontend/pages/wizyta.py](frontend/pages/wizyta.py) | wyszukiwanie wizyt po frazie |
| [backend/tests/](backend/tests/), [backend/pytest.ini](backend/pytest.ini) | konfiguracja bazy testowej, testy endpointów i testy cache Redis |
| [frontend/pages/historia.py](frontend/pages/historia.py) | ekran historii zmian |
| README | ten plik został wygenerowany przez AI |
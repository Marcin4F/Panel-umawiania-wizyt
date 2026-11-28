import requests
import streamlit as st
import os

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8000")

st.title("Panel umawiania wizyt")
st.set_page_config(layout="wide")

try:
    response = requests.get(f"{BACKEND_URL}/health", timeout=5)
    if response.status_code == 200:
        st.success("Połączenie z backendem działa poprawnie!")
    else:
        st.error("Błąd połączenia z backendem")
except Exception as e:
    st.error(f"Błąd połączenia z backendem: {e}")

autor = st.text_input(
    "Twoje imię i nazwisko (zapisywane w historii zmian)",
    value=st.session_state.get("autor", ""),
).strip()
st.session_state["autor"] = autor
if not autor:
    st.info("Podaj imię i nazwisko, aby dodawać, edytować lub usuwać wizyty.")

# Pomoc AI w rozwiązaniu problemu z niepokazującymi się komunikatami o sukcesie
if "komunikat" in st.session_state:
    st.success(st.session_state.pop("komunikat"))

# Funkcja zrealizowana przez AI
def opis_bledu(res):
    detail = res.json().get("detail", "nieznany błąd")
    if isinstance(detail, list):  # błąd walidacji np. zły format godziny
        return detail[0]["msg"]
    return detail

# Pomoc AI w przerobieniu okienka do edycji wizyty (zamiast pod tabelą z wizytami, przycisk do edycji przy każdej wizycie)
@st.dialog("Edytuj wizytę")
def edytuj_wizyte(wizyta, autor):
    st.write(f"Wizyta #{wizyta['id']}: {wizyta['lekarz']} ({wizyta['specjalizacja']})")
    with st.form(f"edycja_{wizyta['id']}"):
        nowa_godzina = st.text_input("Godzina (HH:MM)", value=wizyta["godzina"])
        nowa_dostepna = st.checkbox("Dostępna", value=wizyta["dostepna"])
        zapisz = st.form_submit_button("Zapisz zmiany")

    if zapisz:
        res = requests.patch(
            f"{BACKEND_URL}/appointments/{wizyta['id']}",
            params={"autor": autor},
            json={"godzina": nowa_godzina, "dostepna": nowa_dostepna},
            timeout=5,
        )
        if res.status_code == 200:
            st.session_state["komunikat"] = f"Zapisano zmiany wizyty {wizyta['id']}."
            st.rerun()  # zamyka okienko i odświeża tabelę
        else:
            st.error(f"Nie udało się zapisać zmian: {opis_bledu(res)}")

try:
    response = requests.get(f"{BACKEND_URL}/doctors", timeout=5)
    if response.status_code == 200:
        doctors_data = response.json()
        if  not doctors_data:
            st.warning("Brak aktywnych lekarzy w bazie.")
    else:
        st.warning("Błąd pobrania danych lekarzy")
        st.warning(f"{response.status_code}, {response.text}")
        doctors_data = []
except Exception as e:
    st.error(f"Błąd połączenia z backendem: {e}")
    doctors_data = []

    
with st.expander("Dodaj nową wizytę"):
    with st.form("new_appointment"):
        wybor_lekarza = st.selectbox("Lekarz (imię i nazwisko)", options=doctors_data, format_func=lambda x: f"{x['imie']} {x['nazwisko']} ({x['specjalizacja']}) godziny pracy: {x['godzina_od']} - {x['godzina_do']}")
        godzina = st.text_input("Godzina (format HH:MM, np. 14:30)")
        dostepna = st.checkbox("Dostępna", value=True)
        submitted = st.form_submit_button("Dodaj", disabled=not doctors_data or not autor)

        if submitted:
            res = requests.post(
                f"{BACKEND_URL}/appointments", params={"autor": autor}, 
                json={"lekarz_id": wybor_lekarza['id'], "godzina": godzina, "dostepna": dostepna},
            )
            if res.status_code == 201:
                st.session_state["komunikat"] = "Wizyta dodana pomyślnie!"
                st.rerun()
            else:
                st.error(f"Nie udało się dodać wizyty: {opis_bledu(res)}")

data = []
try:
    tylko_dostepne = st.checkbox("Pokaż tylko dostępne wizyty")
    response = requests.get(f"{BACKEND_URL}/appointments",params={"tylko_dostepne": tylko_dostepne}, timeout=5)
    if response.status_code == 200:
        data = response.json()
        if data:
            col1, col2, col3, col4, col5, col6, col7, col8, col9 = st.columns([1, 3, 2, 2, 2, 2, 2, 2, 2])
            col1.write("ID")
            col2.write("Lekarz")
            col3.write("Godzina")
            col4.write("Specjalizacja")
            col5.write("Gabinet")
            col6.write("Dostępna")
            col7.write("Edytuj")
            col8.write("Usuń")
            col9.write("Historia")

            for item in data:
                c1, c2, c3, c4, c5, c6, c7, c8, c9 = st.columns([1, 3, 2, 2, 2, 2, 2, 2, 2])
                c1.write(str(item.get("id")))
                c2.write(str(item.get("lekarz")))
                c3.write(str(item.get("godzina")))
                c4.write(str(item.get("specjalizacja")))
                c5.write(str(item.get("gabinet")))
                c6.write(str(item.get("dostepna")))

                if c7.button("Edytuj", key=f"edytuj_{item.get('id')}", disabled=not autor):
                    edytuj_wizyte(item, autor)

                if c8.button("Usuń", key=f"delete_{item.get('id')}", disabled=not autor):
                    del_res = requests.delete(
                        f"{BACKEND_URL}/appointments/{item.get('id')}", params={"autor": autor}
                    )
                    if del_res.status_code == 200:
                        st.session_state["komunikat"] = f"Usunięto wizytę {item.get('id')}"
                        st.rerun()
                    else:
                        st.error(f"Błąd usuwania: {opis_bledu(del_res)}")
                
                if c9.button("Historia", key=f"historia_{item.get('id')}"):
                    st.session_state["historia_wizyta_id"] = item.get("id")
                    st.switch_page("pages/historia.py")

        else:
            st.info("Brak zaplanowanych wizyt.")
    else:
        st.error("Błąd pobrania danych")
except Exception as e:
    st.error(f"Błąd połączenia z backendem: {e}")

col_search1, col_search2, col_search3 = st.columns(3)

with col_search1:
    if st.button("Wyszukaj wizyty"):
        st.switch_page("pages/wizyta.py")
with col_search2:
    if st.button("Otwórz podstronę lekarzy"):
        st.switch_page("pages/lekarze.py")
with col_search3:
    if st.button("Otwórz historię wizyt"):
        st.switch_page("pages/historia.py")

#Wspomaganie AI podczas ustalania wyglądu np 'st.columns([1, 3, 2, 2, 2])' oraz powtarzajacth sie sekwencji kodu np kolumn.
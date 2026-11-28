# Przygotowane z pomocą AI

import os
import requests
import streamlit as st

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8000")

st.title("Historia zmian wizyty")

try:
    response = requests.get(f"{BACKEND_URL}/health", timeout=5)
    if response.status_code == 200:
        st.success("Połączenie z backendem działa poprawnie!")
    else:
        st.error("Błąd połączenia z backendem")
except Exception as e:
    st.error(f"Błąd połączenia z backendem: {e}")

def opis(dane):
    # przy dodaniu nie ma stanu "przed", przy usunięciu nie ma "po"
    if dane is None:
        return "-"
    return f"lekarz ID {dane['lekarz_id']}, godz. {dane['godzina']}, dostępna: {dane['dostepna']}"


wizyta_id = st.number_input(
    "ID wizyty (także usuniętej)", min_value=1, step=1,
    value=st.session_state.get("historia_wizyta_id", 1),
)

try:
    res = requests.get(f"{BACKEND_URL}/appointments/{wizyta_id}/history", timeout=5)
    if res.status_code == 200:
        tabela = []
        for w in res.json():
            tabela.append({
                "Kiedy": w["czas"],
                "Operacja": w["operacja"],
                "Kto": w["autor"],
                "Przed": opis(w["dane_przed"]),
                "Po": opis(w["dane_po"]),
            })
        st.dataframe(tabela, hide_index=True)
    elif res.status_code == 404:
        st.warning(res.json()["detail"])
    else:
        st.error(f"Błąd serwera: {res.status_code}")
except Exception as e:
    st.error(f"Błąd połączenia z backendem: {e}")

if st.button("Powrót do panelu umawiania wizyt"):
    st.switch_page("app.py")
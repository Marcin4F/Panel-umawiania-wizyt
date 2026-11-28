import requests
import streamlit as st
import os

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8000")

st.title("Wyszukaj wizytę")

try:
    response = requests.get(f"{BACKEND_URL}/health", timeout=5)
    if response.status_code == 200:
        st.success("Połączenie z backendem działa poprawnie!")
    else:
        st.error("Błąd połączenia z backendem")
except Exception as e:
    st.error(f"Błąd połączenia z backendem: {e}")

# Pomoc AI w przerobieniu szukania (zamiast szukać tylko po ID, teraz szukanie po frazie)

fraza = st.text_input("Szukaj (lekarz, godzina, specjalizacja, gabinet)").strip().lower()

if not fraza:
    st.info("Wpisz frazę, aby wyszukać wizyty.")
else:
    try:
        res = requests.get(f"{BACKEND_URL}/appointments", timeout=5)
        if res.status_code == 200:
            wyniki = []
            for w in res.json():
                # wszystkie przeszukiwane pola w jednym napisie; gabinet może być pusty (None)
                tekst = f"{w['lekarz']} {w['godzina']} {w['specjalizacja']} {w['gabinet'] or ''}".lower()
                if fraza in tekst:
                    wyniki.append({
                        "ID": w["id"],
                        "Lekarz": w["lekarz"],
                        "Godzina": w["godzina"],
                        "Specjalizacja": w["specjalizacja"],
                        "Gabinet": w["gabinet"],
                        "Dostępna": w["dostepna"],
                    })
            if wyniki:
                st.dataframe(wyniki, hide_index=True)
            else:
                st.info("Brak wizyt pasujących do podanej frazy.")
        else:
            st.error(f"Błąd serwera: {res.status_code}")
    except Exception as e:
        st.error(f"Błąd połączenia z backendem: {e}")

if st.button("Powrót do panelu umawiania wizyt"):
    st.switch_page("app.py")
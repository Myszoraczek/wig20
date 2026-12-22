import base64
from datetime import datetime
from io import BytesIO
from zoneinfo import ZoneInfo
import altair as alt
import pandas as pd
import requests
import streamlit as st
import yfinance as yf
from openpyxl import Workbook

STARE = {"EBP": "SPL", "MDV": "CCC"}  # zapasowe symbole po zmianie nazwy

API = "https://api.github.com/repos/Myszoraczek/wig20/contents/historia.xlsx"

def token():
    try:
        return st.secrets["GITHUB_TOKEN"]
    except Exception:
        return None

def github(metoda, **kw):
    naglowki = {"Authorization": f"Bearer {token()}", "Accept": "application/vnd.github+json"}
    r = requests.request(metoda, API, headers=naglowki, timeout=30, **kw)
    r.raise_for_status()
    return r.json()

def historia():
    zrodlo = "historia.xlsx"
    if token():
        zrodlo = BytesIO(base64.b64decode(github("GET")["content"]))
    return pd.read_excel(zrodlo, sheet_name=None, parse_dates=["Data"])

def do_excela(dane):
    wb = Workbook()
    wb.remove(wb.active)
    for nazwa, df in dane.items():
        ws = wb.create_sheet(nazwa)
        ws.append(["Data", *df.columns, "Zmiana %"])
        for i, (data, r) in enumerate(df.iterrows(), start=2):
            ws.append([data.date(), *[float(x) for x in r], f"=E{i}/E{i-1}-1" if i > 2 else None])
            ws.cell(i, 1).number_format = "yyyy-mm-dd"
            ws.cell(i, 7).number_format = "0.00%"
        ws.column_dimensions["A"].width = 12
    bufor = BytesIO()
    wb.save(bufor)
    return bufor.getvalue()

def zapisz(plik):
    sha = github("GET")["sha"]
    github("PUT", json={"message": "Aktualizacja z aplikacji", "sha": sha,
                        "content": base64.b64encode(plik).decode()})

def biezace(nazwa):
    for s in [nazwa, STARE.get(nazwa)]:
        if not s:
            continue
        try:
            df = yf.Ticker(s + ".WA").history(period="6mo", auto_adjust=False)
        except Exception:
            continue
        if not df.empty:
            df.index = df.index.tz_localize(None).normalize()
            return df.rename(columns={"Open": "Otwarcie", "High": "Maksimum", "Low": "Minimum",
                                      "Close": "Zamknięcie", "Volume": "Wolumen"})
    return None

def pobierz():
    dane, bez_nowych = {}, []
    for nazwa, stare in historia().items():
        df = stare.set_index("Data").drop(columns="Zmiana %", errors="ignore")
        nowe = biezace(nazwa)
        if nowe is None:
            bez_nowych.append(nazwa)
        else:
            df = nowe[df.columns].combine_first(df)
        # sesje bez obrotu to błąd źródła: usuwamy, niczego nie szacujemy
        dane[nazwa] = df[df["Wolumen"] > 0].dropna().sort_index().tail(21)
    return dane, bez_nowych

def analiza(dane, prog_wol):
    dni = sorted(set().union(*[d.index for d in dane.values()]))
    wyniki, braki = [], []
    for nazwa, df in dane.items():
        d = df.reindex(dni)
        c = d["Zamknięcie"]
        if len(dni) < 21 or c.iloc[-4:].isna().any() or d["Wolumen"].iloc[-21:-1].count() < 18:
            braki.append(nazwa)
            continue
        r1 = c.iloc[-1] / c.iloc[-2] - 1
        r3 = c.iloc[-1] / c.iloc[-4] - 1
        wol = d["Wolumen"].iloc[-21:-1].dropna()
        typowy = wol[wol <= 3 * wol.median()].median()
        zmiany = (c / c.shift(1) - 1).iloc[-21:-1].dropna()
        ost = d.iloc[-1]
        zakres = ost["Maksimum"] - ost["Minimum"]
        wyniki.append({"Spółka": nazwa, "Kurs": c.iloc[-1], "r1": r1, "r3": r3,
                       "wol": ost["Wolumen"] / typowy, "odch": r1 / zmiany.std(),
                       "pozycja": (c.iloc[-1] - ost["Minimum"]) / zakres if zakres else 0,
                       "sygnał": r1 <= -0.025 or r3 < -0.05,
                       "panika": r1 < 0 and ost["Wolumen"] >= prog_wol * typowy})
    return dni[-1], wyniki, braki

def mapa(dane, wyniki):
    w_nazwie = {w["Spółka"]: w for w in wyniki}
    kafle = ""
    for nazwa in dane:
        w = w_nazwie.get(nazwa)
        tlo = "#4a5266" if w is None else ("#1f9d63" if w["r1"] >= 0 else "#d0455a")
        ramka = "#f2b93b" if w and w["sygnał"] else tlo
        opis = "brak danych" if w is None else f"{w['r1']:+.1%}".replace(".", ",")
        kafle += (f'<div style="background:{tlo};border:3px solid {ramka};border-radius:12px;'
                  f'padding:8px 2px;text-align:center;color:#fff"><b>{nazwa}</b><br><small>{opis}</small></div>')
    st.markdown(f'<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px">{kafle}</div>',
                unsafe_allow_html=True)

def wykres(df, kurs):
    d = df.tail(20).reset_index()
    d.columns = ["Data", *df.columns]
    d["Dzień"] = d["Data"].dt.strftime("%d.%m")
    d["Kolor"] = ["#1f9d63" if z >= o else "#d0455a" for o, z in zip(d["Otwarcie"], d["Zamknięcie"])]
    baza = alt.Chart(d).encode(x=alt.X("Dzień:O", sort=None, title=None),
                               color=alt.Color("Kolor:N", scale=None))
    skala = alt.Scale(zero=False)
    knoty = baza.mark_rule().encode(y=alt.Y("Minimum:Q", scale=skala, title=None), y2="Maksimum:Q")
    swiece = baza.mark_bar(size=9).encode(y=alt.Y("Otwarcie:Q", scale=skala), y2="Zamknięcie:Q")
    cel = alt.Chart(pd.DataFrame({"cel": [kurs * 1.05]})).mark_rule(
        color="#f2b93b", strokeDash=[6, 4]).encode(y="cel:Q")
    st.altair_chart((knoty + swiece + cel).properties(height=240), width="stretch")
    prev = df["Wolumen"].iloc[-21:-1]
    mediana = prev[prev <= 3 * prev.median()].median()
    slupki = baza.mark_bar(size=9).encode(y=alt.Y("Wolumen:Q", title=None, axis=alt.Axis(format="~s")))
    linia = alt.Chart(pd.DataFrame({"m": [mediana]})).mark_rule(color="#888").encode(y="m:Q")
    st.altair_chart((slupki + linia).properties(height=110), width="stretch")
    st.caption("Żółta linia: cel +5%. Na dole wolumen i jego mediana.")

st.set_page_config(page_title="Skaner WIG20", page_icon="📉")
st.title("Skaner WIG20")
prog = st.number_input("Próg wolumenu (× mediana)", 1.0, 5.0, 1.5, 0.1)

if st.button("Sprawdź giełdę", type="primary", width="stretch"):
    with st.spinner("Pobieram notowania…"):
        dane, bez_nowych = pobierz()
        dzien, wyniki, braki = analiza(dane, prog)
    plik = do_excela(dane)
    if len(bez_nowych) < len(dane):
        if token():
            try:
                zapisz(plik)
                st.success("Historia w pliku zaktualizowana.")
            except Exception as e:
                st.error(f"Nie udało się zapisać historii: {e}")
        else:
            st.warning("Brak GITHUB_TOKEN: historia nie została zapisana na stałe.")
    st.download_button("Pobierz Excel", plik, "historia.xlsx", on_click="ignore")
    teraz = datetime.now(ZoneInfo("Europe/Warsaw"))
    st.write(f"Ostatnia sesja w danych: **{dzien:%d.%m.%Y}**")
    if bez_nowych:
        st.error("Nie pobrano nowych danych (tylko historia z Excela): " + ", ".join(bez_nowych))
    if dzien.date() == teraz.date() and (teraz.hour, teraz.minute) < (17, 15):
        st.warning("Sesja trwa: wolumen jest niepełny.")
    if braki:
        st.warning("Pominięte z powodu braków w danych: " + ", ".join(braki))
    if wyniki:
        rynek = sum(w["r1"] for w in wyniki) / len(wyniki)
        sygnaly = [w for w in wyniki if w["sygnał"]]
        st.subheader("Mapa rynku")
        mapa(dane, wyniki)
        st.subheader(f"Sygnały: {len(sygnaly)}")
        if not sygnaly:
            st.info("Żadna sprawdzona spółka nie spełnia warunku spadku.")
        tak = lambda x: "✅" if x else "❌"
        for w in sorted(sygnaly, key=lambda w: w["r1"]):
            nazwa = w["Spółka"]
            filtry = [(w["odch"] <= -2, f"Nietypowy spadek: {w['odch']:.1f} odchylenia"),
                      (w["panika"], f"Paniczny wolumen: {w['wol']:.2f}× mediany"),
                      (w["pozycja"] >= 0.5, f"Kupujący wracają: kurs w {w['pozycja']:.0%} zakresu dnia")]
            with st.container(border=True):
                lewa, prawa = st.columns([3, 1])
                lewa.markdown(f"### {nazwa}")
                lewa.markdown(f"**{w['Kurs']:.2f} zł** · :red[{w['r1']:+.1%} (1 d) · {w['r3']:+.1%} (3 d)]")
                prawa.metric("Filtry", f"{sum(bool(f) for f, _ in filtry)}/3")
                wykres(dane[nazwa], w["Kurs"])
                for spelniony, opis in filtry:
                    st.write(f"{tak(spelniony)} {opis}")
                st.write(f"Otoczenie: średnia spółek {rynek:+.1%}")
                st.write("❓ Fundamenty i wiadomości: sprawdź ręcznie")
                st.link_button("Wiadomości o spółce", f"https://www.bankier.pl/gielda/notowania/akcje/{nazwa}/wiadomosci")
                st.write(f"Cel +5% od obecnego kursu: {w['Kurs'] * 1.05:.2f} zł (15 sesji)")
        st.subheader("Wszystkie spółki")
        tab = pd.DataFrame(wyniki).sort_values("r1")
        st.dataframe(pd.DataFrame({"Spółka": tab["Spółka"], "Kurs": tab["Kurs"].round(2),
                                   "1 dzień %": (tab["r1"] * 100).round(2),
                                   "3 dni %": (tab["r3"] * 100).round(2),
                                   "Wolumen ×": tab["wol"].round(2)}), hide_index=True)
    st.caption("Dane: Yahoo Finance, mogą być opóźnione lub błędne. To nie jest rekomendacja.")

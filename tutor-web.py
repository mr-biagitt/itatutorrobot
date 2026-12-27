import io
import os
import re
import requests
import streamlit as st
from google import genai
from google.genai import types
from PIL import Image
from pypdf import PdfReader
from streamlit_paste_button import paste_image_button

# ================= CONFIGURAZIONE =================
MODELLO_OCR = "gemini-4-hydrogen"
MODELLO_TEORIA = "gemini-4-neon"
MODELLO_CALCOLO = "gemini-4-carbon"

PERCORSO_MATERIE = os.getenv(
    "PERCORSO_MATERIE",
    r"C:\Users\mr_Biagitt\OneDrive\Documents\_UNI-ECampus\MATERIE",
)

MATERIE = {
    "Ricerca Operativa": "RICERCA OPERATIVA.pdf",
    "Misure meccaniche e termiche": "MISURE MECCANICHE E TERMICHE.pdf",
    "Automazione Industriale": "AUTOMAZIONE INDUSTRIALE.pdf",
    "Sistemi Gestione dei Dati": "SISTEMI PER LA GESTIONE DEI DATI.pdf",
    "Reti di Telecomunicazioni": "RETI TELECOMUNICAZIONI.pdf",
    "Ingegneria del Software": "INGEGNERIA DEL SOFTWARE.pdf",
}

REGOLE_ANTI_LATEX = """
REGOLE DI FORMATTAZIONE VISIVA (TASSATIVE):
1. DIVIETO ASSOLUTO DI LATEX: Non usare MAI i simboli $, \\, ^, _, \\ge, \\le, \\in, \\sum, \\emptyset.
2. Scrivi in modo discorsivo e leggibile: ">=" e "<=", "appartiene a", "insieme vuoto", x1, x2, cT, "infinito".
3. Domanda chiusa: spiegazione breve (max 3-4 righe o 3 punti). Domanda aperta: spiegazione completa.
"""
# ==================================================

st.set_page_config(page_title="AI PDF Tutor", page_icon="📘", layout="wide")


def get_secret(nome: str) -> str:
    try:
        if nome in st.secrets:
            return str(st.secrets[nome]).strip()
    except Exception:
        pass
    return os.getenv(nome, "").strip()


def get_materia_url(materia: str) -> str:
    try:
        urls = st.secrets["MATERIE_URLS"]
    except Exception:
        return ""
    try:
        if materia in urls:
            return str(urls[materia]).strip()
        target = materia.strip().lower()
        for k, v in dict(urls).items():
            if str(k).strip().lower() == target:
                return str(v).strip()
    except Exception:
        return ""
    return ""


@st.cache_data(show_spinner=False, ttl=86400)
def scarica_pdf_da_url(url: str) -> bytes:
    session = requests.Session()
    headers = {"User-Agent": "Mozilla/5.0"}
    resp = session.get(url, headers=headers, timeout=60, allow_redirects=True)
    resp.raise_for_status()
    data = resp.content
    if data.startswith(b"%PDF"):
        return data

    if "drive.google.com" in url and "id=" in url:
        file_id = url.split("id=", 1)[1].split("&", 1)[0]
        confirm_url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"
        resp2 = session.get(confirm_url, headers=headers, timeout=60, allow_redirects=True)
        resp2.raise_for_status()
        if resp2.content.startswith(b"%PDF"):
            return resp2.content

    raise ValueError("Il link non ha restituito un PDF valido (controlla permessi Drive o conferma download).")


def verifica_password() -> bool:
    app_password = get_secret("APP_PASSWORD")
    if not app_password:
        st.error("APP_PASSWORD non configurata in Streamlit Secrets.")
        return False

    if st.session_state.get("autenticato"):
        return True

    st.title("🔐 Accesso AI PDF Tutor")
    with st.form("login_form"):
        pwd = st.text_input("Password", type="password")
        submit = st.form_submit_button("Entra")
    if submit:
        if pwd == app_password:
            st.session_state["autenticato"] = True
            st.rerun()
        else:
            st.error("Password non valida.")
    return False


def risolvi_percorso_pdf(nome_file: str) -> str:
    return nome_file if os.path.isabs(nome_file) else os.path.join(PERCORSO_MATERIE, nome_file)


@st.cache_data(show_spinner=False)
def estrai_pdf_da_bytes(pdf_bytes: bytes):
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pagine = []
    for i, pagina in enumerate(reader.pages):
        testo = pagina.extract_text()
        if testo:
            pagine.append({
                "num": i + 1,
                "testo_originale": testo,
                "testo_pulito": " ".join(testo.split()).lower(),
            })

    capitoli = {}
    if reader.outline:
        destinazioni = []

        def raccogli(items):
            for it in items:
                if isinstance(it, list):
                    raccogli(it)
                else:
                    destinazioni.append(it)

        raccogli(reader.outline)
        for dest in destinazioni:
            titolo = getattr(dest, "title", None)
            if titolo:
                m = re.search(r"\((\d+)\)", titolo)
                if m:
                    try:
                        cap_num = int(m.group(1))
                        pag_num = reader.get_page_number(dest.page) + 1
                        capitoli[cap_num] = {"start": pag_num, "end": len(reader.pages)}
                    except Exception:
                        pass
        chiavi = sorted(capitoli.keys())
        for i in range(len(chiavi) - 1):
            capitoli[chiavi[i]]["end"] = capitoli[chiavi[i + 1]]["start"] - 1

    return pagine, capitoli


def trova_pagine_rilevanti(pagine, input_utente: str, max_pagine=8, pag_da=None, pag_a=None):
    righe = [r.strip() for r in input_utente.split("\n") if r.strip()]
    if not righe:
        return pagine[:max_pagine]

    domanda_text = righe[0].lower()
    opzioni_text = [r.lower() for r in righe[1:]]
    parole = re.findall(r"\b\w{4,}\b", domanda_text)
    parole_uniq = set(parole)
    coppie = [f"{parole[i]} {parole[i + 1]}" for i in range(len(parole) - 1)]

    punteggi = []
    for p in pagine:
        if pag_da is not None and p["num"] < pag_da:
            continue
        if pag_a is not None and p["num"] > pag_a:
            continue
        score = 0
        tp = p["testo_pulito"]
        for w in parole_uniq:
            score += tp.count(w) * 2
        for c in coppie:
            if c in tp:
                score += 20
        for opz in opzioni_text:
            opz_p = " ".join(opz.split())
            if len(opz_p) > 20:
                score += 50 if opz_p in tp else (10 if opz_p[: len(opz_p) // 2] in tp else 0)
            else:
                for w in set(re.findall(r"\b\w{4,}\b", opz_p)):
                    score += tp.count(w)
        punteggi.append((score, p))

    punteggi.sort(key=lambda x: x[0], reverse=True)
    migliori = [p for sc, p in punteggi[:max_pagine] if sc > 0]
    return migliori if migliori else [p[1] for p in punteggi[:max_pagine]]


def elabora_domanda(client, domanda: str, pagine, pag_da=None, pag_a=None, usa_carbon=False, usa_math=False):
    pagine_filtrate = trova_pagine_rilevanti(
        pagine,
        domanda,
        max_pagine=10 if (usa_carbon or usa_math) else 6,
        pag_da=pag_da,
        pag_a=pag_a,
    )
    testo_ristretto = "".join(
        f"\n--- PAGINA {p['num']} ---\n{p['testo_originale']}\n" for p in pagine_filtrate
    )

    if usa_math:
        modello, temp = MODELLO_CALCOLO, 0.2
        prompt = (
            f"Risolvi l'esercizio passo-passo.\n{REGOLE_ANTI_LATEX}\n"
            "OPZIONE_ESATTA: [...]\nRISPOSTA: [...]\nCITAZIONE: [...]\n"
            f"Frammenti: {testo_ristretto}\nEsercizio: {domanda}"
        )
    elif usa_carbon:
        modello, temp = MODELLO_CALCOLO, 0.2
        prompt = (
            f"Analizza con deduzione logica.\n{REGOLE_ANTI_LATEX}\n"
            "OPZIONE_ESATTA: [...]\nRISPOSTA: [...]\nCITAZIONE: [...]\n"
            f"Frammenti: {testo_ristretto}\nDomanda: {domanda}"
        )
    else:
        modello, temp = MODELLO_TEORIA, 0.0
        prompt = (
            f"Estrai la risposta dai frammenti. Se assente scrivi SOLO FALLBACK_CARBON.\n{REGOLE_ANTI_LATEX}\n"
            "OPZIONE_ESATTA: [...]\nRISPOSTA: [...]\nCITAZIONE: [...]\n"
            f"Frammenti: {testo_ristretto}\nDomanda: {domanda}"
        )

    try:
        resp = client.models.generate_content(
            model=modello,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=temp),
        )
        testo = (resp.text or "").strip()
        modello_usato = modello

        if not usa_math and not usa_carbon and ("FALLBACK_CARBON" in testo or "FALLBACK_ARGON" in testo):
            resp_fb = client.models.generate_content(
                model=MODELLO_CALCOLO,
                contents=(
                    f"Fallback logico.\n{REGOLE_ANTI_LATEX}\n"
                    "OPZIONE_ESATTA: [...]\nRISPOSTA: [...]\nCITAZIONE: [...]\n"
                    f"Frammenti: {testo_ristretto}\nDomanda: {domanda}"
                ),
                config=types.GenerateContentConfig(temperature=0.2),
            )
            testo = (resp_fb.text or "").strip()
            modello_usato = f"{MODELLO_CALCOLO} (fallback)"

        return testo, modello_usato
    except Exception as e:
        return f"Errore durante la chiamata IA: {e}", "errore"


def render_risposta(testo_risposta: str, domanda: str, modello_usato: str):
    st.caption(f"Modello: {modello_usato}")
    if "OPZIONE_ESATTA:" in testo_risposta and "RISPOSTA:" in testo_risposta and "CITAZIONE:" in testo_risposta:
        parti = testo_risposta.split("RISPOSTA:", 1)
        opz = parti[0].replace("OPZIONE_ESATTA:", "").strip()
        sub_parti = parti[1].split("CITAZIONE:", 1)
        spieg = sub_parti[0].strip()
        cit = sub_parti[1].strip()

        st.markdown(f"**Opzione / Esito:** {opz}")
        st.markdown(f"**Domanda:**\n\n{domanda}")
        st.markdown(f"**Spiegazione:**\n\n{spieg}")
        st.markdown(f"**Dal testo:** {cit}")
    else:
        st.markdown(f"**Domanda:**\n\n{domanda}")
        st.markdown(testo_risposta)


def main():
    if not verifica_password():
        return

    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        st.error("GEMINI_API_KEY non configurata in Streamlit Secrets.")
        return

    client = genai.Client(api_key=api_key)

    with st.sidebar:
        st.header("Materia e filtri")
        materia = st.selectbox("Materia", list(MATERIE.keys()))
        uploaded_pdf = st.file_uploader("Override manuale PDF (opzionale)", type=["pdf"])
        capitolo_txt = st.text_input("Capitolo (opzionale)")
        forza_carbon = st.checkbox("Forza Carbon (salta Neon)")
        modalita_math = st.checkbox("Modalita Math (passaggi)")
        if st.button("Esci"):
            st.session_state["autenticato"] = False
            st.rerun()

    pdf_bytes = None
    nome_atteso = MATERIE[materia]
    percorso_locale = risolvi_percorso_pdf(nome_atteso)
    url_materia = get_materia_url(materia)

    if uploaded_pdf is not None:
        pdf_bytes = uploaded_pdf.getvalue()
        st.caption("Fonte PDF: upload manuale")
    elif os.path.exists(percorso_locale):
        with open(percorso_locale, "rb") as f:
            pdf_bytes = f.read()
        st.caption(f"Fonte PDF: locale ({nome_atteso})")
    elif url_materia:
        try:
            with st.spinner(f"Scaricamento automatico di {materia}..."):
                pdf_bytes = scarica_pdf_da_url(url_materia)
            st.caption("Fonte PDF: cloud (cache)")
        except Exception as e:
            st.warning(f"Download automatico fallito per {materia}: {e}")
    else:
        st.warning(
            f"PDF non trovato in locale ({nome_atteso}) e nessun link configurato in Secrets[MATERIE_URLS]."
        )

    pagine_documento = []
    capitoli = {}
    if pdf_bytes:
        pagine_documento, capitoli = estrai_pdf_da_bytes(pdf_bytes)

    pag_da = pag_a = None
    if capitolo_txt.strip().isdigit():
        cap_num = int(capitolo_txt.strip())
        if cap_num in capitoli:
            pag_da = capitoli[cap_num]["start"]
            pag_a = capitoli[cap_num]["end"]
            st.caption(f"Filtro attivo: Capitolo {cap_num} (pagine {pag_da}-{pag_a})")

    st.title("AI PDF Tutor")
    tab_testo, tab_foto = st.tabs(["Domande (Multi-blocco)", "Foto / Screenshot (OCR)"])

    with tab_testo:
        testo_domande = st.text_area(
            "Incolla una o piu domande (lascia una riga vuota tra una e l'altra)",
            height=220,
        )
        if st.button("Invia domande", type="primary", disabled=not pagine_documento):
            blocchi = [b.strip() for b in re.split(r"\n\s*\n", testo_domande.strip()) if b.strip()]
            for blocco in blocchi:
                with st.spinner("Analisi in corso..."):
                    risp, mod = elabora_domanda(
                        client,
                        blocco,
                        pagine_documento,
                        pag_da=pag_da,
                        pag_a=pag_a,
                        usa_carbon=forza_carbon,
                        usa_math=modalita_math,
                    )
                with st.container(border=True):
                    render_risposta(risp, blocco, mod)

    with tab_foto:
        col_paste, col_up = st.columns(2)
        with col_paste:
            st.caption("Da PC: Win+Shift+S, clicca qui e premi Ctrl+V")
            paste_result = paste_image_button(
                label="Incolla screenshot (Ctrl+V)",
                key="paste_ocr",
            )
        with col_up:
            st.caption("Oppure carica file")
            img_file = st.file_uploader(
                "Carica screenshot domanda o esercizio",
                type=["png", "jpg", "jpeg"],
                label_visibility="collapsed",
            )

        if paste_result.image_data is not None:
            st.session_state["img_ocr"] = paste_result.image_data.convert("RGB")
            st.session_state["img_ocr_fonte"] = "Appunti (Ctrl+V)"
        elif img_file is not None:
            st.session_state["img_ocr"] = Image.open(img_file).convert("RGB")
            st.session_state["img_ocr_fonte"] = "File caricato"

        img = st.session_state.get("img_ocr")
        if img is not None:
            col_img, col_btn = st.columns([3, 1])
            with col_img:
                st.image(img, caption=st.session_state.get("img_ocr_fonte", "Screenshot"), use_container_width=True)
            with col_btn:
                if st.button("Pulisci foto"):
                    st.session_state.pop("img_ocr", None)
                    st.session_state.pop("img_ocr_fonte", None)
                    st.rerun()

        if st.button("Leggi e risolvi", type="primary", disabled=(img is None or not pagine_documento)):
            prompt_ocr = (
                "Trascrivi fedelmente tutto il testo di questo esercizio matematico o domanda e le sue opzioni. "
                "Scrivi matrici o formule in modo chiaro come testo senza commenti o LaTeX."
                if modalita_math
                else "Trascrivi fedelmente tutto il testo di questa domanda a risposta multipla e le sue opzioni. "
                "Non aggiungere intestazioni, commenti o formattazioni markdown extra. Solo il testo puro."
            )
            try:
                with st.spinner(f"Lettura OCR ({MODELLO_OCR})..."):
                    response_ocr = client.models.generate_content(
                        model=MODELLO_OCR,
                        contents=[img, prompt_ocr],
                    )
                testo_completo = (response_ocr.text or "").strip()
            except Exception as e:
                st.error(f"Errore OCR: {e}")
                testo_completo = ""

            if testo_completo:
                blocchi = re.split(r"\n\s*(?:\-\-\-\s*\n\s*)?(?=\*?\*?\d{1,3}\.\s)", testo_completo)
                blocchi = [d.strip() for d in blocchi if len(d.strip()) > 15] or [testo_completo]

                for blocco in blocchi:
                    with st.spinner("Analisi in corso..."):
                        risp, mod = elabora_domanda(
                            client,
                            blocco,
                            pagine_documento,
                            pag_da=pag_da,
                            pag_a=pag_a,
                            usa_carbon=forza_carbon,
                            usa_math=modalita_math,
                        )
                    with st.container(border=True):
                        render_risposta(risp, blocco, mod)


if __name__ == "__main__":
    main()

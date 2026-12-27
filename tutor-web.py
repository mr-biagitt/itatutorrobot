import io
import os
import re
import requests
import streamlit as st
from google import genai
from google.genai import types
from PIL import Image
from pypdf import PdfReader

# ================= CONFIGURAZIONE =================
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

    raise ValueError("Il link non ha restituito un PDF valido.")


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


def trova_pagine_rilevanti(pagine, query_testo: str, max_pagine=5, pag_da=None, pag_a=None):
    if not pagine:
        return []
    righe = [r.strip() for r in query_testo.split("\n") if r.strip()]
    if not righe:
        return pagine[:max_pagine]

    domanda_text = righe[0].lower()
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
        punteggi.append((score, p))

    punteggi.sort(key=lambda x: x[0], reverse=True)
    migliori = [p for sc, p in punteggi[:max_pagine] if sc > 0]
    return migliori if migliori else [p[1] for p in punteggi[:max_pagine]]


def riduci_immagine(img: Image.Image, lato_max: int = 1280) -> Image.Image:
    rgb = img.convert("RGB")
    w, h = rgb.size
    if max(w, h) <= lato_max:
        return rgb
    scala = lato_max / float(max(w, h))
    return rgb.resize((int(w * scala), int(h * scala)), Image.Resampling.LANCZOS)


def genera_risposta_chat(
    client,
    prompt_utente: str,
    immagini: list[Image.Image],
    pagine,
    pag_da=None,
    pag_a=None,
    usa_carbon=False,
    usa_math=False,
    modalita_rapida=True,
):
    query_ricerca = prompt_utente if prompt_utente.strip() else "esercizio domanda teoria"
    max_p = 4 if (modalita_rapida and not usa_carbon and not usa_math) else (8 if (usa_carbon or usa_math) else 6)
    pagine_filtrate = trova_pagine_rilevanti(pagine, query_ricerca, max_pagine=max_p, pag_da=pag_da, pag_a=pag_a)

    # Tronca ogni pagina per ridurre i token in ingresso e velocizzare la risposta
    testo_ristretto = "".join(
        f"\n--- PAGINA {p['num']} ---\n{p['testo_originale'][:1800]}\n" for p in pagine_filtrate
    )

    if usa_math:
        modello, temp = MODELLO_CALCOLO, 0.2
        istruzioni = "Risolvi l'esercizio passo-passo con calcoli chiari."
    elif usa_carbon:
        modello, temp = MODELLO_CALCOLO, 0.2
        istruzioni = "Analizza con deduzione logica rigorosa."
    else:
        modello, temp = MODELLO_TEORIA, 0.0
        istruzioni = "Rispondi in modo diretto usando i frammenti. Se manca il dato o serve calcolo complesso, scrivi SOLO FALLBACK_CARBON."

    contenuti = [
        f"{istruzioni}\n{REGOLE_ANTI_LATEX}\nFrammenti PDF:\n{testo_ristretto}\nRichiesta:\n{prompt_utente or 'Risolvi la domanda nello screenshot.'}"
    ]
    contenuti.extend(immagini)

    resp = client.models.generate_content(
        model=modello,
        contents=contenuti,
        config=types.GenerateContentConfig(temperature=temp),
    )
    testo = (resp.text or "").strip()
    modello_usato = modello

    if not modalita_rapida and not usa_math and not usa_carbon and ("FALLBACK_CARBON" in testo or "FALLBACK_ARGON" in testo):
        contenuti_fb = [
            f"Fallback logico.\n{REGOLE_ANTI_LATEX}\nFrammenti PDF:\n{testo_ristretto}\nRichiesta:\n{prompt_utente or 'Risolvi la domanda nello screenshot.'}",
            *immagini,
        ]
        resp_fb = client.models.generate_content(
            model=MODELLO_CALCOLO,
            contents=contenuti_fb,
            config=types.GenerateContentConfig(temperature=0.2),
        )
        testo = (resp_fb.text or "").strip()
        modello_usato = f"{MODELLO_CALCOLO} (fallback)"

    return testo, modello_usato


def main():
    if not verifica_password():
        return

    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        st.error("GEMINI_API_KEY non configurata in Streamlit Secrets.")
        return

    client = genai.Client(api_key=api_key)

    if "messaggi_chat" not in st.session_state:
        st.session_state["messaggi_chat"] = []

    with st.sidebar:
        st.header("Materia e filtri")
        materia = st.selectbox("Materia", list(MATERIE.keys()))
        uploaded_pdf = st.file_uploader("Override manuale PDF (opzionale)", type=["pdf"])
        capitolo_txt = st.text_input("Capitolo (opzionale)")
        modalita_rapida = st.checkbox("Risposta veloce (1 passaggio)", value=True)
        forza_carbon = st.checkbox("Forza Carbon (salta Neon)")
        modalita_math = st.checkbox("Modalita Math (passaggi)")
        col_a, col_b = st.columns(2)
        with col_a:
            if st.button("Pulisci chat"):
                st.session_state["messaggi_chat"] = []
                st.rerun()
        with col_b:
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
            with st.spinner(f"Caricamento {materia}..."):
                pdf_bytes = scarica_pdf_da_url(url_materia)
            st.caption("Fonte PDF: cloud (cache)")
        except Exception as e:
            st.warning(f"Download automatico fallito per {materia}: {e}")
    else:
        st.warning(f"PDF non trovato ({nome_atteso}) e nessun link in Secrets[MATERIE_URLS].")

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

    for msg in st.session_state["messaggi_chat"]:
        with st.chat_message(msg["role"]):
            for img_bytes in msg.get("images", []):
                st.image(img_bytes, width=420)
            if msg.get("content"):
                st.markdown(msg["content"])
            if msg.get("meta"):
                st.caption(msg["meta"])

    input_chat = st.chat_input(
        "Scrivi qui o incolla screenshot (Ctrl+V) e premi Invio...",
        accept_file="multiple",
        file_type=["png", "jpg", "jpeg"],
        disabled=not pagine_documento,
    )

    if input_chat is not None:
        testo_utente = (input_chat.text or "").strip()
        file_allegati = list(input_chat.files or [])

        immagini_pil = []
        anteprime_bytes = []
        for f in file_allegati:
            raw = f.getvalue()
            anteprime_bytes.append(raw)
            immagini_pil.append(riduci_immagine(Image.open(io.BytesIO(raw))))

        st.session_state["messaggi_chat"].append({
            "role": "user",
            "content": testo_utente,
            "images": anteprime_bytes,
        })

        with st.chat_message("user"):
            for raw in anteprime_bytes:
                st.image(raw, width=420)
            if testo_utente:
                st.markdown(testo_utente)

        with st.chat_message("assistant"):
            with st.spinner("Sto pensando..."):
                try:
                    risposta, modello_usato = genera_risposta_chat(
                        client=client,
                        prompt_utente=testo_utente,
                        immagini=immagini_pil,
                        pagine=pagine_documento,
                        pag_da=pag_da,
                        pag_a=pag_a,
                        usa_carbon=forza_carbon,
                        usa_math=modalita_math,
                        modalita_rapida=modalita_rapida,
                    )
                except Exception as e:
                    risposta = f"Errore durante la risposta: {e}"
                    modello_usato = "errore"

            st.markdown(risposta)
            meta = f"Modello: {modello_usato} · Materia: {materia}"
            st.caption(meta)

        st.session_state["messaggi_chat"].append({
            "role": "assistant",
            "content": risposta,
            "meta": meta,
        })


if __name__ == "__main__":
    main()

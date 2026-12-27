import html
import io
import os
import re

import streamlit as st
from google import genai
from google.genai import types
from PIL import Image
from pypdf import PdfReader

st.set_page_config(page_title="AI PDF Tutor", page_icon="📘", layout="wide")

MODELLO_OCR = "gemini-4-hydrogen"
MODELLO_TEORIA = "gemini-4-neon"
MODELLO_CALCOLO = "gemini-4-carbon"

# Elenco materie (identico al tuo script)
MATERIE = {
    "📘 Ricerca Operativa": "RICERCA OPERATIVA.pdf",
    "📙 Misure meccaniche e termiche": "MISURE MECCANICHE E TERMICHE.pdf",
    "📗 Automazione Industriale": "AUTOMAZIONE INDUSTRIALE.pdf",
    "📒 Sistemi Gestione dei Dati": "SISTEMI PER LA GESTIONE DEI DATI.pdf",
    "📡 Reti di Telecomunicazioni": "RETI TELECOMUNICAZIONI.pdf",
    "🖥 Ingegneria del Software": "INGEGNERIA DEL SOFTWARE.pdf",
}

REGOLE_ANTI_LATEX = """
REGOLE DI FORMATTAZIONE VISIVA (TASSATIVE):
1. DIVIETO ASSOLUTO DI LATEX: Non usare MAI i simboli $, \\, ^, _, \\ge, \\le, \\in, \\sum, \\emptyset.
2. Scrivi in modo discorsivo e leggibile per un umano.
   - Invece di \\ge o \\le, usa ">=" e "<=".
   - Invece di \\in, scrivi "appartiene a".
   - Invece di \\emptyset, scrivi "insieme vuoto".
   - Invece di x_1, x_2, scrivi semplicemente x1, x2.
   - Invece di c^T, scrivi cT.
3. LUNGHEZZA DELLA SPIEGAZIONE (IMPORTANTE):
   - Se la domanda è A RISPOSTA CHIUSA (presenta opzioni di scelta), la sezione RISPOSTA deve essere BREVE E DIRETTA (massimo 3-4 righe o 3 punti sintetici).
   - Se la domanda è A RISPOSTA APERTA (senza opzioni), fornisci pure una spiegazione completa e dettagliata.
"""


def get_secret(name: str, default: str = "") -> str:
    try:
        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except Exception:
        pass
    val = os.getenv(name, "").strip()
    return val if val else default


def check_auth() -> bool:
    expected_pw = get_secret("APP_PASSWORD")
    if not expected_pw:
        st.error("Configura APP_PASSWORD in Streamlit Secrets (Settings -> Secrets) prima di pubblicare.")
        return False

    if st.session_state.get("auth_ok"):
        return True

    st.title("🔐 Accesso AI PDF Tutor")
    pw = st.text_input("Password di accesso", type="password")
    if st.button("Entra", type="primary"):
        if pw == expected_pw:
            st.session_state["auth_ok"] = True
            st.rerun()
        st.error("Password non valida.")
    return False


def risolvi_percorso_pdf(nome_file: str, cartella_materie: str) -> str:
    if os.path.isabs(nome_file):
        return nome_file
    if cartella_materie:
        return os.path.join(cartella_materie, nome_file)
    return nome_file


@st.cache_data(show_spinner=False)
def estrai_pagine_pdf_bytes(file_bytes: bytes):
    reader = PdfReader(io.BytesIO(file_bytes))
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

        def estrai_destinazioni(outline_items):
            for item in outline_items:
                if isinstance(item, list):
                    estrai_destinazioni(item)
                else:
                    destinazioni.append(item)

        estrai_destinazioni(reader.outline)

        for dest in destinazioni:
            if hasattr(dest, "title") and dest.title:
                match = re.search(r"\((\d+)\)", dest.title)
                if match:
                    try:
                        cap_num = int(match.group(1))
                        page_num = reader.get_page_number(dest.page) + 1
                        capitoli[cap_num] = {"start": page_num, "end": len(reader.pages)}
                    except Exception:
                        pass

        if capitoli:
            chiavi_ordinate = sorted(capitoli.keys())
            for i in range(len(chiavi_ordinate) - 1):
                cap_corrente = chiavi_ordinate[i]
                cap_successivo = chiavi_ordinate[i + 1]
                capitoli[cap_corrente]["end"] = capitoli[cap_successivo]["start"] - 1

    return pagine, capitoli, len(reader.pages)


def trova_pagine_rilevanti(pagine, input_utente: str, max_pagine: int = 10, pag_da=None, pag_a=None):
    righe = [r.strip() for r in input_utente.split("\n") if r.strip()]
    if not righe:
        return pagine[:max_pagine]

    domanda_text = righe[0].lower()
    opzioni_text = [r.lower() for r in righe[1:]]

    parole_domanda = re.findall(r"\b\w{4,}\b", domanda_text)
    parole_chiave_uniche = set(parole_domanda)
    coppie_parole = [f"{parole_domanda[i]} {parole_domanda[i + 1]}" for i in range(len(parole_domanda) - 1)]

    punteggi = []
    for p in pagine:
        if pag_da is not None and p["num"] < pag_da:
            continue
        if pag_a is not None and p["num"] > pag_a:
            continue

        punteggio = 0
        testo_pulito = p["testo_pulito"]

        for parola in parole_chiave_uniche:
            punteggio += testo_pulito.count(parola) * 2
        for coppia in coppie_parole:
            if coppia in testo_pulito:
                punteggio += 20

        for opzione in opzioni_text:
            opzione_pulita = " ".join(opzione.split())
            if len(opzione_pulita) > 20:
                if opzione_pulita in testo_pulito:
                    punteggio += 50
                else:
                    meta = len(opzione_pulita) // 2
                    if opzione_pulita[:meta] in testo_pulito:
                        punteggio += 10
            else:
                for parola in set(re.findall(r"\b\w{4,}\b", opzione_pulita)):
                    punteggio += testo_pulito.count(parola)

        punteggi.append((punteggio, p))

    punteggi.sort(key=lambda x: x[0], reverse=True)
    migliori = [p for score, p in punteggi[:max_pagine] if score > 0]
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
        f"\n\n--- INIZIO PAGINA {p['num']} ---\n{p['testo_originale']}\n" for p in pagine_filtrate
    )

    if usa_math:
        nome_modello = MODELLO_CALCOLO
        label_modello = "GEMINI 4 CARBON (Math)"
        prompt = f"""
        Sei un professore universitario di ingegneria e matematica. RISOLVI l'esercizio calcolando il risultato.
        Usa i frammenti di documento forniti SOLO come riferimento.
        Svolgi i calcoli passo-passo.

        {REGOLE_ANTI_LATEX}
        - Disegna le matrici in formato TESTO SEMPLICE (usando parentesi quadre e incolonnando con spazi).
        - CRITICITÀ SULLE OPZIONI: Se il tuo risultato NON è tra le opzioni e c'è "Nessuna delle opzioni", selezionala.

        Formattazione esatta obbligatoria:
        OPZIONE_ESATTA: [Copia e incolla l'opzione esatta]
        RISPOSTA: [Mostra i passaggi matematici]
        CITAZIONE: [Citazione testo o "Calcolo matematico indipendente"]

        Frammenti: {testo_ristretto}
        Esercizio: {domanda}
        """
    elif usa_carbon:
        nome_modello = MODELLO_CALCOLO
        label_modello = "GEMINI 4 CARBON"
        prompt = f"""
        Sei un assistente ingegneristico avanzato. Trova la risposta basandoti sui frammenti usando deduzione logica.

        {REGOLE_ANTI_LATEX}
        CRITICITÀ: Se il risultato non quadra, scegli "Nessuna delle opzioni" se presente.

        Formattazione esatta obbligatoria:
        OPZIONE_ESATTA: [Copia e incolla qui l'opzione corretta]
        RISPOSTA: [Spiega il ragionamento logico]
        CITAZIONE: [Copia qui la frase esatta]

        Frammenti: {testo_ristretto}
        Domanda: {domanda}
        """
    else:
        nome_modello = MODELLO_TEORIA
        label_modello = "GEMINI 4 NEON"
        prompt = f"""
        Sei un estrattore di risposte veloce e preciso. Trova l'opzione corretta basandoti sui frammenti.

        {REGOLE_ANTI_LATEX}

        REGOLA DI ESCALATION: Se l'informazione è del tutto assente, scrivi SOLO la parola: FALLBACK_CARBON

        OPZIONE_ESATTA: [Copia e incolla qui l'opzione corretta]
        RISPOSTA: [Spiega brevemente]
        CITAZIONE: [Copia qui la frase ESATTA]

        Frammenti: {testo_ristretto}
        Domanda: {domanda}
        """

    temp = 0.2 if (usa_carbon or usa_math) else 0.0
    resp = client.models.generate_content(
        model=nome_modello,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=temp),
    )
    testo_risposta = (resp.text or "").strip()

    if not usa_carbon and not usa_math and ("FALLBACK_CARBON" in testo_risposta or "FALLBACK_ARGON" in testo_risposta):
        return elabora_domanda(
            client,
            domanda,
            pagine,
            pag_da=pag_da,
            pag_a=pag_a,
            usa_carbon=True,
            usa_math=False,
        )

    return testo_risposta, label_modello


def render_risposta(testo_risposta: str, domanda: str, label_modello: str):
    st.caption(f"Modello: {label_modello}")
    if "OPZIONE_ESATTA:" in testo_risposta and "RISPOSTA:" in testo_risposta and "CITAZIONE:" in testo_risposta:
        parti = testo_risposta.split("RISPOSTA:", 1)
        opzione_esatta = parti[0].replace("OPZIONE_ESATTA:", "").strip()
        sub_parti = parti[1].split("CITAZIONE:", 1)
        spiegazione = sub_parti[0].strip()
        citazione_esatta = sub_parti[1].strip()

        domanda_evidenziata = html.escape(domanda)
        parole_opzione = opzione_esatta.split()
        if parole_opzione:
            pattern = r"(?<!\S)" + r"\s+".join(re.escape(p) for p in parole_opzione) + r"(?!\S)"
            matches = list(re.finditer(pattern, domanda, flags=re.IGNORECASE))
            if matches:
                match_scelto = matches[-1]
                for m in matches:
                    start_of_line = domanda.rfind("\n", 0, m.start())
                    line_prefix = domanda[start_of_line + 1 : m.start()].strip()
                    resto_riga = domanda[
                        m.end() : domanda.find("\n", m.end()) if domanda.find("\n", m.end()) != -1 else len(domanda)
                    ].strip()
                    if line_prefix in ["[]", "[ ]", "()", "( )", "-"]:
                        match_scelto = m
                        break
                    if not line_prefix and not resto_riga:
                        match_scelto = m

                inizio, fine = match_scelto.start(), match_scelto.end()
                domanda_evidenziata = (
                    f"{html.escape(domanda[:inizio])}"
                    f"<mark><b>✓ {html.escape(domanda[inizio:fine])}</b></mark>"
                    f"{html.escape(domanda[fine:])}"
                )
            else:
                domanda_evidenziata += f"<br><br><b>✓ L'IA ha scelto: {html.escape(opzione_esatta)}</b>"

        st.markdown(f"**Domanda e risposta**\n\n{domanda_evidenziata}", unsafe_allow_html=True)
        st.markdown(f"**Spiegazione**\n\n{html.escape(spiegazione)}")
        st.markdown(f"**Dal PDF**\n\n{html.escape(citazione_esatta)}")
    else:
        st.write(testo_risposta)


if not check_auth():
    st.stop()

api_key = get_secret("GEMINI_API_KEY")
if not api_key:
    st.error("Manca GEMINI_API_KEY in Streamlit Secrets (Settings -> Secrets) o nelle variabili d'ambiente.")
    st.stop()

client = genai.Client(api_key=api_key)
cartella_materie = get_secret("PERCORSO_MATERIE")

with st.sidebar:
    st.header("📚 Materia e filtri")
    materia_scelta = st.selectbox("Materia", ["(Carica PDF da browser)"] + list(MATERIE.keys()))
    pdf_upload = st.file_uploader("Carica PDF", type=["pdf"])

    capitolo_txt = st.text_input("Capitolo (opzionale)", value="")
    capitolo_scelto = int(capitolo_txt) if capitolo_txt.strip().isdigit() else None

    forza_carbon = st.checkbox("🧠 Forza Carbon (salta Neon)", value=False)
    modalita_math = st.checkbox("🧮 Modalità Math (passaggi)", value=False)

    if st.button("Esci"):
        st.session_state["auth_ok"] = False
        st.rerun()

pagine_documento = []
indice_capitoli = {}
nome_materia_attiva = ""

if pdf_upload is not None:
    nome_materia_attiva = pdf_upload.name
    pagine_documento, indice_capitoli, tot_pag = estrai_pagine_pdf_bytes(pdf_upload.getvalue())
    st.success(f"Caricato **{nome_materia_attiva}** ({len(pagine_documento)}/{tot_pag} pagine)")
elif materia_scelta in MATERIE:
    nome_materia_attiva = materia_scelta
    percorso_pdf = risolvi_percorso_pdf(MATERIE[materia_scelta], cartella_materie)
    if os.path.exists(percorso_pdf):
        with open(percorso_pdf, "rb") as f:
            pagine_documento, indice_capitoli, tot_pag = estrai_pagine_pdf_bytes(f.read())
        st.success(f"**{nome_materia_attiva}** ({len(pagine_documento)}/{tot_pag} pagine)")
    else:
        st.warning(
            f"PDF locale non trovato (`{percorso_pdf}`). Su hosting cloud carica il PDF con l'uploader nella barra laterale."
        )
else:
    st.info("Seleziona una materia o carica un PDF dalla barra laterale.")

pag_da = pag_a = None
if capitolo_scelto and indice_capitoli and capitolo_scelto in indice_capitoli:
    pag_da = indice_capitoli[capitolo_scelto]["start"]
    pag_a = indice_capitoli[capitolo_scelto]["end"]
    st.caption(f"Filtro capitolo {capitolo_scelto}: pagine {pag_da} -> {pag_a}")

st.title("📘 AI PDF Tutor")

tab_testo, tab_foto = st.tabs(["✍️ Domande (Multi-blocco)", "📸 Foto / Screenshot (OCR)"])

with tab_testo:
    testo_domande = st.text_area(
        "Incolla una o più domande (lascia una riga vuota tra una e l'altra)",
        height=240,
    )
    if st.button("🚀 Invia domande", type="primary", disabled=not pagine_documento or not testo_domande.strip()):
        blocchi = [b.strip() for b in re.split(r"\n\s*\n", testo_domande.strip()) if b.strip()]
        for blocco in blocchi:
            with st.spinner("Elaborazione in corso..."):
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
    img_file = st.file_uploader("Carica screenshot domanda o esercizio", type=["png", "jpg", "jpeg"])
    if img_file is not None and st.button("📸 Leggi e risolvi", type="primary", disabled=not pagine_documento):
        img = Image.open(img_file)
        prompt_ocr = (
            "Trascrivi fedelmente tutto il testo di questo esercizio matematico o domanda e le sue opzioni. "
            "Scrivi matrici o formule in modo chiaro come testo senza commenti o LaTeX."
            if modalita_math
            else "Trascrivi fedelmente tutto il testo di questa domanda a risposta multipla e le sue opzioni. "
            "Non aggiungere intestazioni, commenti o formattazioni markdown extra. Solo il testo puro."
        )
        with st.spinner(f"Lettura OCR ({MODELLO_OCR})..."):
            response_ocr = client.models.generate_content(
                model=MODELLO_OCR,
                contents=[img, prompt_ocr],
            )
        testo_completo = (response_ocr.text or "").strip()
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
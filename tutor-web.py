import difflib
import io
import os
import re
import fitz  # PyMuPDF
import requests
import streamlit as st
from google import genai
from google.genai import types
from PIL import Image
from pypdf import PdfReader

# ================= CONFIGURAZIONE =================
MODELLO_OCR = "gemini-4-hydrogen"
MODELLO_TEORIA = "gemini-4-neon"
MODELLO_CALCOLO = "gemini-4-carbon"

PERCORSO_MATERIE = os.getenv(
    "PERCORSO_MATERIE",
    r"C:\Users\mr_Biagitt\OneDrive\Documents\_UNI-ECampus\MATERIE",
)
PERCORSO_PANIERI = os.getenv("PERCORSO_PANIERI", PERCORSO_MATERIE)

MATERIE = {
    "Ricerca Operativa": "RICERCA OPERATIVA.pdf",
    "Misure meccaniche e termiche": "MISURE MECCANICHE E TERMICHE.pdf",
    "Automazione Industriale": "AUTOMAZIONE INDUSTRIALE.pdf",
    "Sistemi Gestione dei Dati": "SISTEMI PER LA GESTIONE DEI DATI.pdf",
    "Reti di Telecomunicazioni": "RETI TELECOMUNICAZIONI.pdf",
    "Ingegneria del Software": "INGEGNERIA DEL SOFTWARE.pdf",
}

PANIERI = {
    "Ricerca Operativa": "PANIERE_RICERCA_OPERATIVA.pdf",
    "Misure meccaniche e termiche": "PANIERE_MISURE_MECCANICHE_E_TERMICHE.pdf",
    "Automazione Industriale": "PANIERE_AUTOMAZIONE_INDUSTRIALE.pdf",
    "Sistemi Gestione dei Dati": "PANIERE_SISTEMI_PER_LA_GESTIONE_DEI_DATI.pdf",
    "Reti di Telecomunicazioni": "PANIERE_RETI_TELECOMUNICAZIONI.pdf",
    "Ingegneria del Software": "PANIERE_INGEGNERIA_DEL_SOFTWARE.pdf",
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


def get_dict_url(sezione: str, materia: str) -> str:
    try:
        urls = st.secrets[sezione]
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


def risolvi_percorso_pdf(base_dir: str, nome_file: str) -> str:
    return nome_file if os.path.isabs(nome_file) else os.path.join(base_dir, nome_file)


def carica_pdf_materia(
    materia: str,
    uploaded_file,
    mappa_files: dict,
    base_dir: str,
    sezione_secrets: str,
    etichetta: str,
):
    if uploaded_file is not None:
        return uploaded_file.getvalue(), f"{etichetta}: upload manuale"

    nome_atteso = mappa_files.get(materia, "")
    percorso_locale = risolvi_percorso_pdf(base_dir, nome_atteso) if nome_atteso else ""
    url_remoto = get_dict_url(sezione_secrets, materia)

    if percorso_locale and os.path.exists(percorso_locale):
        with open(percorso_locale, "rb") as f:
            return f.read(), f"{etichetta}: locale ({nome_atteso})"

    if url_remoto:
        try:
            with st.spinner(f"Caricamento {etichetta.lower()} di {materia}..."):
                dati = scarica_pdf_da_url(url_remoto)
            return dati, f"{etichetta}: cloud (cache)"
        except Exception as e:
            st.warning(f"Download {etichetta.lower()} fallito per {materia}: {e}")

    return None, None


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


def _e_bianco_o_vuoto(colore) -> bool:
    if not colore:
        return True
    return all(c >= 0.96 for c in colore[:3])


def _rapporto_sovrapposizione(bbox: fitz.Rect, aree: list[tuple[fitz.Rect, int]]) -> float:
    area_box = max(1.0, bbox.width * bbox.height)
    best = 0.0
    for rect, peso in aree:
        inter = bbox & rect
        if not inter.is_empty:
            ratio = (inter.width * inter.height) / area_box
            best = max(best, ratio * peso)
    return best


def _scegli_risposta_unica(opzioni_evidenziate: list[tuple[str, float]]) -> tuple[str, float]:
    """Restituisce UNA sola opzione evidenziata e il relativo punteggio (0.0 - 1.0)."""
    if not opzioni_evidenziate:
        return "", 0.0
    ordinate = sorted(opzioni_evidenziate, key=lambda x: x[1], reverse=True)
    testo, score = ordinate[0]
    return testo, round(max(0.0, min(1.0, float(score))), 2)


def fascia_affidabilita(score: float) -> str:
    s = round(max(0.0, min(1.0, float(score))), 2)
    if s >= 0.85:
        return "Best"
    if s >= 0.60:
        return "Medium"
    return "Low"


def _normalizza_testo_domanda(testo: str) -> str:
    t = (testo or "").lower().strip()
    t = re.sub(r"^\s*\*{0,2}\d{1,3}[\.\)]\s*", "", t)
    t = re.sub(r"['’`]", " ", t)
    return " ".join(t.split())


def _risposta_compatibile_con_opzioni(risposta: str, opzioni: list[str], soglia: float = 0.55) -> bool:
    """Verifica che la risposta evidenziata combaci con almeno una delle opzioni disponibili."""
    if not risposta or not opzioni:
        return True
    r_norm = _normalizza_testo_domanda(risposta)
    if not r_norm:
        return True
    r_words = set(re.findall(r"\b\w{4,}\b", r_norm))
    for op in opzioni:
        o_norm = _normalizza_testo_domanda(op)
        if not o_norm:
            continue
        if r_norm in o_norm or o_norm in r_norm:
            return True
        ratio = difflib.SequenceMatcher(None, r_norm[:240], o_norm[:240]).ratio()
        o_words = set(re.findall(r"\b\w{4,}\b", o_norm))
        overlap = (
            len(r_words & o_words) / max(1, min(len(r_words), len(o_words)))
            if r_words and o_words
            else 0.0
        )
        if (ratio * 0.6 + overlap * 0.4) >= soglia:
            return True
    return False


def estrai_domanda_e_opzioni(testo: str) -> tuple[str, list[str]]:
    """Separa il testo della domanda da eventuali opzioni elencate su righe puntate."""
    righe = [r.strip() for r in (testo or "").splitlines() if r.strip()]
    domanda_righe = []
    opzioni = []
    for r in righe:
        if re.match(r"^[☐□▪•\-\*]\s+", r):
            opz = re.sub(r"^[☐□▪•\-\*]\s+", "", r).strip()
            if opz:
                opzioni.append(opz)
        else:
            if not opzioni:
                domanda_righe.append(r)
            else:
                opzioni[-1] = f"{opzioni[-1]} {r}".strip()
    domanda_pulita = " ".join(domanda_righe).strip() or (testo or "").strip()
    return domanda_pulita, opzioni


@st.cache_data(show_spinner=False)
def indicizza_paniere_evidenziato(pdf_bytes: bytes):
    """Estrae domande e al massimo UNA risposta evidenziata (qualsiasi colore) con score 0.0-1.0."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    records = []

    for page_idx, page in enumerate(doc):
        aree_evidenziate: list[tuple[fitz.Rect, int]] = []

        for annot in page.annots() or []:
            rect = annot.rect
            if rect and not rect.is_empty:
                aree_evidenziate.append((rect, 2))

        for d in page.get_drawings():
            rect = d.get("rect")
            fill = d.get("fill")
            if rect and not rect.is_empty and not _e_bianco_o_vuoto(fill):
                area_ratio = (rect.width * rect.height) / max(1.0, page.rect.width * page.rect.height)
                if area_ratio < 0.85:
                    aree_evidenziate.append((rect, 1))

        righe = []
        for b_item in page.get_text("dict").get("blocks", []):
            if b_item.get("type") != 0:
                continue
            for line in b_item.get("lines", []):
                txt = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
                if not txt:
                    continue
                bbox = fitz.Rect(line["bbox"])
                score_evid = _rapporto_sovrapposizione(bbox, aree_evidenziate)
                righe.append({"testo": txt, "score_evid": score_evid, "bbox": bbox})

        corrente = None
        for idx, r_item in enumerate(righe):
            txt = r_item["testo"]
            score_evid = r_item["score_evid"]
            bbox = r_item["bbox"]

            m_dom = re.match(r"^(\d{1,3})[\.\)]\s+(.+)", txt)
            if m_dom:
                if corrente:
                    risp_evid, score_evid_max = _scegli_risposta_unica(corrente["_cand"])
                    corrente["risposta_evidenziata"] = risp_evid
                    corrente["evid_score"] = score_evid_max
                    del corrente["_cand"]
                    records.append(corrente)
                corrente = {
                    "pagina": page_idx + 1,
                    "numero": m_dom.group(1),
                    "domanda": m_dom.group(2).strip(),
                    "opzioni": [],
                    "risposta_evidenziata": "",
                    "evid_score": 0.0,
                    "_cand": [],
                }
                continue

            if corrente is None:
                continue

            pulita = re.sub(r"^[☐□▪•]\s*", "", txt).strip()
            if not pulita:
                continue

            corrente["opzioni"].append(pulita)

            if score_evid > 0:
                parti = [pulita]
                prev_bbox = bbox

                for prev_item in reversed(righe[:idx]):
                    p_txt = prev_item["testo"].strip()
                    if re.match(r"^(\d{1,3})[\.\)]\s+", p_txt):
                        break
                    p_bbox = prev_item["bbox"]
                    if (prev_bbox.y0 - p_bbox.y1) > max(10.0, p_bbox.height * 0.9):
                        break
                    if prev_item["score_evid"] >= 0.25:
                        parti.insert(0, re.sub(r"^[☐□▪•]\s*", "", p_txt).strip())
                        prev_bbox = p_bbox
                        if re.match(r"^[☐□▪•]\s*", p_txt):
                            break
                    else:
                        break

                prev_bbox = bbox
                for next_item in righe[idx + 1:]:
                    n_txt = next_item["testo"].strip()
                    if re.match(r"^(\d{1,3})[\.\)]\s+", n_txt):
                        break
                    if re.match(r"^[☐□▪•]\s*", n_txt):
                        break
                    n_bbox = next_item["bbox"]
                    if (n_bbox.y0 - prev_bbox.y1) > max(10.0, n_bbox.height * 0.9):
                        break
                    if next_item["score_evid"] >= 0.25:
                        parti.append(re.sub(r"^[☐□▪•]\s*", "", n_txt).strip())
                        prev_bbox = n_bbox
                    else:
                        break

                testo_unito = " ".join(p for p in parti if p).strip()
                corrente["_cand"].append((testo_unito, score_evid))

        if corrente:
            risp_evid, score_evid_max = _scegli_risposta_unica(corrente["_cand"])
            corrente["risposta_evidenziata"] = risp_evid
            corrente["evid_score"] = score_evid_max
            del corrente["_cand"]
            records.append(corrente)

    doc.close()
    return records


def cerca_in_paniere_indicizzato(records: list[dict], domanda: str, soglia: float = 0.72):
    if not records or not domanda.strip():
        return None

    q_pulita = _normalizza_testo_domanda(domanda)
    if not q_pulita:
        return None

    parole_q = set(re.findall(r"\b\w{4,}\b", q_pulita))
    best = None
    best_score = 0.0

    for rec in records:
        d_pulita = _normalizza_testo_domanda(rec.get("domanda", ""))
        if not d_pulita:
            continue

        ratio_head = difflib.SequenceMatcher(None, q_pulita[:220], d_pulita[:220]).ratio()
        ratio_tail = difflib.SequenceMatcher(None, q_pulita[-140:], d_pulita[-140:]).ratio()
        ratio_full = difflib.SequenceMatcher(None, q_pulita[:400], d_pulita[:400]).ratio()

        parole_d = set(re.findall(r"\b\w{4,}\b", d_pulita))
        overlap = len(parole_q & parole_d) / max(1, len(parole_q))

        score = (ratio_full * 0.45) + (ratio_head * 0.20) + (ratio_tail * 0.20) + (overlap * 0.15)
        if ratio_full >= 0.92 and ratio_tail >= 0.80:
            score = max(score, 0.95)

        if score > best_score:
            best_score = score
            best = {
                **rec,
                "score": round(score, 2),
                "evid_score": round(float(rec.get("evid_score", 0.0)), 2),
            }

    if best and best["score"] >= soglia:
        return best
    return None


def estrai_blocchi_domande(testo: str) -> list[str]:
    pulito = (testo or "").strip()
    if not pulito:
        return []
    blocchi = re.split(r"\n\s*(?:\-\-\-\s*\n\s*)?(?=\*?\*?\d{1,3}[\.\)]\s)|\n\s*\n+", pulito)
    blocchi = [b.strip() for b in blocchi if len(b.strip()) > 8]
    return blocchi or [pulito]


def ocr_veloce_immagini(client, immagini: list[Image.Image]) -> list[str]:
    if not immagini:
        return []
    prompt_ocr = (
        "Trascrivi fedelmente il testo delle domande o esercizi presenti nelle immagini, "
        "mantenendo le opzioni su righe separate con prefisso '- '. Separa domande diverse con una riga vuota. Niente commenti o LaTeX."
    )
    resp = client.models.generate_content(model=MODELLO_OCR, contents=[*immagini, prompt_ocr])
    return estrai_blocchi_domande(resp.text or "")


def trova_pagine_rilevanti(pagine, query_testo: str, max_pagine=5, pag_da=None, pag_a=None):
    if not pagine:
        return []
    righe = [r.strip() for r in query_testo.split("\n") if r.strip()]
    if not righe:
        return pagine[:max_pagine]

    domanda_text = _normalizza_testo_domanda(righe[0])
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


def scegli_opzione_esatta_da_paniere(
    client,
    domanda: str,
    opzioni: list[str],
    pagine=None,
    pag_da=None,
    pag_a=None,
) -> str:
    if not opzioni:
        return ""
    contesto = ""
    if pagine:
        pagine_filtrate = trova_pagine_rilevanti(pagine, domanda, max_pagine=3, pag_da=pag_da, pag_a=pag_a)
        contesto = "".join(
            f"\n--- PAGINA {p['num']} ---\n{p['testo_originale'][:1400]}\n" for p in pagine_filtrate
        )
    elenco = "\n".join(f"{i + 1}. {op}" for i, op in enumerate(opzioni))
    prompt = (
        "Seleziona l'unica opzione corretta per la domanda usando ESCLUSIVAMENTE l'elenco.\n"
        "Rispondi solo con il numero dell'opzione (es. 2), senza altro testo.\n\n"
        f"Domanda: {domanda}\n"
        f"Opzioni:\n{elenco}"
    )
    if contesto:
        prompt += f"\n\nFrammenti PDF di riferimento:\n{contesto}"

    resp = client.models.generate_content(
        model=MODELLO_CALCOLO,
        contents=[prompt],
        config=types.GenerateContentConfig(temperature=0.0),
    )
    raw = (resp.text or "").strip()
    m = re.search(r"\b([1-9][0-9]?)\b", raw)
    if m:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(opzioni):
            return opzioni[idx]
    return ""


def genera_risposta_dispensa(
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

    if not usa_math and not usa_carbon and ("FALLBACK_CARBON" in testo or "FALLBACK_ARGON" in testo):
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
        OPZIONE_VUOTA = "— Seleziona una materia —"
        materia = st.selectbox(
            "Materia",
            [OPZIONE_VUOTA] + list(MATERIE.keys()),
            index=0,
        )
        uploaded_pdf = st.file_uploader("Override dispensa PDF (opzionale)", type=["pdf"])
        uploaded_paniere = st.file_uploader("Override paniere PDF (opzionale)", type=["pdf"])
        capitolo_txt = st.text_input("Capitolo (opzionale)")
        soglia_paniere = st.slider("Soglia match paniere", 0.60, 0.95, 0.72, 0.02)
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

    if materia == OPZIONE_VUOTA:
        st.title("AI PDF Tutor")
        st.info("Seleziona una materia dalla barra laterale per caricare dispensa e paniere.")
        st.chat_input(
            "Seleziona prima una materia...",
            accept_file="multiple",
            file_type=["png", "jpg", "jpeg"],
            disabled=True,
        )
        return

    pdf_materia_bytes, fonte_materia = carica_pdf_materia(
        materia=materia,
        uploaded_file=uploaded_pdf,
        mappa_files=MATERIE,
        base_dir=PERCORSO_MATERIE,
        sezione_secrets="MATERIE_URLS",
        etichetta="Dispensa",
    )
    pdf_paniere_bytes, fonte_paniere = carica_pdf_materia(
        materia=materia,
        uploaded_file=uploaded_paniere,
        mappa_files=PANIERI,
        base_dir=PERCORSO_PANIERI,
        sezione_secrets="PANIERE_URLS",
        etichetta="Paniere",
    )

    if fonte_materia:
        st.caption(fonte_materia)
    else:
        st.warning(f"Dispensa non trovata per {materia} (locale, Secrets[MATERIE_URLS] o upload).")

    if fonte_paniere:
        st.caption(fonte_paniere)
    else:
        st.info(f"Paniere non configurato per {materia}: verrà usata solo la dispensa.")

    pagine_documento, capitoli = estrai_pdf_da_bytes(pdf_materia_bytes) if pdf_materia_bytes else ([], {})
    paniere_indicizzato = indicizza_paniere_evidenziato(pdf_paniere_bytes) if pdf_paniere_bytes else []

    if paniere_indicizzato:
        con_risposta = sum(1 for r in paniere_indicizzato if r.get("risposta_evidenziata"))
        con_best = sum(1 for r in paniere_indicizzato if r.get("evid_score", 0.0) >= 0.85)
        st.caption(
            f"Paniere indicizzato: {len(paniere_indicizzato)} domande "
            f"({con_risposta} evidenziate, {con_best} Best >= 0.85)"
        )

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
        disabled=not (pagine_documento or paniere_indicizzato),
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
            with st.spinner("Controllo paniere e dispensa..."):
                blocchi_output = []
                modelli_usati = []
                try:
                    domande = estrai_blocchi_domande(testo_utente)
                    if immagini_pil:
                        domande.extend(ocr_veloce_immagini(client, immagini_pil))
                    if not domande:
                        domande = [""]

                    for idx, blocco_domanda in enumerate(domande, start=1):
                        domanda_solo_testo, opzioni_estratte = estrai_domanda_e_opzioni(blocco_domanda)
                        intestazione = (
                            f"**Domanda {idx}:**\n{blocco_domanda}\n\n"
                            if len(domande) > 1 and blocco_domanda
                            else ""
                        )
                        match = (
                            cerca_in_paniere_indicizzato(
                                paniere_indicizzato,
                                domanda_solo_testo,
                                soglia=soglia_paniere,
                            )
                            if (paniere_indicizzato and domanda_solo_testo)
                            else None
                        )

                        if match:
                            num_dom = match.get("numero", "?")
                            match_dom = round(float(match.get("score", 0.0)), 2)
                            match_evid = round(float(match.get("evid_score", 0.0)), 2)
                            fascia_evid = fascia_affidabilita(match_evid)
                            header_info = (
                                f"(pag. {match['pagina']}, dom. {num_dom}, "
                                f"match {match_dom:.2f}, evid {match_evid:.2f} [{fascia_evid}])"
                            )
                        else:
                            header_info = ""

                        opzioni_confronto = opzioni_estratte or (match.get("opzioni") if match else [])
                        match_coerente = bool(
                            match
                            and match.get("risposta_evidenziata")
                            and match.get("evid_score", 0.0) >= 0.85
                            and _risposta_compatibile_con_opzioni(
                                match["risposta_evidenziata"],
                                opzioni_confronto,
                            )
                        )

                        # 1. Caso BEST coerente dal paniere
                        if match_coerente:
                            blocchi_output.append(
                                f"{intestazione}📌 **Risposta da Paniere** {header_info}:\n\n"
                                f"{match['risposta_evidenziata']}"
                            )
                            modelli_usati.append("paniere-evidenziato")
                            continue

                        # 2. Caso Medium/Low, variante incompatibile o nessun match: scelta secca sulle opzioni
                        opzioni_disponibili = opzioni_estratte or (
                            match.get("opzioni") if (match and match.get("opzioni")) else []
                        )
                        if opzioni_disponibili and not modalita_math:
                            opz_esatta = scegli_opzione_esatta_da_paniere(
                                client=client,
                                domanda=domanda_solo_testo or (match["domanda"] if match else ""),
                                opzioni=opzioni_disponibili,
                                pagine=pagine_documento,
                                pag_da=pag_da,
                                pag_a=pag_a,
                            )
                            if opz_esatta:
                                label_info = f" {header_info}" if header_info else ""
                                nota_var = (
                                    " *(variante non allineata alle opzioni del paniere)*"
                                    if match and match.get("risposta_evidenziata") and not match_coerente
                                    else ""
                                )
                                blocchi_output.append(
                                    f"{intestazione}🤖 **Scelta da Gemini**{label_info}{nota_var}:\n\n{opz_esatta}"
                                )
                                modelli_usati.append(f"{MODELLO_CALCOLO}-opzione")
                                continue

                        # 3. Fallback standard sulla dispensa (domande aperte o mod. Math)
                        risp, mod = genera_risposta_dispensa(
                            client=client,
                            prompt_utente=blocco_domanda,
                            immagini=[],
                            pagine=pagine_documento,
                            pag_da=pag_da,
                            pag_a=pag_a,
                            usa_carbon=forza_carbon,
                            usa_math=modalita_math,
                            modalita_rapida=modalita_rapida,
                        )
                        if header_info:
                            blocchi_output.append(
                                f"{intestazione}🤖 **Risposta da Gemini** {header_info}:\n\n{risp}"
                            )
                        else:
                            blocchi_output.append(f"{intestazione}{risp}")
                        modelli_usati.append(mod)

                    risposta_finale = "\n\n---\n\n".join(blocchi_output)
                    meta = f"Modelli: {', '.join(dict.fromkeys(modelli_usati))} · Materia: {materia}"
                except Exception as e:
                    risposta_finale = f"Errore durante la risposta: {e}"
                    meta = f"Modello: errore · Materia: {materia}"

            st.markdown(risposta_finale)
            st.caption(meta)

        st.session_state["messaggi_chat"].append({
            "role": "assistant",
            "content": risposta_finale,
            "meta": meta,
        })


if __name__ == "__main__":
    main()

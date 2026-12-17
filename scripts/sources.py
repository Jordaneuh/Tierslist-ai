"""
Sources complémentaires de la tier list (en plus de BenchLeader) :

- Arena (votes humains à l'aveugle, CC BY 4.0) : jeu de données lmarena-ai/leaderboard-dataset
  sur Hugging Face, lu par l'API « datasets-server » (JSON, sans dépendance) ;
- Epoch AI (CC BY 4.0) : indice ECI et épreuves détaillées (ZIP de CSV) ;
- OpenRouter : ce que chaque modèle sait faire (image, son, vidéo, contexte, réflexion).

Chaque source est facultative : si l'une ne répond pas, on garde la tier list sans elle
(le script principal ne plante pas pour ça). Uniquement la bibliothèque standard.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import urllib.parse
import urllib.request
import zipfile

HF = "https://datasets-server.huggingface.co"
ARENA = "lmarena-ai/leaderboard-dataset"
EPOCH_ZIP = "https://epoch.ai/data/benchmark_data.zip"
OPENROUTER = "https://openrouter.ai/api/v1/models"

ENTETES = {"User-Agent": "Tierslist-ai (github.com/Jordaneuh/Tierslist-ai)"}


def _get(url: str, delai: int = 90, essais: int = 6) -> bytes:
    """
    Télécharge, en réessayant : Hugging Face limite le nombre de demandes (erreur 429)
    et répond parfois lentement. On attend de plus en plus longtemps entre deux essais.
    """
    for essai in range(1, essais + 1):
        try:
            req = urllib.request.Request(url, headers=ENTETES)
            with urllib.request.urlopen(req, timeout=delai) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if essai == essais:
                raise
            attente = min(10 * 2 ** (essai - 1), 90)
            reessayer = getattr(e, "headers", None) and e.headers.get("Retry-After")
            if reessayer and str(reessayer).isdigit():
                attente = min(int(reessayer) + 1, 120)
            time.sleep(attente)
    raise AssertionError("inaccessible")


# ---------------------------------------------------------------------------
# Reconnaître le même modèle d'une source à l'autre
# ---------------------------------------------------------------------------

# Cas que la règle générale ne sait pas deviner : « nom dans une source » -> « nom BenchLeader ».
# À compléter à la main si un modèle n'est pas reconnu (voir le résumé affiché par le script).
ALIAS: dict[str, str] = {}


def cle_nom(nom: str) -> str:
    """« OpenAI: GPT-6.3 Astra (Max) » et « gpt-6.3-astra » -> « gpt 6.3 astra »."""
    n = ALIAS.get(nom, nom).lower()
    n = re.sub(r"^[^:]{1,40}:\s*", "", n)  # « OpenAI: »
    n = re.sub(r"\s*\([^)]*\)", "", n)  # « (Max) », « (batch) »
    n = re.sub(r"[-_\s]+", " ", n)
    return n.strip()


# ---------------------------------------------------------------------------
# Arena
# ---------------------------------------------------------------------------

# Catégories de la tier list tirées d'Arena : clé -> (sous-jeu de données, catégorie Arena).
ARENA_CATEGORIES = {
    "chat": ("text_style_control", "overall"),
    "francais": ("text_style_control", "french"),
    "ecriture": ("text_style_control", "creative_writing"),
    "maths": ("text_style_control", "math"),
    "difficile": ("text_style_control", "hard_prompts"),
    "vision": ("vision_style_control", "overall"),
    "webdev": ("webdev", "overall"),
}

# Les classements des IA qui créent des images ou des vidéos (pas des modèles de texte).
ARENA_MEDIAS = {
    "image": ("text_to_image", "overall", "Images", "Créer une image à partir d'un texte"),
    "retouche": ("image_edit", "overall", "Retouche", "Modifier une image existante"),
    "video": ("text_to_video", "overall", "Vidéo", "Créer une vidéo à partir d'un texte"),
    "image_video": ("image_to_video", "overall", "Image → vidéo", "Animer une image"),
}


_CACHE_ARENA: dict[str, list[dict]] = {}
_ECHECS_ARENA: dict[str, Exception] = {}  # un sous-jeu en panne n'est pas redemandé pour chaque catégorie


def arena_config(config: str) -> list[dict]:
    """Toutes les lignes d'un sous-jeu Arena (version « latest »), 100 par 100 (rapide, mis en cache)."""
    if config in _ECHECS_ARENA:
        raise _ECHECS_ARENA[config]
    if config not in _CACHE_ARENA:
        lignes: list[dict] = []
        try:
            _lire_pages(config, lignes)
        except Exception as e:  # noqa: BLE001
            _ECHECS_ARENA[config] = e
            raise
        _CACHE_ARENA[config] = lignes
    return _CACHE_ARENA[config]


def _lire_pages(config: str, lignes: list[dict]) -> None:
    """Remplit [lignes] page par page ; erreur si le sous-jeu n'arrive pas en entier (jamais de demi-classement)."""
    offset, total = 0, None
    while total is None or offset < total:
        url = f"{HF}/rows?dataset={urllib.parse.quote(ARENA, safe='')}&config={config}&split=latest&offset={offset}&length=100"
        d = json.loads(_get(url))
        total = d.get("num_rows_total", 0)
        page = [r["row"] for r in d.get("rows", [])]
        if not page:
            break
        lignes += page
        offset += len(page)
        time.sleep(0.4)  # doucement : pas plus de 2 à 3 demandes par seconde
    if total and len(lignes) < total:
        raise IOError(f"{config} incomplet ({len(lignes)}/{total} lignes)")


def arena_lignes(config: str, categorie: str) -> list[dict]:
    """Les lignes d'une catégorie Arena (ex. « french » dans « text_style_control »)."""
    return [l for l in arena_config(config) if l.get("category") == categorie]


def meilleures_notes_arena(lignes: list[dict]) -> dict[str, dict]:
    """Par modèle (toutes variantes « (High) », « (Max) »… confondues) : sa meilleure note."""
    resultat: dict[str, dict] = {}
    for l in lignes:
        note = l.get("rating")
        if not isinstance(note, (int, float)):
            continue
        cle = cle_nom(str(l.get("model_name", "")))
        if cle and (cle not in resultat or note > resultat[cle]["note"]):
            bas, haut = l.get("rating_lower"), l.get("rating_upper")
            marge = (haut - bas) / 2 if isinstance(bas, (int, float)) and isinstance(haut, (int, float)) else None
            resultat[cle] = {
                "note": round(note),
                "marge": round(marge) if marge is not None else None,
                "votes": int(l["vote_count"]) if isinstance(l.get("vote_count"), (int, float)) else None,
                "nom": str(l.get("model_name")),
                "lab": str(l.get("organization") or ""),
                "open": str(l.get("license") or "").lower() not in ("", "proprietary"),
                "date": str(l.get("leaderboard_publish_date") or ""),
            }
    return resultat


# Les noms des labos tels qu'Arena les écrit (« openai ») -> leur vrai nom.
LABOS = {
    "openai": "OpenAI", "google": "Google", "meta": "Meta", "anthropic": "Anthropic", "microsoft-ai": "Microsoft",
    "microsoft": "Microsoft", "bytedance": "ByteDance", "kling": "Kling", "kuaishou": "Kling", "minimax": "MiniMax",
    "black-forest-labs": "Black Forest Labs", "bfl": "Black Forest Labs", "alibaba": "Alibaba", "tencent": "Tencent",
    "xai": "xAI", "deepseek": "DeepSeek", "mistral": "Mistral AI", "ideogram": "Ideogram", "recraft": "Recraft",
    "runway": "Runway", "luma": "Luma", "pika": "Pika", "stability": "Stability AI", "midjourney": "Midjourney",
    "amazon": "Amazon", "nvidia": "NVIDIA", "moonshot": "Moonshot AI", "zhipu": "Z.ai", "baidu": "Baidu",
}


def nom_labo(brut: str) -> str:
    b = brut.strip()
    return LABOS.get(b.lower()) or (b.replace("-", " ").title() if b.islower() else b)


def nom_media(brut: str) -> str:
    """« kling-4.0-20261103 (Pro) » -> « kling-4.0 » : sans le réglage entre parenthèses ni la date."""
    n = re.sub(r"\s*\([^)]*\)", "", brut).strip()
    return re.sub(r"[-_ ]20\d{6}$", "", n)


def liste_media(lignes: list[dict], maximum: int = 20) -> list[dict]:
    """Un classement d'IA d'images / de vidéo : les meilleures, une ligne par modèle."""
    notes = sorted(meilleures_notes_arena(lignes).values(), key=lambda n: -n["note"])[:maximum]
    return [
        {
            "id": re.sub(r"[^a-z0-9]+", "-", cle_nom(n["nom"])).strip("-"),
            "name": nom_media(n["nom"]),
            "lab": nom_labo(n["lab"]),
            "open": n["open"],
            "score": n["note"],
            "marge": n["marge"],
            "votes": n["votes"],
        }
        for n in notes
    ]


# ---------------------------------------------------------------------------
# Epoch AI
# ---------------------------------------------------------------------------

# Épreuves affichées dans la fiche d'un modèle : (nom, fichier, colonne, échelle, explication).
# Échelle : 1.0 = score entre 0 et 1 (affiché en %), 0.01 = déjà en %.
EPOCH_EPREUVES = [
    ("GPQA Diamond", "gpqa_diamond.csv", "Best score (across scorers)", 1.0, "Questions de sciences niveau doctorat"),
    ("Humanity's Last Exam", "hle_external.csv", "Accuracy", 1.0, "Les questions les plus dures, tous domaines"),
    ("FrontierMath", "frontiermath_tiers_1_3_v2.csv", "Best score (across scorers)", 1.0, "Maths de niveau recherche"),
    ("SWE-bench Verified", "swe_bench_verified.csv", "Best score (across scorers)", 1.0, "Corriger de vrais bugs dans de vrais projets"),
    ("Terminal-Bench", "terminalbench_external.csv", "Accuracy mean", 1.0, "Travailler dans un terminal"),
    ("OSWorld", "osworld_2_external.csv", "Binary accuracy", 1.0, "Se servir d'un ordinateur comme un humain"),
    ("ARC-AGI-2", "arc_agi_2_external.csv", "Score", 1.0, "Énigmes de logique visuelle"),
    ("SimpleQA", "simpleqa_verified.csv", "Best score (across scorers)", 1.0, "Répondre juste sans inventer (faits)"),
    ("GDPval", "gdpval_external.csv", "Win Rate (%)", 1.0, "Travail de bureau réel, comparé à des pros"),
    ("Remote Labor Index", "rli_external.csv", "Score", 1.0, "Vraies missions de freelance réussies"),
    ("Video-MME", "video_mme_external.csv", "Overall (no subtitles)", 1.0, "Comprendre des vidéos"),
    ("GeoBench", "geobench_external.csv", "ACW Country %", 1.0, "Deviner le pays d'une photo"),
    ("Échecs", "chess_puzzles.csv", "Best score (across scorers)", 1.0, "Problèmes d'échecs"),
]
EPOCH_HORIZON = ("metr_time_horizons_external.csv", "Time horizon")  # en minutes


def _nombre(v) -> float | None:
    try:
        x = float(str(v).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    return x if x == x else None  # pas NaN


def lire_epoch(contenu_zip: bytes) -> dict[str, dict]:
    """Par modèle (clé de nom) : ECI (+ marge), horizon METR et épreuves en %."""
    z = zipfile.ZipFile(io.BytesIO(contenu_zip))
    fichiers = {nom.split("/")[-1]: nom for nom in z.namelist()}

    def lignes(nom: str) -> list[dict]:
        if nom not in fichiers:
            return []
        return list(csv.DictReader(io.TextIOWrapper(z.open(fichiers[nom]), encoding="utf-8")))

    # « gpt-6.3-astra_max » -> « GPT-6.3 Astra » (le nom du modèle, sans le réglage)
    groupe = {l["model_version"]: l["model_group"] for l in lignes("model_metadata.csv") if l.get("model_version") and l.get("model_group")}

    def nom_modele(l: dict) -> str | None:
        v = l.get("Model version") or ""
        return groupe.get(v) or l.get("Name") or (v or None)

    resultat: dict[str, dict] = {}

    def fiche(nom: str) -> dict:
        return resultat.setdefault(cle_nom(nom), {"epreuves": {}})

    for l in lignes("eci_scores.csv"):
        eci, bas, haut = _nombre(l.get("eci")), _nombre(l.get("eci_ci_low")), _nombre(l.get("eci_ci_high"))
        nom = l.get("Display name") or l.get("Model")
        if eci is None or not nom:
            continue
        f = fiche(nom)
        if eci > f.get("eci", -1):
            f["eci"] = round(eci, 1)
            f["eciMarge"] = round((haut - bas) / 2, 1) if bas is not None and haut is not None else None

    for titre, fichier, colonne, echelle, _ in EPOCH_EPREUVES:
        for l in lignes(fichier):
            nom, v = nom_modele(l), _nombre(l.get(colonne))
            if not nom or v is None:
                continue
            pct = round(v * 100 if echelle == 1.0 and v <= 1.0 else v, 1)
            if not 0 <= pct <= 100:
                continue
            e = fiche(nom)["epreuves"]
            e[titre] = max(pct, e.get(titre, -1))

    fichier, colonne = EPOCH_HORIZON
    for l in lignes(fichier):
        nom, v = nom_modele(l), _nombre(l.get(colonne))
        if nom and v is not None and v > 0:
            f = fiche(nom)
            f["horizon"] = round(max(v, f.get("horizon", 0)), 1)
    return resultat


# ---------------------------------------------------------------------------
# OpenRouter
# ---------------------------------------------------------------------------

def lire_openrouter(donnees: dict) -> dict[str, dict]:
    """Par modèle : ce qu'il comprend (entrées), ce qu'il produit (sorties), contexte, réflexion."""
    resultat: dict[str, dict] = {}
    for m in donnees.get("data", []):
        cle = cle_nom(str(m.get("name", "")))
        if not cle or cle in resultat:
            continue
        archi = m.get("architecture") or {}
        params = m.get("supported_parameters") or []
        contexte = m.get("context_length")
        resultat[cle] = {
            "entrees": sorted(set(archi.get("input_modalities") or [])),
            "sorties": sorted(set(archi.get("output_modalities") or [])),
            "contexte": int(contexte) if isinstance(contexte, (int, float)) and contexte > 0 else None,
            "reflexion": "reasoning" in params or "include_reasoning" in params,
            "outils": "tools" in params,
        }
    return resultat


# ---------------------------------------------------------------------------
# Téléchargement de tout (chaque source peut échouer sans bloquer les autres)
# ---------------------------------------------------------------------------

def recuperer_tout(journal=print) -> dict:
    sources: dict = {"arena": {}, "medias": {}, "epoch": None, "openrouter": None}
    for cle, (config, categorie) in ARENA_CATEGORIES.items():
        try:
            sources["arena"][cle] = meilleures_notes_arena(arena_lignes(config, categorie))
        except Exception as e:  # noqa: BLE001 — une source en panne ne bloque rien
            journal(f"Arena {cle} indisponible : {e}")
    for cle, (config, categorie, _, _) in ARENA_MEDIAS.items():
        try:
            sources["medias"][cle] = liste_media(arena_lignes(config, categorie))
        except Exception as e:  # noqa: BLE001
            journal(f"Arena {cle} indisponible : {e}")
    try:
        sources["epoch"] = lire_epoch(_get(EPOCH_ZIP, delai=120))
    except Exception as e:  # noqa: BLE001
        journal(f"Epoch AI indisponible : {e}")
    try:
        sources["openrouter"] = lire_openrouter(json.loads(_get(OPENROUTER)))
    except Exception as e:  # noqa: BLE001
        journal(f"OpenRouter indisponible : {e}")
    return sources

#!/usr/bin/env python3
"""
Met à jour data/tierlist.json à partir de l'export open data de BenchLeader,
complété par Arena (votes humains), Epoch AI (épreuves détaillées) et OpenRouter
(capacités : image, son, vidéo…). Voir scripts/sources.py.

Uniquement la bibliothèque standard de Python : aucune dépendance à installer.

Règles :
- Un modèle = sa meilleure configuration (la mieux classée au BenchLeader Index).
  Si cette configuration n'a pas de score dans une catégorie, on prend celui
  de la configuration suivante du même modèle.
- On garde le top 30 au classement général, plus les meilleurs modèles open source.
- Score absent -> null (jamais 0).
- Les catégories "chat", "francais", "ecriture"… viennent d'Arena ; "eci" d'Epoch AI.
  Si une source complémentaire ne répond pas, ses notes sont reprises du fichier existant.
- Les catégories (et leurs seuils "gaps") sont reprises du fichier existant :
  on peut les ajuster à la main sans toucher au script.
- Si quoi que ce soit échoue (réseau, format, valeurs aberrantes), le fichier
  existant n'est PAS modifié et le script se termine en erreur.

Usage :
    python3 scripts/update_tierlist.py                 # télécharge depuis BenchLeader
    python3 scripts/update_tierlist.py --source f.json # utilise un fichier local (tests)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sources as src  # noqa: E402

SOURCE_URL = "https://www.benchleader.com/data/leaderboard.json"
SORTIE = Path(__file__).resolve().parent.parent / "data" / "tierlist.json"

TOP_GENERAL = 30
TOP_OPEN = 8
MIN_MODELES = 10

# Clé de catégorie dans tierlist.json -> champ dans l'export BenchLeader
CHAMPS = {"global": "index", "code": "coding", "agents": "agentic"}

CATEGORIES_PAR_DEFAUT = [
    {"key": "global", "label": "Global", "desc": "Intelligence générale", "unit": "/100", "gaps": [2, 5, 9, 14]},
    {"key": "code", "label": "Code", "desc": "Programmation", "unit": "/100", "gaps": [3, 8, 15, 25]},
    {"key": "agents", "label": "Agents", "desc": "Agents autonomes, outils", "unit": "/100", "gaps": [3, 8, 15, 25]},
    {"key": "chat", "label": "Chat", "desc": "Préférence humaine (votes)", "unit": "Elo", "gaps": [10, 25, 40, 60]},
]

# Catégories ajoutées (Arena, Epoch AI) : insérées si le fichier existant ne les a pas encore.
CATEGORIES_EN_PLUS = [
    {"key": "eci", "label": "Capacités", "desc": "Indice de capacités d'Epoch AI (des dizaines d'épreuves)", "unit": "ECI", "gaps": [2, 5, 9, 14]},
    {"key": "francais", "label": "Français", "desc": "Votes des gens, questions en français", "unit": "Elo", "gaps": [12, 30, 50, 75]},
    {"key": "ecriture", "label": "Écriture", "desc": "Votes des gens, écriture créative", "unit": "Elo", "gaps": [12, 30, 50, 75]},
    {"key": "maths", "label": "Maths", "desc": "Votes des gens, questions de maths", "unit": "Elo", "gaps": [8, 18, 30, 45]},
    {"key": "difficile", "label": "Difficile", "desc": "Votes des gens, questions difficiles", "unit": "Elo", "gaps": [10, 25, 40, 60]},
    {"key": "vision", "label": "Vision", "desc": "Votes des gens, questions sur des images", "unit": "Elo", "gaps": [10, 25, 40, 60]},
    {"key": "webdev", "label": "Sites web", "desc": "Votes des gens, création de sites et d'applis web", "unit": "Elo", "gaps": [40, 100, 150, 200]},
]

# Au-delà de ces marges (±), la note est marquée « provisoire » (⏳ dans l'app).
MARGE_PROVISOIRE = {"global": 5.0, "eci": 4.0, "arena": 30.0}

# Seuils par défaut des classements d'images / de vidéo (écart au meilleur, en Elo).
GAPS_MEDIAS = {"image": [15, 35, 60, 90], "retouche": [20, 45, 70, 100], "video": [30, 70, 110, 150], "image_video": [30, 70, 110, 150]}

# Détails affichés dans la fiche d'un modèle : clé dans tierlist.json -> champ BenchLeader.
DETAILS = {
    "reasoning": "reasoning",
    "math": "math",
    "knowledge": "knowledge",
    "indexCi": "index_ci",
    "speed": "output_tokens_per_second",
    "firstAnswer": "time_to_first_answer_s",
    "priceIn": "price_input_usd_per_mtok",
    "priceOut": "price_output_usd_per_mtok",
}

# Pages officielles des nouveautés de chaque labo (bouton "Annonces" dans l'app).
# Un labo absent de la liste n'a simplement pas de bouton : à compléter à la main.
LIENS_LABOS = {
    "Anthropic": "https://www.anthropic.com/news",
    "OpenAI": "https://openai.com/news/",
    "Google": "https://blog.google/technology/google-deepmind/",
    "Meta": "https://ai.meta.com/blog/",
    "Mistral AI": "https://mistral.ai/news",
}

TIERS = "SABCD"

# Plages plausibles : au-delà, on considère que le format a changé et on s'arrête.
PLAGES = {
    "global": (0, 100), "code": (0, 100), "agents": (0, 100), "eci": (0, 400),
    **{cle: (500, 3000) for cle in ("chat", "francais", "ecriture", "maths", "difficile", "vision", "webdev")},
}


class DonneesInvalides(Exception):
    pass


def telecharger(url: str) -> dict:
    requete = urllib.request.Request(url, headers={"User-Agent": "Tierslist-ai (github.com/Jordaneuh/Tierslist-ai)"})
    with urllib.request.urlopen(requete, timeout=30) as reponse:
        return json.load(reponse)


def slug(texte: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", texte.lower()).strip("-")


def nombre(valeur):
    """Convertit en float arrondi à 1 décimale, ou None si absent / non numérique."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return round(float(valeur), 1)


def effort_inconnu(ligne: dict) -> bool:
    effort = str(ligne.get("effort") or "").strip().lower()
    return effort in ("", "not stated", "unknown", "n/a")


def regrouper_par_modele(lignes: list[dict]) -> list[dict]:
    """Une entrée par modèle, à partir de sa configuration la mieux classée."""
    par_modele: dict[str, list[dict]] = {}
    for ligne in sorted(lignes, key=lambda l: l.get("rank") or 10**9):
        nom = ligne.get("model")
        if not isinstance(nom, str) or not nom.strip():
            continue
        par_modele.setdefault(nom.strip(), []).append(ligne)

    modeles = []
    for nom, configs in par_modele.items():
        # Les lignes "effort non précisé" agrègent souvent quelques résultats isolés :
        # leurs scores sont très incertains (ex. index ±7,6 contre ±3 pour les autres).
        # On ne les utilise que si le modèle n'a aucune configuration à effort connu.
        precises = [c for c in configs if not effort_inconnu(c)]
        configs = precises or configs
        meilleure = configs[0]
        scores = {}
        for cle, champ in CHAMPS.items():
            # Valeur de la meilleure configuration, sinon de la suivante qui en a une.
            scores[cle] = next((nombre(c.get(champ)) for c in configs if nombre(c.get(champ)) is not None), None)
        identifiant = str(meilleure.get("configuration_id") or "").split("@")[0] or slug(nom)
        details = {cle: nombre(meilleure.get(champ)) for cle, champ in DETAILS.items()}
        url = meilleure.get("url")
        modeles.append({
            "id": slug(identifiant),
            "name": nom,
            "lab": str(meilleure.get("provider") or "Inconnu"),
            "open": meilleure.get("open_weights") is True,
            "price": nombre(meilleure.get("price_blended_usd_per_mtok")),
            "scores": scores,
            "effort": str(meilleure.get("effort") or "") or None,
            "url": url if isinstance(url, str) and url.startswith("https://www.benchleader.com/") else None,
            "details": details,
        })
    return modeles


def selectionner(modeles: list[dict]) -> list[dict]:
    """Top général + meilleurs open source, triés par score global décroissant."""
    classes = sorted(
        (m for m in modeles if m["scores"]["global"] is not None),
        key=lambda m: m["scores"]["global"],
        reverse=True,
    )
    retenus = classes[:TOP_GENERAL]
    ids = {m["id"] for m in retenus}
    for m in [m for m in classes if m["open"] and m["id"] not in ids][:TOP_OPEN]:
        retenus.append(m)
    return sorted(retenus, key=lambda m: m["scores"]["global"], reverse=True)


def valider(donnees: dict) -> None:
    modeles = donnees["models"]
    if len(modeles) < MIN_MODELES:
        raise DonneesInvalides(f"seulement {len(modeles)} modèles (minimum {MIN_MODELES})")
    ids = [m["id"] for m in modeles]
    if len(ids) != len(set(ids)):
        raise DonneesInvalides("identifiants de modèles en double")
    cles = {c["key"] for c in donnees["categories"]}
    for c in donnees["categories"]:
        gaps = c.get("gaps")
        if not (isinstance(gaps, list) and len(gaps) == 4 and gaps == sorted(gaps)):
            raise DonneesInvalides(f"seuils invalides pour {c.get('key')}: {gaps}")
    for m in modeles:
        if set(m["scores"]) != cles:
            raise DonneesInvalides(f"catégories incohérentes pour {m['name']}")
        for cle, valeur in m["scores"].items():
            if valeur is None:
                continue
            bas, haut = PLAGES.get(cle, (float("-inf"), float("inf")))
            if not bas <= valeur <= haut:
                raise DonneesInvalides(f"{m['name']} : score {cle}={valeur} hors de [{bas}, {haut}]")
        if m["price"] is not None and not 0 <= m["price"] <= 1000:
            raise DonneesInvalides(f"{m['name']} : prix aberrant {m['price']}")
        for cle, valeur in (m.get("details") or {}).items():
            if valeur is not None and not 0 <= valeur <= 100_000:
                raise DonneesInvalides(f"{m['name']} : détail {cle}={valeur} aberrant")


def calculer_tiers(modeles: list[dict], categorie: dict) -> dict[str, str]:
    """Même calcul que l'app (CalculTiers.kt) : id du modèle -> tier, pour une catégorie."""
    cle, gaps = categorie["key"], categorie["gaps"][:4]
    notes = {m["id"]: m["scores"].get(cle) for m in modeles if m["scores"].get(cle) is not None}
    if not notes:
        return {}
    top = max(notes.values())
    tiers = {}
    for identifiant, score in notes.items():
        ecart = top - score
        index = next((i for i, g in enumerate(gaps) if ecart <= g + 1e-6), len(gaps))
        tiers[identifiant] = TIERS[min(index, len(TIERS) - 1)]
    return tiers


def calculer_changements(anciens: list[dict], nouveaux: list[dict], categories: list[dict]) -> list[dict]:
    """Ce qui a bougé entre deux versions : nouveaux modèles, modèles retirés, changements de tier."""
    ids_anciens = {m["id"] for m in anciens}
    ids_nouveaux = {m["id"] for m in nouveaux}
    changements = [
        {"type": "nouveau", "id": m["id"], "name": m["name"]} for m in nouveaux if m["id"] not in ids_anciens
    ] + [
        {"type": "retire", "id": m["id"], "name": m["name"]} for m in anciens if m["id"] not in ids_nouveaux
    ]
    noms = {m["id"]: m["name"] for m in nouveaux}
    for categorie in categories:
        avant, apres = calculer_tiers(anciens, categorie), calculer_tiers(nouveaux, categorie)
        for identifiant, tier in apres.items():
            ancien = avant.get(identifiant)
            if ancien is None or ancien == tier:
                continue
            changements.append({
                "type": "monte" if TIERS.index(tier) < TIERS.index(ancien) else "descend",
                "id": identifiant,
                "name": noms[identifiant],
                "category": categorie["key"],
                "from": ancien,
                "to": tier,
            })
    return changements


def fusionner_categories(existantes: list[dict] | None) -> list[dict]:
    """Les catégories du fichier (seuils réglés à la main conservés) + les nouvelles."""
    categories = [dict(c) for c in (existantes or CATEGORIES_PAR_DEFAUT)]
    cles = {c["key"] for c in categories}
    categories += [dict(c) for c in CATEGORIES_EN_PLUS if c["key"] not in cles]
    return categories


def reporter_notes(modeles: list[dict], existant: dict | None, cles: list[str]) -> None:
    """Reprend du fichier existant les notes [cles] (source complémentaire indisponible)."""
    anciens = (existant or {}).get("models", [])
    par_id = {m.get("id"): m for m in anciens}
    par_nom = {str(m.get("name", "")).lower(): m for m in anciens}
    for m in modeles:
        ancien = par_id.get(m["id"]) or par_nom.get(m["name"].lower()) or {}
        for cle in cles:
            v = (ancien.get("scores") or {}).get(cle)
            m["scores"][cle] = v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        for champ in ("capabilities", "benchmarks"):
            if champ in ancien and champ not in m:
                m[champ] = ancien[champ]


def enrichir(modeles: list[dict], extras: dict, existant: dict | None, journal=print) -> list[dict]:
    """Ajoute à chaque modèle ses notes Arena / Epoch, ses capacités et ses épreuves. Renvoie les sources utilisées."""
    utilisees = []
    arena = extras.get("arena") or {}
    epoch = extras.get("epoch")
    openrouter = extras.get("openrouter")
    a_reporter = [c for c in src.ARENA_CATEGORIES if c not in arena] + ([] if epoch is not None else ["eci"])
    reporter_notes(modeles, existant, a_reporter)

    for m in modeles:
        cle = src.cle_nom(m["name"])
        provisoire = []
        ci = (m.get("details") or {}).get("indexCi")
        if ci is not None and ci > MARGE_PROVISOIRE["global"]:
            provisoire.append("global")
        for cat, notes in arena.items():
            n = notes.get(cle)
            m["scores"][cat] = n["note"] if n else None
            if n and n["marge"] is not None and n["marge"] > MARGE_PROVISOIRE["arena"]:
                provisoire.append(cat)
        if epoch is not None:
            e = epoch.get(cle) or {}
            m["scores"]["eci"] = e.get("eci")
            if e.get("eciMarge") is not None:
                m.setdefault("details", {})["eciCi"] = e["eciMarge"]
                if e["eciMarge"] > MARGE_PROVISOIRE["eci"]:
                    provisoire.append("eci")
            if e.get("epreuves") or e.get("horizon"):
                m["benchmarks"] = {
                    "epreuves": [
                        {"nom": titre, "score": e["epreuves"][titre], "desc": desc}
                        for titre, _, _, _, desc in src.EPOCH_EPREUVES if titre in e.get("epreuves", {})
                    ],
                    "horizonMinutes": e.get("horizon"),
                }
            else:
                m.pop("benchmarks", None)
        if openrouter is not None:
            c = openrouter.get(cle)
            if c:
                m["capabilities"] = c
            else:
                m.pop("capabilities", None)
        if provisoire:
            m["uncertain"] = provisoire

    if arena:
        utilisees.append({"name": "Arena", "url": "https://arena.ai/leaderboard", "license": "CC BY 4.0", "role": "Votes des gens (Chat, Français, Écriture, Maths, Vision, Sites web, Images, Vidéo)"})
    if epoch is not None:
        utilisees.append({"name": "Epoch AI", "url": "https://epoch.ai/benchmarks", "license": "CC BY 4.0", "role": "Indice de capacités et épreuves détaillées"})
    if openrouter is not None:
        utilisees.append({"name": "OpenRouter", "url": "https://openrouter.ai/models", "license": "", "role": "Capacités (image, son, vidéo, contexte)"})

    # Ce qui n'a pas été reconnu : à ajouter dans sources.ALIAS si besoin.
    for nom_source, donnees in (("Arena", arena.get("chat")), ("Epoch", epoch), ("OpenRouter", openrouter)):
        if donnees is not None:
            manquants = [m["name"] for m in modeles if src.cle_nom(m["name"]) not in donnees]
            if manquants:
                journal(f"{nom_source} : pas trouvé pour {', '.join(manquants)}")
    return utilisees


def construire_medias(extras: dict, existant: dict | None) -> list[dict]:
    """Les classements des IA d'images et de vidéo (seuils réglés à la main conservés)."""
    anciens = {m.get("key"): m for m in (existant or {}).get("media", [])}
    medias = []
    for cle, (_, _, label, desc) in src.ARENA_MEDIAS.items():
        modeles = (extras.get("medias") or {}).get(cle)
        if not modeles:
            if cle in anciens:
                medias.append(anciens[cle])  # source indisponible : on garde la dernière version
            continue
        gaps = (anciens.get(cle) or {}).get("gaps") or GAPS_MEDIAS.get(cle, [15, 35, 60, 90])
        medias.append({"key": cle, "label": label, "desc": desc, "unit": "Elo", "gaps": gaps, "models": modeles})
    return medias


def construire(source: dict, existant: dict | None, extras: dict | None = None, journal=print) -> dict:
    lignes = source.get("rows")
    if not isinstance(lignes, list) or not lignes:
        raise DonneesInvalides("champ 'rows' absent ou vide : le format de l'export a peut-être changé")
    date = str(source.get("as_of") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise DonneesInvalides(f"date 'as_of' invalide : {date!r}")

    modeles = selectionner(regrouper_par_modele(lignes))
    if extras is None:
        # Sans sources complémentaires (tests, ou --sans-extras) : tout est repris du fichier existant.
        categories = (existant or {}).get("categories") or CATEGORIES_PAR_DEFAUT
        cles_extra = [c["key"] for c in categories if c["key"] not in CHAMPS]
        reporter_notes(modeles, existant, cles_extra)
        sources_en_plus = (existant or {}).get("sources", [])
        medias = (existant or {}).get("media", [])
    else:
        categories = fusionner_categories((existant or {}).get("categories"))
        sources_en_plus = enrichir(modeles, extras, existant, journal)
        medias = construire_medias(extras, existant)

    donnees = {
        "updatedAt": date,
        "source": {"name": "BenchLeader", "url": "https://www.benchleader.com", "license": "CC BY 4.0"},
        "categories": categories,
        "labs": {lab: url for lab, url in LIENS_LABOS.items() if any(m["lab"] == lab for m in modeles)},
        "models": modeles,
    }
    if sources_en_plus:
        donnees["sources"] = sources_en_plus
    if medias:
        donnees["media"] = medias
    valider(donnees)

    # Changements depuis la version précédente. S'il n'y en a aucun, on garde les derniers connus.
    changes = (existant or {}).get("changes")
    anciens = (existant or {}).get("models")
    if anciens:
        elements = calculer_changements(anciens, modeles, categories)
        if elements:
            changes = {"date": date, "since": (existant or {}).get("updatedAt"), "items": elements}
    if changes:
        donnees["changes"] = changes
    return donnees


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, help="fichier leaderboard.json local au lieu du téléchargement")
    parser.add_argument("--sortie", type=Path, default=SORTIE)
    parser.add_argument("--sans-extras", action="store_true", help="sans Arena / Epoch AI / OpenRouter")
    args = parser.parse_args()

    existant = None
    if args.sortie.exists():
        existant = json.loads(args.sortie.read_text(encoding="utf-8"))

    try:
        source = json.loads(args.source.read_text(encoding="utf-8")) if args.source else telecharger(SOURCE_URL)
        extras = None if args.sans_extras else src.recuperer_tout(journal=lambda t: print(t, file=sys.stderr))
        donnees = construire(source, existant, extras, journal=lambda t: print(t, file=sys.stderr))
    except Exception as erreur:  # réseau, JSON, format… : on ne touche à rien
        print(f"ÉCHEC, fichier inchangé : {erreur}", file=sys.stderr)
        return 1

    texte = json.dumps(donnees, ensure_ascii=False, indent=2) + "\n"
    if args.sortie.exists() and args.sortie.read_text(encoding="utf-8") == texte:
        print("Aucun changement.")
        return 0

    # Écriture atomique : fichier temporaire puis renommage.
    temporaire = args.sortie.with_suffix(".tmp")
    temporaire.write_text(texte, encoding="utf-8")
    temporaire.replace(args.sortie)
    print(f"Mis à jour : {len(donnees['models'])} modèles, données du {donnees['updatedAt']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

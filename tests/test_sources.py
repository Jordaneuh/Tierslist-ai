"""Tests des sources complémentaires (Arena, Epoch AI, OpenRouter), sans réseau."""

import io
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import sources as s  # noqa: E402
import update_tierlist as u  # noqa: E402
from test_update_tierlist import ligne, source  # noqa: E402


def arena(nom, note, bas=None, haut=None, votes=1000, lab="openai", licence="Proprietary"):
    return {
        "model_name": nom, "organization": lab, "license": licence, "rating": note,
        "rating_lower": bas if bas is not None else note - 5, "rating_upper": haut if haut is not None else note + 5,
        "vote_count": votes, "category": "overall", "leaderboard_publish_date": "2026-12-15",
    }


def zip_epoch():
    contenu = io.BytesIO()
    with zipfile.ZipFile(contenu, "w") as z:
        z.writestr("epoch_capabilities_index/eci_scores.csv",
                   "Model,Display name,eci,eci_ci_low,eci_ci_high,date\n"
                   "Modèle 0,Modèle 0,175.08,171.1,179.6,2026-12-11\n"
                   "Modèle 1,Modèle 1,160.0,159.0,161.0,2026-11-01\n")
        z.writestr("model_metadata.csv",
                   "model_version,model_group,date,display_name\n"
                   "modele-0_max,Modèle 0,2026-12-11,Modèle 0 (max)\n"
                   "modele-0_low,Modèle 0,2026-12-11,Modèle 0 (low)\n")
        z.writestr("gpqa_diamond.csv",
                   "Model version,mean_score,Best score (across scorers)\n"
                   "modele-0_max,0.9,0.965\nmodele-0_low,0.8,0.81\n")
        z.writestr("osworld_2_external.csv", "Model version,Binary accuracy,Name\n,0.42,Modèle 0\n")
        z.writestr("metr_time_horizons_external.csv", "Model version,Time horizon\nmodele-0_max,245.5\n")
    return contenu.getvalue()


class TestsSources(unittest.TestCase):
    def test_meme_modele_dune_source_a_lautre(self):
        for nom in ("OpenAI: GPT-6.3 Astra", "GPT-6.3 Astra (Max)", "gpt-6.3-astra", "GPT-6.3 Astra (batch)"):
            self.assertEqual(s.cle_nom(nom), "gpt 6.3 astra")

    def test_arena_meilleure_variante(self):
        notes = s.meilleures_notes_arena([
            arena("GPT-6.3 Astra (High)", 1500.4), arena("GPT-6.3 Astra (Max)", 1545.9, 1520, 1572), arena("Autre", 1400),
        ])
        self.assertEqual(notes["gpt 6.3 astra"]["note"], 1546)
        self.assertEqual(notes["gpt 6.3 astra"]["marge"], 26)
        self.assertEqual(len(notes), 2)

    def test_classement_images(self):
        l = s.liste_media([arena("Image-2 (Medium)", 1380), arena("Image-2", 1300), arena("Libre-20261103", 1350, lab="black-forest-labs", licence="Apache 2.0")])
        self.assertEqual([m["name"] for m in l], ["Image-2", "Libre"])  # sans réglage ni date
        self.assertEqual(l[0]["score"], 1380)
        self.assertTrue(l[1]["open"])
        self.assertEqual(l[1]["lab"], "Black Forest Labs")
        self.assertEqual(l[0]["lab"], "OpenAI")

    def test_epoch(self):
        e = s.lire_epoch(zip_epoch())
        m = e["modèle 0"]
        self.assertEqual(m["eci"], 175.1)
        self.assertEqual(m["eciMarge"], 4.2)
        self.assertEqual(m["epreuves"]["GPQA Diamond"], 96.5)  # meilleure version, en %
        self.assertEqual(m["epreuves"]["OSWorld"], 42.0)  # trouvé par la colonne « Name »
        self.assertEqual(m["horizon"], 245.5)

    def test_openrouter(self):
        c = s.lire_openrouter({"data": [
            {"name": "OpenAI: GPT-6.3 Astra", "context_length": 1048576,
             "architecture": {"input_modalities": ["text", "image", "audio"], "output_modalities": ["text"]},
             "supported_parameters": ["reasoning", "tools"]},
            {"name": "OpenAI: GPT-6.3 Astra (batch)", "context_length": 1},
        ]})
        a = c["gpt 6.3 astra"]
        self.assertEqual(a["entrees"], ["audio", "image", "text"])
        self.assertTrue(a["reflexion"])
        self.assertEqual(a["contexte"], 1048576)

    def test_construire_avec_les_sources(self):
        lignes = [ligne(i + 1, f"Modèle {i}", "high", index=80.0 - i) for i in range(12)]
        extras = {
            "arena": {cle: s.meilleures_notes_arena([arena("Modèle 0 (Max)", 1550, 1480, 1620), arena("Modèle 1", 1500)])
                      for cle in s.ARENA_CATEGORIES},
            "medias": {"image": s.liste_media([arena("Image-2", 1380)])},
            "epoch": s.lire_epoch(zip_epoch()),
            "openrouter": s.lire_openrouter({"data": [{"name": "Labo: Modèle 0", "architecture": {"input_modalities": ["text", "image"]}}]}),
        }
        d = u.construire(source(lignes), None, extras, journal=lambda t: None)
        m0, m1, m2 = d["models"][:3]
        cles = {c["key"] for c in d["categories"]}
        self.assertTrue({"chat", "francais", "eci", "webdev"} <= cles)
        self.assertEqual(m0["scores"]["francais"], 1550)
        self.assertEqual(m0["scores"]["eci"], 175.1)
        self.assertIn("francais", m0["uncertain"])  # marge ±70 : provisoire
        self.assertIn("eci", m0["uncertain"])  # marge ±4,2
        self.assertEqual(m0["capabilities"]["entrees"], ["image", "text"])
        self.assertEqual(m0["benchmarks"]["epreuves"][0]["nom"], "GPQA Diamond")
        self.assertEqual(m1["scores"]["chat"], 1500)
        self.assertNotIn("uncertain", m1)
        self.assertIsNone(m2["scores"]["chat"])
        self.assertEqual(d["media"][0]["key"], "image")
        self.assertEqual({x["name"] for x in d["sources"]}, {"Arena", "Epoch AI", "OpenRouter"})

    def test_source_en_panne_on_garde_lancienne_note(self):
        lignes = [ligne(i + 1, f"Modèle {i}", "high", index=80.0 - i) for i in range(12)]
        existant = {"models": [{"id": "modele-0", "name": "Modèle 0", "scores": {"chat": 1490, "francais": 1501}}]}
        d = u.construire(source(lignes), existant, {"arena": {}, "medias": {}, "epoch": None, "openrouter": None}, journal=lambda t: None)
        self.assertEqual(d["models"][0]["scores"]["chat"], 1490)
        self.assertEqual(d["models"][0]["scores"]["francais"], 1501)
        self.assertIsNone(d["models"][0]["scores"]["eci"])


if __name__ == "__main__":
    unittest.main()

# Tierslist-ai

Données de la **tier list des modèles d'IA** affichée dans l'app Dyme.

L'app lit un seul fichier, sans token :

```
https://raw.githubusercontent.com/Jordaneuh/Tierslist-ai/main/data/tierlist.json
```

## Mise à jour

Chaque lundi à 6h UTC, l'action `Mise à jour des données` :

1. télécharge l'export open data de BenchLeader (`/data/leaderboard.json`), puis les sources complémentaires
   (voir `scripts/sources.py`) : **Arena** (votes humains : Chat, Français, Écriture, Maths, Difficile, Vision,
   Sites web, et les classements Images / Retouche / Vidéo), **Epoch AI** (indice de capacités ECI et épreuves
   détaillées) et **OpenRouter** (capacités : image, son, vidéo, contexte, réflexion). Si l'une d'elles ne répond
   pas, ses notes sont reprises du fichier existant ;
2. garde une ligne par modèle (sa meilleure configuration), le top 30 et les meilleurs modèles open source ;
3. vérifie le résultat (au moins 10 modèles, scores dans des plages plausibles) ;
4. commite `data/tierlist.json` seulement s'il a changé.

En cas d'échec, le fichier n'est pas modifié et le job apparaît en rouge.
On peut aussi la lancer à la main : onglet **Actions → Mise à jour des données → Run workflow**.

### Contenu du fichier

- `models[].details` : raisonnement, maths, connaissances, marge d'incertitude (`indexCi`),
  vitesse (tokens/s), temps avant la réponse (s), prix entrée/sortie ($/M tokens) ;
- `models[].effort` et `models[].url` : réglage retenu et page BenchLeader du modèle ;
- `labs` : page officielle des nouveautés de chaque labo (liste `LIENS_LABOS` du script) ;
- `changes` : ce qui a bougé depuis la version précédente (nouveaux modèles, retraits,
  changements de tier par catégorie). S'il n'y a aucun changement, les derniers connus sont conservés.

### À savoir

- **Noms des modèles** : chaque source les écrit à sa façon (« GPT-6.3 Astra (Max) », « openai/gpt-6.3-astra »…).
  Le script les rapproche automatiquement ; s'il en rate un (liste affichée dans le journal de l'action),
  ajouter la correspondance dans `ALIAS` de `scripts/sources.py`.
- `models[].uncertain` : catégories où la note est encore incertaine (⏳ dans l'app) ;
  `models[].capabilities` (OpenRouter) et `models[].benchmarks` (Epoch AI) ; `media` : classements d'IA d'images et de vidéo.
- **Seuils des tiers** (`gaps`) : modifiables directement dans `data/tierlist.json`, ils sont conservés
  par le script. L'app les relit sans être recompilée.
- Tester en local : `python3 -m unittest discover tests`, puis `python3 scripts/update_tierlist.py`.

## Source et licence

Scores : [BenchLeader](https://www.benchleader.com), sous licence
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (index et scores de catégorie calculés par BenchLeader).
BenchLeader agrège des benchmarks publics ; chaque résultat reste attribué à son éditeur.
Les prix sont des tarifs publics des fournisseurs et ne sont pas couverts par cette licence.

Sources complémentaires :
- [Arena](https://arena.ai/leaderboard) (jeu de données `lmarena-ai/leaderboard-dataset`), licence CC BY 4.0 ;
- [Epoch AI](https://epoch.ai/benchmarks), licence CC BY 4.0 (« Epoch AI, Capabilities & benchmarking ») ;
- [OpenRouter](https://openrouter.ai/models) : liste publique des modèles (capacités seulement).

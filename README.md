# actionnable

> **Action (boursière) + actionnable** : un pipeline ETL qui consolide cours de bourse, résultats
> financiers internes et référentiel des sociétés pour produire des indicateurs prêts à décider :
> tendances, volatilité, RSI, marges et croissance par secteur.

## Contexte

Une institution financière suit un portefeuille de sociétés cotées sur plusieurs places (New York,
Paris, Francfort, Zurich, Tokyo, Johannesburg). Les données utiles sont dispersées :

| Source | Contenu | Particularités |
|---|---|---|
| **API Yahoo Finance** (yfinance) | cours journaliers (ouverture, haut, bas, clôture, clôture ajustée, volume) | index avec fuseau horaire, tickers parfois indisponibles, coupures réseau |
| **Fichier Excel interne** | résultats trimestriels (chiffre d'affaires, résultat net) et taux de change | tickers en minuscules, montants au format texte français (`1 234,5`), doublons, valeurs manquantes, devises locales |
| **Base SQL de référence** (MySQL) | sociétés : nom, secteur, région, pays, devise | source de vérité de la liste des sociétés suivies |

Le pipeline extrait ces trois sources, calcule avec Spark des indicateurs techniques et des KPI
financiers, charge le résultat dans un entrepôt PostgreSQL de façon idempotente, puis génère un
rapport HTML. Airflow le lance chaque soir de bourse et Metabase permet d'explorer l'entrepôt.

Le référentiel et le fichier Excel sont simulés par un générateur déterministe
(`sources/generate.py`) qui injecte volontairement des défauts réalistes. Si Yahoo Finance est
injoignable, le pipeline se replie sur des cours au format CSV.

## Architecture

```mermaid
flowchart LR
    Y[API Yahoo Finance] --> E
    X[Excel interne] --> E
    M[(MySQL<br/>référentiel)] --> E
    subgraph Airflow [DAG Airflow quotidien]
        V[verifier_sources] --> E[Extraction<br/>pandas - yfinance - SQLAlchemy]
        E --> T[Transformation<br/>PySpark]
        T --> L[Chargement<br/>transactionnel]
        L --> R[Rapport HTML]
        R --> C[controle_chargement]
    end
    L --> W[(PostgreSQL<br/>entrepôt + vues)]
    W --> MB[Metabase]
```

## Technologies

| Étape | Choix | Pourquoi |
|---|---|---|
| Extraction | Python - **yfinance** (API Yahoo Finance) - pandas - openpyxl - SQLAlchemy | API de marché, fichier Excel multi-feuilles, base SQL ; un ticker en échec n'arrête pas le run |
| Base de référence | **MySQL 8** | référentiel des sociétés (secteur, région, pays, devise) |
| Transformation | **PySpark** | fonctions de fenêtre par ticker (moyennes mobiles, écart type glissant, RSI, variations trimestrielles) ; le même code passe d'un mode local à un cluster |
| Chargement | **PostgreSQL 16** | entrepôt relationnel avec clés primaires, chargement idempotent dans une transaction, vues d'analyse |
| Orchestration | **Apache Airflow 2.10** | DAG planifié du lundi au vendredi, retries, contrôle avant et après chargement |
| Visualisation | **Metabase** + rapport HTML généré | exploration libre des vues ; rapport autonome à chaque run |
| Conteneurisation | Docker Compose | toute la pile démarre en une commande |

## Indicateurs calculés

**Sur les cours (table `fait_cours`)**, par ticker et par séance, après suppression des doublons et
des cours invalides :

- `rendement` : taux de variation journalier de la clôture ajustée ;
- `mm_courte` / `mm_longue` : moyennes mobiles (20 et 50 séances par défaut), nulles tant que la fenêtre n'est pas complète ;
- `volatilite` : écart type des rendements sur 20 séances, annualisé (racine de 252) ;
- `rsi` : indice de force relative sur 14 séances.

**Sur les résultats (table `fait_finances`)**, par société et par trimestre :

- conversion en dollars avec la feuille des taux de change ;
- `marge_nette` = résultat net / chiffre d'affaires ;
- `croissance_ca_trim` et `croissance_ca_annuelle` : variation du chiffre d'affaires par rapport au
  trimestre précédent et au même trimestre de l'année précédente (calculées seulement si le
  trimestre de comparaison existe vraiment).

Chaque ligne est enrichie avec le secteur, la région et le pays issus du référentiel ; un ticker
inconnu du référentiel ou une devise sans taux de change est écarté et signalé dans les logs.

## Modèle de l'entrepôt

| Objet | Rôle |
|---|---|
| `dim_societe` | sociétés suivies (rafraîchie depuis le référentiel) |
| `fait_cours` | cours et indicateurs techniques, clé (ticker, date) |
| `fait_finances` | KPI trimestriels, clé (ticker, année, trimestre) |
| `journal_runs` | historique des passages : début, fin, statut, volumes, message d'erreur |
| `v_derniers_cours` | dernière séance par société avec tendance (croisement des moyennes mobiles) et zone RSI (suracheté, survendu) |
| `v_performance_societes` | performance sur la période, écart au plus haut, volatilité moyenne |
| `v_kpi_secteurs` | chiffre d'affaires, résultat, marge et croissance agrégés par secteur et trimestre |

Le chargement remplace, dans une seule transaction, uniquement les données couvertes par le lot :
relancer le pipeline sur les mêmes données redonne exactement le même état, et un lot partiel
conserve l'historique déjà chargé.

## Rapport généré

À chaque run, `rapports/rapport_AAAA-MM-JJ.html` (et `rapports/dernier.html`) est produit à partir
des vues : situation au dernier cours, performance sur la période et KPI par secteur du dernier
trimestre.

![Aperçu du rapport](docs/apercu-rapport.png)

## Démarrage avec Docker

```bash
cp .env.example .env          # puis remplacer les mots de passe
docker compose up -d --build
```

- le service `initialisation` prépare la base Airflow, crée le compte `admin` et génère le
  référentiel MySQL ainsi que le fichier Excel interne dans `data/` ;
- Airflow : http://localhost:8080 (compte `admin`, mot de passe `AIRFLOW_ADMIN_PASSWORD`), DAG
  `actionnable_quotidien` ; il peut être déclenché à la main depuis l'interface ;
- Metabase : http://localhost:3000, puis ajouter la base PostgreSQL (hôte `postgres`, base
  `entrepot`, utilisateur `actionnable`) et partir des vues `v_*` ;
- les rapports apparaissent dans `rapports/`.

## Lancement en local (sans Docker)

Prérequis : Python 3.10+ et Java 11 ou 17 (pour Spark).

```bash
python -m venv .venv && source .venv/bin/activate   # .venv\Scripts\activate sous Windows
pip install -r requirements-dev.txt
python -m sources.generate --referentiel-url sqlite:///data/referentiel.db
export REFERENTIEL_URL=sqlite:///data/referentiel.db ENTREPOT_URL=sqlite:///data/entrepot.db
python -m actionnable.pipeline                        # toutes les étapes
python -m actionnable.pipeline --etape executer --fin 2026-12-04
```

Le schéma de l'entrepôt est décrit avec SQLAlchemy Core et les vues sont en SQL standard : le
pipeline fonctionne aussi sur SQLite, pratique pour les essais et les tests.

## Configuration

`config/config.yaml` (les valeurs `${VAR}` viennent des variables d'environnement) :

| Clé | Rôle |
|---|---|
| `periode.jours_historique` | profondeur d'historique des cours |
| `sources.cours.type` | `yahoo` (API) ou `fichier` (CSV au format d'export Yahoo) |
| `sources.excel_interne` | fichier Excel des résultats trimestriels |
| `sources.referentiel_url` / `entrepot_url` | URL SQLAlchemy des bases |
| `indicateurs.*` | fenêtres des moyennes mobiles, de la volatilité et du RSI |

## Tests

```bash
pytest
```

Une cinquantaine de tests couvrent la configuration, l'extraction (API simulée, Excel imparfait,
référentiel), chaque indicateur Spark sur des valeurs calculées à la main, le chargement
(idempotence, incrémental, annulation en cas d'erreur), les vues, le rapport, les contrôles et un
passage complet de bout en bout. La structure du DAG est vérifiée quand Airflow est installé.

## Structure

```
actionnable/
├── actionnable/
│   ├── config.py      # configuration YAML + variables d'environnement
│   ├── extract.py     # Yahoo Finance, CSV, Excel interne, référentiel SQL
│   ├── transform.py   # indicateurs PySpark
│   ├── load.py        # schéma, vues, chargement idempotent, journal des runs
│   ├── rapport.py     # rapport HTML
│   ├── controles.py   # contrôles avant / après chargement
│   └── pipeline.py    # point d'entrée (CLI et DAG)
├── dags/              # DAG Airflow
├── sources/           # générateur des données de démonstration
├── config/            # config.yaml
├── sql/               # initialisation PostgreSQL
├── tests/
├── Dockerfile
└── docker-compose.yml
```

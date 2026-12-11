"""Chargement transactionnel et idempotent dans l'entrepôt (PostgreSQL en production).

Le schéma est décrit avec SQLAlchemy Core : il fonctionne aussi sur SQLite, ce qui
permet de tester le chargement et les vues sans serveur.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import pandas as pd
from sqlalchemy import (
    BigInteger, Column, Date, DateTime, Float, Integer, MetaData, String, Table, Text,
    create_engine, delete, insert, inspect, text, update,
)
from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)

meta = MetaData()

dim_societe = Table(
    "dim_societe", meta,
    Column("ticker", String(16), primary_key=True),
    Column("nom", String(100), nullable=False),
    Column("secteur", String(50), nullable=False),
    Column("region", String(50), nullable=False),
    Column("pays", String(50), nullable=False),
    Column("devise", String(3), nullable=False),
)

fait_cours = Table(
    "fait_cours", meta,
    Column("ticker", String(16), primary_key=True),
    Column("date", Date, primary_key=True),
    Column("ouverture", Float), Column("haut", Float), Column("bas", Float),
    Column("cloture", Float), Column("cloture_ajustee", Float, nullable=False),
    Column("volume", BigInteger),
    Column("rendement", Float),
    Column("mm_courte", Float), Column("mm_longue", Float),
    Column("volatilite", Float), Column("rsi", Float),
)

fait_finances = Table(
    "fait_finances", meta,
    Column("ticker", String(16), primary_key=True),
    Column("annee", Integer, primary_key=True),
    Column("trimestre", Integer, primary_key=True),
    Column("devise", String(3), nullable=False),
    Column("chiffre_affaires", Float), Column("resultat_net", Float),
    Column("taux_usd", Float, nullable=False),
    Column("chiffre_affaires_usd", Float), Column("resultat_net_usd", Float),
    Column("marge_nette", Float),
    Column("croissance_ca_trim", Float), Column("croissance_ca_annuelle", Float),
)

journal_runs = Table(
    "journal_runs", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("debut", DateTime(timezone=True), nullable=False),
    Column("fin", DateTime(timezone=True)),
    Column("statut", String(10), nullable=False),
    Column("nb_cours", Integer), Column("nb_finances", Integer),
    Column("message", Text),
)

# Vues d'analyse, en SQL standard (fonctions de fenêtre) : utilisées par les rapports et Metabase.
VUES = {
    "v_derniers_cours": """
        SELECT c.ticker, s.nom, s.secteur, s.region, c.date, c.cloture_ajustee, c.rendement,
               c.mm_courte, c.mm_longue, c.volatilite, c.rsi,
               CASE
                 WHEN c.mm_courte IS NULL OR c.mm_longue IS NULL THEN 'indéterminé'
                 WHEN c.mm_courte > c.mm_longue THEN 'haussier'
                 ELSE 'baissier'
               END AS tendance,
               CASE WHEN c.rsi >= 70 THEN 'suracheté' WHEN c.rsi <= 30 THEN 'survendu' ELSE 'neutre' END AS zone_rsi
        FROM (
            SELECT fc.*, ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY date DESC) AS rang
            FROM fait_cours fc
        ) c
        JOIN dim_societe s ON s.ticker = c.ticker
        WHERE c.rang = 1""",
    "v_performance_societes": """
        SELECT b.ticker, s.nom, s.secteur, s.region, b.premiere_date, b.derniere_date,
               b.dernier / b.premier - 1 AS performance,
               b.dernier / b.plus_haut - 1 AS ecart_plus_haut,
               b.volatilite_moyenne
        FROM (
            SELECT ticker, MIN(date) AS premiere_date, MAX(date) AS derniere_date,
                   MAX(premier) AS premier, MAX(dernier) AS dernier,
                   MAX(cloture_ajustee) AS plus_haut, AVG(volatilite) AS volatilite_moyenne
            FROM (
                SELECT ticker, date, cloture_ajustee, volatilite,
                       FIRST_VALUE(cloture_ajustee) OVER (PARTITION BY ticker ORDER BY date) AS premier,
                       FIRST_VALUE(cloture_ajustee) OVER (PARTITION BY ticker ORDER BY date DESC) AS dernier
                FROM fait_cours
            ) x
            GROUP BY ticker
        ) b
        JOIN dim_societe s ON s.ticker = b.ticker""",
    "v_kpi_secteurs": """
        SELECT s.secteur, f.annee, f.trimestre,
               COUNT(*) AS nb_societes,
               SUM(f.chiffre_affaires_usd) AS chiffre_affaires_usd,
               SUM(f.resultat_net_usd) AS resultat_net_usd,
               SUM(f.resultat_net_usd) / NULLIF(SUM(f.chiffre_affaires_usd), 0) AS marge_nette,
               AVG(f.croissance_ca_annuelle) AS croissance_ca_annuelle_moyenne
        FROM fait_finances f
        JOIN dim_societe s ON s.ticker = f.ticker
        GROUP BY s.secteur, f.annee, f.trimestre""",
}


def moteur(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def initialiser(engine: Engine) -> None:
    """Crée les tables manquantes et (re)crée les vues."""
    meta.create_all(engine)
    with engine.begin() as cnx:
        for nom, requete in VUES.items():
            cnx.execute(text(f"DROP VIEW IF EXISTS {nom}"))
            cnx.execute(text(f"CREATE VIEW {nom} AS {requete}"))


def _enregistrements(df: pd.DataFrame, colonnes: list[str]) -> list[dict]:
    propre = df[colonnes].astype(object).where(df[colonnes].notna(), None)
    return propre.to_dict(orient="records")


def preparer_cours(df: pd.DataFrame, moyennes_mobiles: list[int]) -> pd.DataFrame:
    """Expose la plus courte et la plus longue des moyennes mobiles configurées (mm_20, mm_50...)
    sous les noms stables mm_courte / mm_longue utilisés par l'entrepôt."""
    courte, longue = min(moyennes_mobiles), max(moyennes_mobiles)
    df = df.copy()
    df["mm_courte"] = df[f"mm_{courte}"]
    df["mm_longue"] = df[f"mm_{longue}"] if longue != courte else None
    return df


def charger(engine: Engine, societes: pd.DataFrame, cours: pd.DataFrame, finances: pd.DataFrame) -> dict:
    """Remplace, dans une seule transaction, les données couvertes par ce lot.

    - dim_societe : rafraîchie entièrement depuis le référentiel ;
    - fait_cours : lignes des tickers du lot sur la période du lot remplacées ;
    - fait_finances : trimestres des tickers du lot remplacés.
    Relancer le pipeline sur les mêmes données donne donc exactement le même état.
    """
    col_soc = [c.name for c in dim_societe.columns]
    col_cours = [c.name for c in fait_cours.columns]
    col_fin = [c.name for c in fait_finances.columns]
    with engine.begin() as cnx:
        # Les faits référencent les sociétés : on retire d'abord les faits des sociétés disparues
        tickers_ref = list(societes["ticker"])
        cnx.execute(delete(fait_cours).where(fait_cours.c.ticker.notin_(tickers_ref)))
        cnx.execute(delete(fait_finances).where(fait_finances.c.ticker.notin_(tickers_ref)))
        cnx.execute(delete(dim_societe))
        cnx.execute(insert(dim_societe), _enregistrements(societes, col_soc))

        if not cours.empty:
            tickers = sorted(cours["ticker"].unique())
            cnx.execute(delete(fait_cours).where(
                fait_cours.c.ticker.in_(tickers),
                fait_cours.c.date.between(cours["date"].min(), cours["date"].max()),
            ))
            cnx.execute(insert(fait_cours), _enregistrements(cours, col_cours))
        if not finances.empty:
            tickers = sorted(finances["ticker"].unique())
            cnx.execute(delete(fait_finances).where(fait_finances.c.ticker.in_(tickers)))
            cnx.execute(insert(fait_finances), _enregistrements(finances, col_fin))
    stats = {"societes": len(societes), "cours": len(cours), "finances": len(finances)}
    log.info("chargement terminé : %s", stats)
    return stats


def ouvrir_run(engine: Engine) -> int:
    with engine.begin() as cnx:
        res = cnx.execute(insert(journal_runs).values(debut=datetime.now(timezone.utc), statut="en_cours"))
        return res.inserted_primary_key[0]


def fermer_run(engine: Engine, run_id: int, statut: str, nb_cours: int = 0, nb_finances: int = 0,
               message: str | None = None) -> None:
    with engine.begin() as cnx:
        cnx.execute(update(journal_runs).where(journal_runs.c.id == run_id).values(
            fin=datetime.now(timezone.utc), statut=statut, nb_cours=nb_cours,
            nb_finances=nb_finances, message=(message or "")[:2000] or None,
        ))


def tables_presentes(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())

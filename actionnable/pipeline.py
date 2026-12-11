"""Orchestration d'un passage complet : extraction -> transformation Spark -> chargement -> rapport.

Utilisation : python -m actionnable.pipeline [--config config/config.yaml] [--fin AAAA-MM-JJ] [--etape ...]
Le même point d'entrée est appelé par le DAG Airflow.
"""
from __future__ import annotations

import argparse
import logging
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from actionnable import extract, load
from actionnable.config import Config, charger_config

log = logging.getLogger("actionnable")


def extraire(cfg: Config, fin: date) -> dict[str, pd.DataFrame]:
    """Lit les trois sources ; la liste des tickers vient du référentiel SQL."""
    referentiel = extract.extraire_referentiel(cfg.referentiel_url)
    tickers = list(referentiel["ticker"])
    debut = fin - timedelta(days=cfg.jours_historique)
    if cfg.source_cours == "yahoo":
        try:
            cours = extract.extraire_cours_yahoo(tickers, debut, fin)
        except extract.ExtractionError:
            if not cfg.dossier_csv.is_dir():
                raise
            log.warning("Yahoo Finance indisponible : repli sur les fichiers CSV de %s", cfg.dossier_csv)
            cours = extract.extraire_cours_fichiers(cfg.dossier_csv, tickers, debut, fin)
    else:
        cours = extract.extraire_cours_fichiers(cfg.dossier_csv, tickers, debut, fin)
    resultats, taux = extract.extraire_finances_excel(cfg.excel_interne)
    log.info("extraction : %d sociétés, %d cours, %d lignes de résultats", len(referentiel), len(cours), len(resultats))
    return {"referentiel": referentiel, "cours": cours, "resultats": resultats, "taux": taux}


def transformer(cfg: Config, brut: dict[str, pd.DataFrame], spark=None) -> dict[str, pd.DataFrame]:
    """Calculs Spark puis retour en pandas (volumes modestes une fois agrégés)."""
    from actionnable import transform
    from actionnable.spark import session_spark

    spark = spark or session_spark()
    ref = transform.vers_spark(spark, brut["referentiel"], transform.SCHEMA_REFERENTIEL)
    cours = transform.vers_spark(spark, brut["cours"], transform.SCHEMA_COURS)
    resultats = transform.vers_spark(spark, brut["resultats"], transform.SCHEMA_RESULTATS)
    taux = transform.vers_spark(spark, brut["taux"], transform.SCHEMA_TAUX)

    cours_t = transform.transformer_cours(cours, ref, cfg.indicateurs).toPandas()
    finances_t = transform.transformer_finances(resultats, taux, ref).toPandas()
    cours_t = load.preparer_cours(cours_t, cfg.indicateurs.moyennes_mobiles)

    cfg.dossier_staging.mkdir(parents=True, exist_ok=True)
    cours_t.to_csv(cfg.dossier_staging / "cours.csv", index=False)
    finances_t.to_csv(cfg.dossier_staging / "finances.csv", index=False)
    return {"societes": brut["referentiel"], "cours": cours_t, "finances": finances_t}


def executer(cfg: Config, fin: date | None = None, spark=None) -> dict:
    """Un passage complet, tracé dans journal_runs (statut ok ou echec)."""
    fin = fin or date.today()
    engine = load.moteur(cfg.entrepot_url)
    try:
        load.initialiser(engine)
        run_id = load.ouvrir_run(engine)
        try:
            donnees = transformer(cfg, extraire(cfg, fin), spark=spark)
            stats = load.charger(engine, donnees["societes"], donnees["cours"], donnees["finances"])
            from actionnable.rapport import generer_rapport

            chemin = generer_rapport(engine, cfg.dossier_rapports)
            stats["rapport"] = str(chemin)
        except Exception as exc:
            load.fermer_run(engine, run_id, "echec", message=f"{type(exc).__name__}: {exc}")
            raise
        load.fermer_run(engine, run_id, "ok", nb_cours=stats["cours"], nb_finances=stats["finances"])
        return stats
    finally:
        engine.dispose()


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
    p = argparse.ArgumentParser(description="Pipeline ETL financier actionnable")
    p.add_argument("--config", default="config/config.yaml")
    p.add_argument("--fin", type=date.fromisoformat, default=None, help="dernier jour de cours (défaut : aujourd'hui)")
    p.add_argument("--etape", choices=["verifier", "executer", "controler", "tout"], default="tout",
                   help="étape à lancer (utilisé par le DAG Airflow)")
    args = p.parse_args(argv)
    cfg = charger_config(Path(args.config))
    from actionnable import controles

    if args.etape in ("verifier", "tout"):
        controles.verifier_sources(cfg)
    if args.etape in ("executer", "tout"):
        stats = executer(cfg, fin=args.fin)
        log.info("pipeline terminé : %s", stats)
    if args.etape in ("controler", "tout"):
        controles.controler_chargement(cfg)


if __name__ == "__main__":
    main()

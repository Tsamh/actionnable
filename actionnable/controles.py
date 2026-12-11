"""Contrôles exécutés par l'orchestrateur avant et après le pipeline."""
from __future__ import annotations

import logging

from sqlalchemy import create_engine, func, select, text

from actionnable import load
from actionnable.config import Config

log = logging.getLogger(__name__)


class ControleError(RuntimeError):
    """Un contrôle bloquant a échoué."""


def verifier_sources(cfg: Config) -> None:
    """Le référentiel SQL répond et le fichier Excel interne est présent."""
    if not cfg.excel_interne.exists():
        raise ControleError(f"fichier Excel interne absent : {cfg.excel_interne}")
    if cfg.source_cours == "fichier" and not cfg.dossier_csv.is_dir():
        raise ControleError(f"dossier des cours absent : {cfg.dossier_csv}")
    moteur = create_engine(cfg.referentiel_url)
    try:
        with moteur.connect() as cnx:
            nb = cnx.execute(text("SELECT COUNT(*) FROM societes")).scalar()
    except Exception as exc:
        raise ControleError(f"référentiel injoignable : {type(exc).__name__}") from exc
    finally:
        moteur.dispose()
    if not nb:
        raise ControleError("le référentiel des sociétés est vide")
    log.info("sources OK : %d sociétés au référentiel", nb)


def controler_chargement(cfg: Config) -> dict:
    """Après chargement : dernier run en succès, chaque société a des cours et des résultats."""
    engine = load.moteur(cfg.entrepot_url)
    try:
        with engine.connect() as cnx:
            dernier = cnx.execute(
                select(load.journal_runs.c.statut).order_by(load.journal_runs.c.id.desc()).limit(1)
            ).scalar()
            if dernier != "ok":
                raise ControleError(f"le dernier passage du pipeline n'est pas en succès (statut : {dernier})")
            societes = set(cnx.execute(select(load.dim_societe.c.ticker)).scalars())
            avec_cours = set(cnx.execute(select(load.fait_cours.c.ticker).distinct()).scalars())
            avec_fin = set(cnx.execute(select(load.fait_finances.c.ticker).distinct()).scalars())
            derniere_date = cnx.execute(select(func.max(load.fait_cours.c.date))).scalar()
    finally:
        engine.dispose()
    sans_cours, sans_fin = sorted(societes - avec_cours), sorted(societes - avec_fin)
    if not societes or len(sans_cours) == len(societes):
        raise ControleError("aucun cours chargé dans l'entrepôt")
    if sans_cours:
        log.warning("sociétés sans cours : %s", sans_cours)
    if sans_fin:
        log.warning("sociétés sans résultats financiers : %s", sans_fin)
    bilan = {"societes": len(societes), "sans_cours": sans_cours, "sans_finances": sans_fin,
             "derniere_date": str(derniere_date)}
    log.info("contrôle du chargement : %s", bilan)
    return bilan

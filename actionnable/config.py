"""Chargement de la configuration YAML avec substitution des variables d'environnement."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_VAR = re.compile(r"\$\{([A-Z0-9_]+)\}")


class ConfigError(ValueError):
    """Configuration absente ou invalide."""


def _substituer(valeur):
    if isinstance(valeur, str):
        def remplacer(m):
            nom = m.group(1)
            if nom not in os.environ:
                raise ConfigError(f"variable d'environnement manquante : {nom}")
            return os.environ[nom]
        return _VAR.sub(remplacer, valeur)
    if isinstance(valeur, dict):
        return {k: _substituer(v) for k, v in valeur.items()}
    if isinstance(valeur, list):
        return [_substituer(v) for v in valeur]
    return valeur


@dataclass
class Indicateurs:
    moyennes_mobiles: list[int] = field(default_factory=lambda: [20, 50])
    fenetre_volatilite: int = 20
    fenetre_rsi: int = 14
    jours_bourse_par_an: int = 252


@dataclass
class Config:
    jours_historique: int
    source_cours: str
    dossier_csv: Path
    excel_interne: Path
    referentiel_url: str
    entrepot_url: str
    dossier_staging: Path
    dossier_rapports: Path
    indicateurs: Indicateurs


def _entier_positif(valeur, nom: str) -> int:
    if isinstance(valeur, bool) or not isinstance(valeur, int) or valeur <= 0:
        raise ConfigError(f"{nom} doit être un entier strictement positif (reçu : {valeur!r})")
    return valeur


def charger_config(chemin: str | Path) -> Config:
    chemin = Path(chemin)
    try:
        brut = yaml.safe_load(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"fichier de configuration introuvable : {chemin}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML invalide dans {chemin} : {exc}") from exc
    if not isinstance(brut, dict):
        raise ConfigError(f"{chemin} doit contenir un dictionnaire")
    brut = _substituer(brut)
    try:
        sources = brut["sources"]
        cours = sources["cours"]
        ind = brut.get("indicateurs", {}) or {}
        source_cours = cours.get("type", "yahoo")
        if source_cours not in ("yahoo", "fichier"):
            raise ConfigError(f"sources.cours.type doit valoir yahoo ou fichier (reçu : {source_cours!r})")
        mm = ind.get("moyennes_mobiles", [20, 50])
        if not isinstance(mm, list) or not mm:
            raise ConfigError("indicateurs.moyennes_mobiles doit être une liste non vide")
        indicateurs = Indicateurs(
            moyennes_mobiles=[_entier_positif(n, "indicateurs.moyennes_mobiles") for n in mm],
            fenetre_volatilite=_entier_positif(ind.get("fenetre_volatilite", 20), "indicateurs.fenetre_volatilite"),
            fenetre_rsi=_entier_positif(ind.get("fenetre_rsi", 14), "indicateurs.fenetre_rsi"),
            jours_bourse_par_an=_entier_positif(ind.get("jours_bourse_par_an", 252), "indicateurs.jours_bourse_par_an"),
        )
        return Config(
            jours_historique=_entier_positif(brut["periode"]["jours_historique"], "periode.jours_historique"),
            source_cours=source_cours,
            dossier_csv=Path(cours.get("dossier_csv", "data/cours")),
            excel_interne=Path(sources["excel_interne"]),
            referentiel_url=sources["referentiel_url"],
            entrepot_url=brut["entrepot_url"],
            dossier_staging=Path(brut.get("dossier_staging", "data/staging")),
            dossier_rapports=Path(brut.get("dossier_rapports", "rapports")),
            indicateurs=indicateurs,
        )
    except (KeyError, TypeError) as exc:
        raise ConfigError(f"clé manquante ou mal formée dans {chemin} : {exc}") from exc

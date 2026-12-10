"""Extraction des trois sources : cours (Yahoo Finance ou CSV), Excel interne, base SQL de référence."""
from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path
from typing import Callable

import pandas as pd
from sqlalchemy import create_engine, text

log = logging.getLogger(__name__)

COLONNES_COURS = ["date", "ticker", "ouverture", "haut", "bas", "cloture", "cloture_ajustee", "volume"]
_RENOMMAGE_YAHOO = {
    "Date": "date", "Open": "ouverture", "High": "haut", "Low": "bas",
    "Close": "cloture", "Adj Close": "cloture_ajustee", "Volume": "volume",
}


class ExtractionError(RuntimeError):
    """Une source n'a pas pu être lue."""


def _normaliser_cours(brut: pd.DataFrame, ticker: str) -> pd.DataFrame:
    df = brut.reset_index() if "Date" not in brut.columns else brut.copy()
    manquantes = {"Date", "Open", "High", "Low", "Close", "Volume"} - set(df.columns)
    if manquantes:
        raise ExtractionError(f"{ticker} : colonnes absentes {sorted(manquantes)}")
    if "Adj Close" not in df.columns:
        df["Adj Close"] = df["Close"]
    df = df.rename(columns=_RENOMMAGE_YAHOO)
    dates = pd.to_datetime(df["date"], utc=False)
    if getattr(dates.dt, "tz", None) is not None:
        dates = dates.dt.tz_localize(None)
    df["date"] = dates.dt.date
    df["ticker"] = ticker
    return df[COLONNES_COURS]


def _historique_yfinance(ticker: str, debut: date, fin: date) -> pd.DataFrame:
    import yfinance as yf  # import local : inutile pour la source fichier et les tests

    return yf.Ticker(ticker).history(start=debut.isoformat(), end=fin.isoformat(), auto_adjust=False)


def extraire_cours_yahoo(
    tickers: list[str],
    debut: date,
    fin: date,
    historique: Callable[[str, date, date], pd.DataFrame] = _historique_yfinance,
) -> pd.DataFrame:
    """Télécharge les cours journaliers ticker par ticker. Un ticker en échec est journalisé et ignoré."""
    morceaux, echecs = [], []
    for ticker in tickers:
        try:
            brut = historique(ticker, debut, fin)
            if brut is None or brut.empty:
                raise ExtractionError("aucune donnée renvoyée")
            morceaux.append(_normaliser_cours(brut, ticker))
        except Exception as exc:  # une API externe peut échouer de multiples façons
            log.warning("cours %s ignorés : %s", ticker, exc)
            echecs.append(ticker)
    if not morceaux:
        raise ExtractionError(f"aucun cours récupéré depuis Yahoo Finance (échecs : {echecs})")
    log.info("cours Yahoo : %d tickers OK, %d en échec", len(morceaux), len(echecs))
    return pd.concat(morceaux, ignore_index=True)


def extraire_cours_fichiers(dossier: Path, tickers: list[str], debut: date, fin: date) -> pd.DataFrame:
    """Lit un CSV par ticker (format d'export Yahoo Finance) et filtre la période."""
    morceaux = []
    for ticker in tickers:
        chemin = Path(dossier) / f"{ticker}.csv"
        if not chemin.exists():
            log.warning("fichier de cours absent : %s", chemin)
            continue
        df = _normaliser_cours(pd.read_csv(chemin), ticker)
        morceaux.append(df[(df["date"] >= debut) & (df["date"] <= fin)])
    if not morceaux:
        raise ExtractionError(f"aucun fichier de cours trouvé dans {dossier}")
    return pd.concat(morceaux, ignore_index=True)


def _montant(valeur) -> float | None:
    """Convertit '1 234,5', '1 234,5', 1234.5 ou None en float."""
    if valeur is None or (isinstance(valeur, float) and pd.isna(valeur)):
        return None
    if isinstance(valeur, (int, float)):
        return float(valeur)
    texte = re.sub(r"[\s  ]", "", str(valeur)).replace(",", ".")
    if texte in ("", "-", "nan"):
        return None
    try:
        return float(texte)
    except ValueError:
        log.warning("montant illisible ignoré : %r", valeur)
        return None


_TRIMESTRE = re.compile(r"^\s*T([1-4])\s+(\d{4})\s*$", re.IGNORECASE)


def extraire_finances_excel(chemin: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Lit les feuilles 'resultats' et 'taux_change' du fichier Excel interne et normalise les formats."""
    chemin = Path(chemin)
    if not chemin.exists():
        raise ExtractionError(f"fichier Excel interne introuvable : {chemin}")
    try:
        feuilles = pd.read_excel(chemin, sheet_name=["resultats", "taux_change"], dtype=object)
    except ValueError as exc:
        raise ExtractionError(f"{chemin} : feuille attendue absente ({exc})") from exc
    brut = feuilles["resultats"]
    lignes = []
    for _, r in brut.iterrows():
        m = _TRIMESTRE.match(str(r.get("Trimestre", "")))
        ticker = str(r.get("Ticker", "")).strip().upper()
        if not m or not ticker or ticker == "NAN":
            log.warning("ligne Excel ignorée (ticker ou trimestre invalide) : %s", dict(r))
            continue
        lignes.append({
            "ticker": ticker,
            "annee": int(m.group(2)),
            "trimestre": int(m.group(1)),
            "chiffre_affaires": _montant(r.get("Chiffre d'affaires (M)")),
            "resultat_net": _montant(r.get("Résultat net (M)")),
            "devise": str(r.get("Devise", "")).strip().upper(),
        })
    resultats = pd.DataFrame(lignes, columns=["ticker", "annee", "trimestre", "chiffre_affaires", "resultat_net", "devise"])
    taux = feuilles["taux_change"].rename(columns={"Devise": "devise", "Taux USD": "taux_usd"})
    taux["devise"] = taux["devise"].astype(str).str.strip().str.upper()
    taux["taux_usd"] = taux["taux_usd"].map(_montant)
    return resultats, taux[["devise", "taux_usd"]].dropna()


def extraire_referentiel(url: str) -> pd.DataFrame:
    """Lit la table des sociétés (secteur, région, pays, devise) dans la base de référence."""
    moteur = create_engine(url)
    try:
        with moteur.connect() as cnx:
            df = pd.read_sql(text("SELECT ticker, nom, secteur, region, pays, devise FROM societes"), cnx)
    except Exception as exc:
        raise ExtractionError(f"lecture du référentiel impossible : {type(exc).__name__}") from exc
    finally:
        moteur.dispose()
    if df.empty:
        raise ExtractionError("le référentiel des sociétés est vide")
    return df

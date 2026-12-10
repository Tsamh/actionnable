"""Génère des données de démonstration réalistes et déterministes.

- un référentiel SQL des sociétés (secteur, région, pays, devise) ;
- le fichier Excel interne des résultats trimestriels, volontairement imparfait
  (tickers en minuscules, montants au format texte français, doublons, valeurs manquantes) ;
- des cours journaliers au format CSV (mouvement brownien géométrique), utilisés quand
  l'API Yahoo Finance n'est pas joignable ou pour les tests.

Utilisation : python -m sources.generate --referentiel-url sqlite:///data/referentiel.db
"""
from __future__ import annotations

import argparse
import math
import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, text

from sources.societes import SOCIETES, TAUX_USD


def creer_referentiel(url: str) -> int:
    """Crée (ou remplace) la table societes dans la base de référence."""
    moteur = create_engine(url)
    with moteur.begin() as cnx:
        cnx.execute(text("DROP TABLE IF EXISTS societes"))
        cnx.execute(text(
            "CREATE TABLE societes ("
            " ticker VARCHAR(16) PRIMARY KEY, nom VARCHAR(100) NOT NULL,"
            " secteur VARCHAR(50) NOT NULL, region VARCHAR(50) NOT NULL,"
            " pays VARCHAR(50) NOT NULL, devise CHAR(3) NOT NULL)"
        ))
        cnx.execute(
            text("INSERT INTO societes VALUES (:t, :n, :s, :r, :p, :d)"),
            [dict(t=t, n=n, s=s, r=r, p=p, d=d) for t, n, s, r, p, d in SOCIETES],
        )
    moteur.dispose()
    return len(SOCIETES)


def _format_fr(montant: float) -> str:
    """1234567.8 -> '1 234 567,8' (comme dans un export comptable)."""
    return f"{montant:,.1f}".replace(",", " ").replace(".", ",")


def creer_excel_interne(chemin: Path, annee_fin: int = 2026, nb_trimestres: int = 8, graine: int = 6) -> int:
    rng = random.Random(graine)
    lignes = []
    trimestres = []
    annee, t = annee_fin, 3
    for _ in range(nb_trimestres):
        trimestres.append((annee, t))
        t -= 1
        if t == 0:
            annee, t = annee - 1, 4
    trimestres.reverse()
    for i, (ticker, _nom, _sect, _reg, _pays, devise) in enumerate(SOCIETES):
        ca = rng.uniform(5_000, 90_000) / TAUX_USD[devise]  # chiffre d'affaires en millions, devise locale
        marge = rng.uniform(0.04, 0.30)
        for annee, t in trimestres:
            ca *= 1 + rng.gauss(0.015, 0.04)
            rn = ca * (marge + rng.gauss(0, 0.02))
            ligne = {
                "Ticker": ticker.lower() if i % 4 == 0 else ticker,
                "Trimestre": f"T{t} {annee}",
                "Chiffre d'affaires (M)": _format_fr(ca) if i % 3 == 0 else round(ca, 1),
                "Résultat net (M)": round(rn, 1),
                "Devise": devise,
            }
            lignes.append(ligne)
    # Défauts réalistes : un doublon, une valeur manquante
    lignes.append(dict(lignes[3]))
    lignes[10]["Résultat net (M)"] = None
    resultats = pd.DataFrame(lignes)
    taux = pd.DataFrame([{"Devise": d, "Taux USD": v} for d, v in TAUX_USD.items()])
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(chemin, engine="openpyxl") as ecrivain:
        resultats.to_excel(ecrivain, sheet_name="resultats", index=False)
        taux.to_excel(ecrivain, sheet_name="taux_change", index=False)
    return len(resultats)


def generer_cours(dossier: Path, fin: date, nb_jours: int = 400, graine: int = 6) -> int:
    """Un CSV par ticker, colonnes au format Yahoo (Date, Open, High, Low, Close, Adj Close, Volume)."""
    rng = random.Random(graine)
    dossier.mkdir(parents=True, exist_ok=True)
    jours = [fin - timedelta(days=k) for k in range(nb_jours)][::-1]
    jours = [j for j in jours if j.weekday() < 5]
    total = 0
    for ticker, *_ in SOCIETES:
        prix = rng.uniform(20, 400)
        derive, vol = rng.uniform(-0.0002, 0.0008), rng.uniform(0.01, 0.025)
        lignes = []
        for j in jours:
            ouverture = prix
            prix = prix * math.exp(derive - vol * vol / 2 + vol * rng.gauss(0, 1))
            haut = max(ouverture, prix) * (1 + abs(rng.gauss(0, vol / 3)))
            bas = min(ouverture, prix) * (1 - abs(rng.gauss(0, vol / 3)))
            lignes.append({
                "Date": j.isoformat(), "Open": round(ouverture, 4), "High": round(haut, 4),
                "Low": round(bas, 4), "Close": round(prix, 4), "Adj Close": round(prix, 4),
                "Volume": int(rng.uniform(5e5, 2e7)),
            })
        pd.DataFrame(lignes).to_csv(dossier / f"{ticker}.csv", index=False)
        total += len(lignes)
    return total


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description="Génère les données de démonstration d'actionnable")
    p.add_argument("--referentiel-url", default="sqlite:///data/referentiel.db")
    p.add_argument("--excel", default="data/finances_internes.xlsx")
    p.add_argument("--dossier-cours", default="data/cours")
    p.add_argument("--sans-cours", action="store_true", help="ne pas générer les CSV de cours")
    args = p.parse_args(argv)
    if args.referentiel_url.startswith("sqlite:///"):
        Path(args.referentiel_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    print(f"référentiel : {creer_referentiel(args.referentiel_url)} sociétés")
    print(f"excel interne : {creer_excel_interne(Path(args.excel))} lignes")
    if not args.sans_cours:
        print(f"cours CSV : {generer_cours(Path(args.dossier_cours), date.today())} lignes")


if __name__ == "__main__":
    main()

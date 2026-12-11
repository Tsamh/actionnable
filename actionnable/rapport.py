"""Rapport analytique HTML autonome, généré à partir des vues de l'entrepôt."""
from __future__ import annotations

import html
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

_STYLE = """
body{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:2rem auto;max-width:1100px;color:#1f2933}
h1{margin-bottom:.2rem}p.sous-titre{color:#616e7c;margin-top:0}
table{border-collapse:collapse;width:100%;margin:1rem 0 2rem;font-size:.9rem}
th,td{padding:.4rem .6rem;border-bottom:1px solid #e4e7eb;text-align:right}
th{background:#f5f7fa;text-align:right}td:nth-child(-n+3),th:nth-child(-n+3){text-align:left}
.pos{color:#1b7f4c}.neg{color:#b42318}
"""


def _pct(v) -> str:
    if v is None or pd.isna(v):
        return "-"
    classe = "pos" if v >= 0 else "neg"
    return f'<span class="{classe}">{v * 100:+.1f} %</span>'


def _pct_neutre(v) -> str:
    return "-" if v is None or pd.isna(v) else f"{v * 100:.1f} %"


def _nombre(v, decimales=2) -> str:
    return "-" if v is None or pd.isna(v) else f"{v:,.{decimales}f}".replace(",", " ")


LIBELLES = {
    "ticker": "Ticker", "nom": "Société", "secteur": "Secteur", "date": "Date",
    "cloture_ajustee": "Clôture ajustée", "rendement": "Variation du jour", "volatilite": "Volatilité",
    "rsi": "RSI", "tendance": "Tendance", "zone_rsi": "Zone RSI", "premiere_date": "Début",
    "derniere_date": "Fin", "performance": "Performance", "ecart_plus_haut": "Écart au plus haut",
    "volatilite_moyenne": "Volatilité moyenne", "annee": "Année", "trimestre": "Trimestre",
    "nb_societes": "Sociétés", "chiffre_affaires_usd": "Chiffre d'affaires", "resultat_net_usd": "Résultat net",
    "marge_nette": "Marge nette", "croissance_ca_annuelle_moyenne": "Croissance annuelle du CA",
}


def _table(df: pd.DataFrame, formats: dict) -> str:
    entetes = "".join(f"<th>{html.escape(LIBELLES.get(c, c))}</th>" for c in formats)
    lignes = []
    for _, r in df.iterrows():
        cellules = "".join(
            f"<td>{f(r[c]) if f else html.escape(str(r[c]))}</td>" for c, f in formats.items()
        )
        lignes.append(f"<tr>{cellules}</tr>")
    return f"<table><thead><tr>{entetes}</tr></thead><tbody>{''.join(lignes)}</tbody></table>"


def lire_vues(engine: Engine) -> dict[str, pd.DataFrame]:
    with engine.connect() as cnx:
        return {
            "derniers": pd.read_sql(text("SELECT * FROM v_derniers_cours ORDER BY secteur, ticker"), cnx),
            "performance": pd.read_sql(text("SELECT * FROM v_performance_societes ORDER BY performance DESC"), cnx),
            "secteurs": pd.read_sql(text(
                "SELECT * FROM v_kpi_secteurs WHERE annee * 4 + trimestre = "
                "(SELECT MAX(annee * 4 + trimestre) FROM fait_finances) ORDER BY chiffre_affaires_usd DESC"
            ), cnx),
        }


def construire_html(vues: dict[str, pd.DataFrame], jour: date) -> str:
    d, p, s = vues["derniers"], vues["performance"], vues["secteurs"]
    trimestre = f"T{int(s['trimestre'].iloc[0])} {int(s['annee'].iloc[0])}" if not s.empty else "-"
    haussiers = int((d["tendance"] == "haussier").sum()) if not d.empty else 0
    sections = [
        f"<h1>Rapport actionnable</h1><p class='sous-titre'>Généré le {jour.isoformat()} - "
        f"{len(d)} sociétés suivies, {haussiers} en tendance haussière (moyenne courte au-dessus de la longue)</p>",
        "<h2>Situation au dernier cours</h2>",
        _table(d, {
            "ticker": None, "nom": None, "secteur": None, "date": None,
            "cloture_ajustee": _nombre, "rendement": _pct, "volatilite": _pct_neutre,
            "rsi": lambda v: _nombre(v, 1), "tendance": None, "zone_rsi": None,
        }),
        "<h2>Performance sur la période</h2>",
        _table(p, {
            "ticker": None, "nom": None, "secteur": None, "premiere_date": None, "derniere_date": None,
            "performance": _pct, "ecart_plus_haut": _pct, "volatilite_moyenne": _pct_neutre,
        }),
        f"<h2>KPI par secteur - {trimestre}</h2>",
        _table(s, {
            "secteur": None, "annee": None, "trimestre": None, "nb_societes": None,
            "chiffre_affaires_usd": lambda v: _nombre(v, 0), "resultat_net_usd": lambda v: _nombre(v, 0),
            "marge_nette": _pct, "croissance_ca_annuelle_moyenne": _pct,
        }),
        "<p class='sous-titre'>Montants en millions de dollars. Volatilité annualisée.</p>",
    ]
    return (f"<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'><title>Rapport actionnable "
            f"{jour.isoformat()}</title><style>{_STYLE}</style></head><body>{''.join(sections)}</body></html>")


def generer_rapport(engine: Engine, dossier: Path, jour: date | None = None) -> Path:
    """Écrit rapport_AAAA-MM-JJ.html (et dernier.html) dans le dossier des rapports."""
    jour = jour or date.today()
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    contenu = construire_html(lire_vues(engine), jour)
    chemin = dossier / f"rapport_{jour.isoformat()}.html"
    chemin.write_text(contenu, encoding="utf-8")
    (dossier / "dernier.html").write_text(contenu, encoding="utf-8")
    return chemin

from datetime import date

import pandas as pd
import pytest

from actionnable import extract
from actionnable.extract import (
    COLONNES_COURS, ExtractionError, extraire_cours_fichiers, extraire_cours_yahoo,
    extraire_finances_excel, extraire_referentiel,
)


def _faux_yahoo(ticker, debut, fin):
    """Imite yf.Ticker(t).history(auto_adjust=False) : index Date avec fuseau horaire."""
    if ticker == "KO":
        raise ConnectionError("réseau indisponible")
    if ticker == "VIDE":
        return pd.DataFrame()
    index = pd.DatetimeIndex(["2026-12-01", "2026-12-02"], name="Date").tz_localize("America/New_York")
    return pd.DataFrame({
        "Open": [1.0, 2.0], "High": [1.5, 2.5], "Low": [0.5, 1.5], "Close": [1.2, 2.2],
        "Adj Close": [1.1, 2.1], "Volume": [100, 200], "Dividends": [0, 0], "Stock Splits": [0, 0],
    }, index=index)


def test_yahoo_normalise_et_ignore_les_echecs():
    df = extraire_cours_yahoo(["AAPL", "KO", "VIDE"], date(2026, 12, 1), date(2026, 12, 3), historique=_faux_yahoo)
    assert list(df.columns) == COLONNES_COURS
    assert set(df["ticker"]) == {"AAPL"}
    assert df["date"].tolist() == [date(2026, 12, 1), date(2026, 12, 2)]
    assert df["cloture_ajustee"].tolist() == [1.1, 2.1]


def test_yahoo_tout_en_echec():
    with pytest.raises(ExtractionError, match="aucun cours"):
        extraire_cours_yahoo(["KO"], date(2026, 1, 1), date(2026, 2, 1), historique=_faux_yahoo)


def test_cours_fichiers_filtre_la_periode(donnees_demo):
    df = extraire_cours_fichiers(donnees_demo["cours"], ["AAPL", "INCONNU"], date(2026, 11, 1), date(2026, 11, 30))
    assert set(df["ticker"]) == {"AAPL"}
    assert df["date"].min() >= date(2026, 11, 1) and df["date"].max() <= date(2026, 11, 30)
    assert len(df) == 21  # jours ouvrés de novembre 2026


def test_cours_fichiers_dossier_vide(tmp_path):
    with pytest.raises(ExtractionError):
        extraire_cours_fichiers(tmp_path, ["AAPL"], date(2026, 1, 1), date(2026, 2, 1))


def test_excel_normalise_tickers_et_montants(donnees_demo):
    resultats, taux = extraire_finances_excel(donnees_demo["excel"])
    assert (resultats["ticker"] == resultats["ticker"].str.upper()).all()
    assert resultats["chiffre_affaires"].map(type).eq(float).all()
    assert resultats["trimestre"].between(1, 4).all()
    assert resultats["resultat_net"].isna().sum() == 1
    assert set(taux["devise"]) == {"USD", "EUR", "CHF", "JPY", "ZAR"}


@pytest.mark.parametrize("brut,attendu", [
    ("1 234,5", 1234.5), ("12 345,0", 12345.0), (42, 42.0), (None, None), ("", None), ("abc", None),
])
def test_montant(brut, attendu):
    assert extract._montant(brut) == attendu


def test_excel_absent(tmp_path):
    with pytest.raises(ExtractionError, match="introuvable"):
        extraire_finances_excel(tmp_path / "absent.xlsx")


def test_referentiel(donnees_demo):
    df = extraire_referentiel(donnees_demo["url"])
    assert len(df) == 12
    assert {"secteur", "region", "devise"} <= set(df.columns)


def test_referentiel_inaccessible(tmp_path):
    with pytest.raises(ExtractionError):
        extraire_referentiel(f"sqlite:///{tmp_path / 'vide.db'}")

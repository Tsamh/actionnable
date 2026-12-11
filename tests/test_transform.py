import math
from datetime import date, timedelta

import pandas as pd
import pytest

from actionnable.config import Indicateurs
from actionnable.transform import (
    SCHEMA_COURS, SCHEMA_REFERENTIEL, SCHEMA_RESULTATS, SCHEMA_TAUX,
    calculer_indicateurs, transformer_cours, transformer_finances, vers_spark,
)

IND = Indicateurs(moyennes_mobiles=[3], fenetre_volatilite=3, fenetre_rsi=3, jours_bourse_par_an=252)

REF = pd.DataFrame([
    {"ticker": "AAA", "nom": "Alpha", "secteur": "Tech", "region": "Europe", "pays": "France", "devise": "EUR"},
    {"ticker": "BBB", "nom": "Beta", "secteur": "Energie", "region": "Afrique", "pays": "Sénégal", "devise": "USD"},
])


def _cours(ticker, prix, debut=date(2026, 11, 2)):
    return pd.DataFrame([{
        "date": debut + timedelta(days=i), "ticker": ticker, "ouverture": p, "haut": p, "bas": p,
        "cloture": p, "cloture_ajustee": p, "volume": 1000,
    } for i, p in enumerate(prix)])


def _par_date(df):
    return {r["date"]: r for r in df.orderBy("date").collect()}


def test_vers_spark_nan_devient_null(spark):
    pdf = pd.DataFrame([{"devise": "EUR", "taux_usd": float("nan")}, {"devise": "USD", "taux_usd": 1}])
    lignes = vers_spark(spark, pdf, SCHEMA_TAUX).orderBy("devise").collect()
    assert lignes[0]["taux_usd"] is None and lignes[1]["taux_usd"] == 1.0


def test_vers_spark_colonne_absente(spark):
    with pytest.raises(ValueError, match="absentes"):
        vers_spark(spark, pd.DataFrame({"devise": ["EUR"]}), SCHEMA_TAUX)


def test_rendement_et_moyenne_mobile(spark):
    df = calculer_indicateurs(vers_spark(spark, _cours("AAA", [10, 11, 12, 9]), SCHEMA_COURS), IND)
    lignes = df.orderBy("date").collect()
    assert lignes[0]["rendement"] is None
    assert lignes[1]["rendement"] == pytest.approx(0.1)
    assert lignes[0]["mm_3"] is None and lignes[1]["mm_3"] is None
    assert lignes[2]["mm_3"] == pytest.approx(11.0)
    assert lignes[3]["mm_3"] == pytest.approx((11 + 12 + 9) / 3)


def test_volatilite_annualisee(spark):
    prix = [100, 101, 99, 102, 100]
    df = calculer_indicateurs(vers_spark(spark, _cours("AAA", prix), SCHEMA_COURS), IND)
    lignes = df.orderBy("date").collect()
    rend = pd.Series(prix).pct_change()
    attendu = rend.iloc[2:5].std() * math.sqrt(252)  # écart type échantillon des 3 derniers rendements
    assert lignes[2]["volatilite"] is None  # seulement 2 rendements disponibles
    assert lignes[4]["volatilite"] == pytest.approx(attendu)


def test_rsi(spark):
    # variations : +2, -1, +1 -> moyenne hausses 1, moyenne baisses 1/3 -> RS 3 -> RSI 75
    df = calculer_indicateurs(vers_spark(spark, _cours("AAA", [10, 12, 11, 12]), SCHEMA_COURS), IND)
    lignes = df.orderBy("date").collect()
    assert lignes[2]["rsi"] is None
    assert lignes[3]["rsi"] == pytest.approx(75.0)


def test_rsi_bornes(spark):
    hausse = calculer_indicateurs(vers_spark(spark, _cours("AAA", [1, 2, 3, 4]), SCHEMA_COURS), IND)
    plat = calculer_indicateurs(vers_spark(spark, _cours("BBB", [5, 5, 5, 5]), SCHEMA_COURS), IND)
    assert hausse.orderBy("date").collect()[-1]["rsi"] == 100.0
    assert plat.orderBy("date").collect()[-1]["rsi"] == 50.0


def test_nettoyage_doublons_et_prix_invalides(spark):
    pdf = pd.concat([_cours("AAA", [10, 11, 0]), _cours("AAA", [10])], ignore_index=True)
    df = calculer_indicateurs(vers_spark(spark, pdf, SCHEMA_COURS), IND)
    assert df.count() == 2  # doublon du 2 novembre retiré, clôture à 0 écartée


def test_fenetres_par_ticker(spark):
    pdf = pd.concat([_cours("AAA", [10, 20]), _cours("BBB", [1, 2])], ignore_index=True)
    df = calculer_indicateurs(vers_spark(spark, pdf, SCHEMA_COURS), IND)
    premiers = {r["ticker"]: r["rendement"] for r in df.filter("date = '2026-11-02'").collect()}
    assert premiers == {"AAA": None, "BBB": None}


def test_transformer_cours_enrichit_et_ecarte_inconnus(spark):
    pdf = pd.concat([_cours("AAA", [10, 11]), _cours("ZZZ", [1, 2])], ignore_index=True)
    df = transformer_cours(vers_spark(spark, pdf, SCHEMA_COURS), vers_spark(spark, REF, SCHEMA_REFERENTIEL), IND)
    lignes = df.collect()
    assert {r["ticker"] for r in lignes} == {"AAA"}
    assert lignes[0]["secteur"] == "Tech" and lignes[0]["region"] == "Europe"


def _resultats(lignes):
    return pd.DataFrame(lignes, columns=["ticker", "annee", "trimestre", "chiffre_affaires", "resultat_net", "devise"])


def test_finances_conversion_marge_croissance(spark):
    res = _resultats([
        ("AAA", 2025, 3, 100.0, 10.0, "EUR"),
        ("AAA", 2025, 4, 110.0, 11.0, "EUR"),
        ("AAA", 2026, 1, 121.0, None, "EUR"),
        ("AAA", 2026, 2, 133.1, 13.0, "EUR"),
        ("AAA", 2026, 3, 120.0, 12.0, "EUR"),
        ("AAA", 2026, 3, 120.0, 12.0, "EUR"),  # doublon
    ])
    taux = pd.DataFrame([{"devise": "EUR", "taux_usd": 1.1}])
    df = transformer_finances(
        vers_spark(spark, res, SCHEMA_RESULTATS), vers_spark(spark, taux, SCHEMA_TAUX),
        vers_spark(spark, REF, SCHEMA_REFERENTIEL),
    )
    lignes = {(r["annee"], r["trimestre"]): r for r in df.collect()}
    assert len(lignes) == 5 and df.count() == 5
    t1 = lignes[(2025, 3)]
    assert t1["chiffre_affaires_usd"] == pytest.approx(110.0)
    assert t1["marge_nette"] == pytest.approx(0.1)
    assert t1["croissance_ca_trim"] is None
    assert lignes[(2025, 4)]["croissance_ca_trim"] == pytest.approx(0.1)  # passage d'année
    assert lignes[(2026, 1)]["marge_nette"] is None
    assert lignes[(2026, 3)]["croissance_ca_annuelle"] == pytest.approx(0.2)
    assert lignes[(2026, 2)]["croissance_ca_annuelle"] is None
    assert t1["secteur"] == "Tech"


def test_finances_trou_et_devise_inconnue(spark):
    res = _resultats([
        ("BBB", 2026, 1, 100.0, 5.0, "USD"),
        ("BBB", 2026, 3, 150.0, 5.0, "USD"),  # T2 manquant : pas de croissance trimestrielle calculée
        ("AAA", 2026, 1, 100.0, 5.0, "XOF"),  # aucun taux de change
    ])
    taux = pd.DataFrame([{"devise": "USD", "taux_usd": 1.0}])
    df = transformer_finances(
        vers_spark(spark, res, SCHEMA_RESULTATS), vers_spark(spark, taux, SCHEMA_TAUX),
        vers_spark(spark, REF, SCHEMA_REFERENTIEL),
    )
    lignes = df.collect()
    assert {r["ticker"] for r in lignes} == {"BBB"}
    assert all(r["croissance_ca_trim"] is None for r in lignes)

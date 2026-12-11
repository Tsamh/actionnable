from datetime import date, timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from actionnable import load
from actionnable.rapport import construire_html, generer_rapport, lire_vues

SOCIETES = pd.DataFrame([
    {"ticker": "AAA", "nom": "Alpha", "secteur": "Tech", "region": "Europe", "pays": "France", "devise": "EUR"},
    {"ticker": "BBB", "nom": "Beta", "secteur": "Energie", "region": "Afrique", "pays": "Sénégal", "devise": "USD"},
])


def _cours(ticker, prix, debut=date(2026, 11, 2), mm=None):
    lignes = []
    for i, p in enumerate(prix):
        lignes.append({
            "ticker": ticker, "date": debut + timedelta(days=i), "ouverture": p, "haut": p, "bas": p,
            "cloture": p, "cloture_ajustee": p, "volume": 10, "rendement": None if i == 0 else 0.01,
            "mm_courte": mm[0] if mm else None, "mm_longue": mm[1] if mm else None,
            "volatilite": 0.2, "rsi": 80.0 if ticker == "AAA" else 25.0,
        })
    return pd.DataFrame(lignes)


def _finances(ticker, annee, trim, ca, rn):
    return {
        "ticker": ticker, "annee": annee, "trimestre": trim, "devise": "USD", "chiffre_affaires": ca,
        "resultat_net": rn, "taux_usd": 1.0, "chiffre_affaires_usd": ca, "resultat_net_usd": rn,
        "marge_nette": rn / ca, "croissance_ca_trim": None, "croissance_ca_annuelle": 0.1,
    }


@pytest.fixture
def engine(tmp_path):
    e = load.moteur(f"sqlite:///{tmp_path / 'entrepot.db'}")
    load.initialiser(e)
    yield e
    e.dispose()


def _compte(engine, table):
    with engine.connect() as cnx:
        return cnx.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()


def test_initialiser_cree_tables_et_vues(engine):
    assert {"dim_societe", "fait_cours", "fait_finances", "journal_runs"} <= load.tables_presentes(engine)
    load.initialiser(engine)  # relançable
    with engine.connect() as cnx:
        for vue in load.VUES:
            cnx.execute(text(f"SELECT * FROM {vue}")).fetchall()


def test_chargement_idempotent(engine):
    cours = pd.concat([_cours("AAA", [10, 11, 12]), _cours("BBB", [5, 6])], ignore_index=True)
    fin = pd.DataFrame([_finances("AAA", 2026, 3, 100.0, 10.0), _finances("BBB", 2026, 3, 50.0, 2.0)])
    load.charger(engine, SOCIETES, cours, fin)
    load.charger(engine, SOCIETES, cours, fin)
    assert _compte(engine, "fait_cours") == 5
    assert _compte(engine, "fait_finances") == 2
    assert _compte(engine, "dim_societe") == 2


def test_chargement_incremental_garde_l_historique(engine):
    load.charger(engine, SOCIETES, _cours("AAA", [10, 11, 12]), pd.DataFrame())
    # Nouveau lot sur les deux derniers jours seulement : le premier jour reste en base
    load.charger(engine, SOCIETES, _cours("AAA", [21, 22], debut=date(2026, 11, 3)), pd.DataFrame())
    with engine.connect() as cnx:
        prix = [r[0] for r in cnx.execute(text("SELECT cloture_ajustee FROM fait_cours ORDER BY date"))]
    assert prix == [10, 21, 22]


def test_societe_disparue_retiree(engine):
    load.charger(engine, SOCIETES, pd.concat([_cours("AAA", [1]), _cours("BBB", [2])]), pd.DataFrame())
    load.charger(engine, SOCIETES.iloc[:1], _cours("AAA", [1]), pd.DataFrame())
    assert _compte(engine, "fait_cours") == 1


def test_chargement_annule_en_cas_d_erreur(engine):
    load.charger(engine, SOCIETES, _cours("AAA", [10]), pd.DataFrame())
    mauvais = _cours("AAA", [10, 11])
    mauvais.loc[1, "cloture_ajustee"] = None  # NOT NULL : la transaction doit être annulée
    with pytest.raises(Exception):
        load.charger(engine, SOCIETES, mauvais, pd.DataFrame())
    assert _compte(engine, "fait_cours") == 1


def test_preparer_cours():
    df = pd.DataFrame({"mm_20": [1.0], "mm_50": [2.0]})
    out = load.preparer_cours(df, [50, 20])
    assert out["mm_courte"].tolist() == [1.0] and out["mm_longue"].tolist() == [2.0]
    seule = load.preparer_cours(pd.DataFrame({"mm_20": [1.0]}), [20])
    assert seule["mm_longue"].isna().all()


def test_journal_runs(engine):
    run = load.ouvrir_run(engine)
    load.fermer_run(engine, run, "echec", message="boom")
    with engine.connect() as cnx:
        statut, message, fin = cnx.execute(text("SELECT statut, message, fin FROM journal_runs")).one()
    assert (statut, message) == ("echec", "boom") and fin is not None


def test_vues_et_rapport(engine, tmp_path):
    cours = pd.concat([
        _cours("AAA", [10, 12, 15], mm=(14, 12)),
        _cours("BBB", [10, 9, 8], mm=(8, 9)),
    ], ignore_index=True)
    fin = pd.DataFrame([
        _finances("AAA", 2026, 2, 90.0, 9.0), _finances("AAA", 2026, 3, 100.0, 10.0),
        _finances("BBB", 2026, 3, 50.0, 2.0),
    ])
    load.charger(engine, SOCIETES, cours, fin)
    vues = lire_vues(engine)
    derniers = vues["derniers"].set_index("ticker")
    assert derniers.loc["AAA", "tendance"] == "haussier" and derniers.loc["AAA", "zone_rsi"] == "suracheté"
    assert derniers.loc["BBB", "tendance"] == "baissier" and derniers.loc["BBB", "zone_rsi"] == "survendu"
    perf = vues["performance"].set_index("ticker")
    assert perf.loc["AAA", "performance"] == pytest.approx(0.5)
    assert perf.loc["BBB", "performance"] == pytest.approx(-0.2)
    assert perf.loc["BBB", "ecart_plus_haut"] == pytest.approx(-0.2)
    secteurs = vues["secteurs"]
    assert set(secteurs["trimestre"]) == {3} and len(secteurs) == 2

    chemin = generer_rapport(engine, tmp_path / "rapports", jour=date(2026, 12, 11))
    contenu = chemin.read_text(encoding="utf-8")
    assert chemin.name == "rapport_2026-12-11.html"
    assert (tmp_path / "rapports" / "dernier.html").exists()
    assert "Alpha" in contenu and "T3 2026" in contenu and "+50.0 %" in contenu


def test_rapport_entrepot_vide(engine):
    contenu = construire_html(lire_vues(engine), date(2026, 12, 11))
    assert "0 sociétés suivies" in contenu

from datetime import date

from sqlalchemy import text

from actionnable import load
from actionnable.config import Config, Indicateurs
from actionnable.pipeline import executer


def test_pipeline_de_bout_en_bout(donnees_demo, spark, tmp_path):
    cfg = Config(
        jours_historique=200, source_cours="fichier", dossier_csv=donnees_demo["cours"],
        excel_interne=donnees_demo["excel"], referentiel_url=donnees_demo["url"],
        entrepot_url=f"sqlite:///{tmp_path / 'entrepot.db'}", dossier_staging=tmp_path / "staging",
        dossier_rapports=tmp_path / "rapports", indicateurs=Indicateurs(),
    )
    stats = executer(cfg, fin=date(2026, 12, 4), spark=spark)
    stats2 = executer(cfg, fin=date(2026, 12, 4), spark=spark)  # idempotent
    assert stats["cours"] == stats2["cours"] > 0
    assert stats["finances"] == 12 * 8  # doublon de l'Excel supprimé
    engine = load.moteur(cfg.entrepot_url)
    with engine.connect() as cnx:
        assert cnx.execute(text("SELECT COUNT(*) FROM fait_cours")).scalar() == stats["cours"]
        statuts = [r[0] for r in cnx.execute(text("SELECT statut FROM journal_runs ORDER BY id"))]
        n_mm = cnx.execute(text("SELECT COUNT(*) FROM fait_cours WHERE mm_longue IS NOT NULL")).scalar()
    engine.dispose()
    assert statuts == ["ok", "ok"]
    assert n_mm > 0
    assert (tmp_path / "rapports" / "dernier.html").exists()
    assert (tmp_path / "staging" / "cours.csv").exists()


def test_pipeline_echec_trace(donnees_demo, spark, tmp_path):
    cfg = Config(
        jours_historique=200, source_cours="fichier", dossier_csv=tmp_path / "absent",
        excel_interne=donnees_demo["excel"], referentiel_url=donnees_demo["url"],
        entrepot_url=f"sqlite:///{tmp_path / 'entrepot.db'}", dossier_staging=tmp_path / "staging",
        dossier_rapports=tmp_path / "rapports", indicateurs=Indicateurs(),
    )
    try:
        executer(cfg, fin=date(2026, 12, 4), spark=spark)
    except Exception:
        pass
    else:
        raise AssertionError("une erreur était attendue")
    engine = load.moteur(cfg.entrepot_url)
    with engine.connect() as cnx:
        statut, message = cnx.execute(text("SELECT statut, message FROM journal_runs")).one()
    engine.dispose()
    assert statut == "echec" and "ExtractionError" in message


def test_repli_sur_csv_si_yahoo_indisponible(donnees_demo, monkeypatch, tmp_path):
    from actionnable import extract
    from actionnable.pipeline import extraire

    def yahoo_en_panne(*args, **kwargs):
        raise extract.ExtractionError("aucun cours récupéré")

    monkeypatch.setattr(extract, "extraire_cours_yahoo", yahoo_en_panne)
    cfg = Config(
        jours_historique=30, source_cours="yahoo", dossier_csv=donnees_demo["cours"],
        excel_interne=donnees_demo["excel"], referentiel_url=donnees_demo["url"],
        entrepot_url="sqlite://", dossier_staging=tmp_path, dossier_rapports=tmp_path, indicateurs=Indicateurs(),
    )
    brut = extraire(cfg, date(2026, 12, 4))
    assert brut["cours"]["ticker"].nunique() == 12

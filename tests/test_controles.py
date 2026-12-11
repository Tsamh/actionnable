from dataclasses import replace
from datetime import date

import pandas as pd
import pytest

from actionnable import load
from actionnable.config import Config, Indicateurs
from actionnable.controles import ControleError, controler_chargement, verifier_sources
from actionnable.pipeline import main


@pytest.fixture
def cfg(donnees_demo, tmp_path):
    return Config(
        jours_historique=200, source_cours="fichier", dossier_csv=donnees_demo["cours"],
        excel_interne=donnees_demo["excel"], referentiel_url=donnees_demo["url"],
        entrepot_url=f"sqlite:///{tmp_path / 'entrepot.db'}", dossier_staging=tmp_path / "staging",
        dossier_rapports=tmp_path / "rapports", indicateurs=Indicateurs(),
    )


def test_sources_ok(cfg):
    verifier_sources(cfg)


def test_sources_excel_absent(cfg, tmp_path):
    with pytest.raises(ControleError, match="Excel"):
        verifier_sources(replace(cfg, excel_interne=tmp_path / "absent.xlsx"))


def test_sources_referentiel_injoignable(cfg, tmp_path):
    with pytest.raises(ControleError, match="injoignable"):
        verifier_sources(replace(cfg, referentiel_url=f"sqlite:///{tmp_path / 'vide.db'}"))


def test_controle_sans_run(cfg):
    load.initialiser(load.moteur(cfg.entrepot_url))
    with pytest.raises(ControleError, match="succès"):
        controler_chargement(cfg)


def test_controle_signale_les_trous(cfg):
    engine = load.moteur(cfg.entrepot_url)
    load.initialiser(engine)
    societes = pd.DataFrame([
        {"ticker": t, "nom": t, "secteur": "s", "region": "r", "pays": "p", "devise": "USD"} for t in ("A", "B")
    ])
    cours = pd.DataFrame([{"ticker": "A", "date": date(2026, 12, 1), "cloture_ajustee": 1.0}])
    for c in load.fait_cours.columns:
        if c.name not in cours:
            cours[c.name] = None
    load.charger(engine, societes, cours, pd.DataFrame())
    load.fermer_run(engine, load.ouvrir_run(engine), "ok")
    bilan = controler_chargement(cfg)
    engine.dispose()
    assert bilan["sans_cours"] == ["B"] and bilan["sans_finances"] == ["A", "B"]
    assert bilan["derniere_date"] == "2026-12-01"


def test_cli_toutes_les_etapes(cfg, tmp_path, monkeypatch, spark):
    config = tmp_path / "config.yaml"
    config.write_text(
        f"periode: {{jours_historique: 200}}\n"
        f"sources:\n  cours: {{type: fichier, dossier_csv: '{cfg.dossier_csv.as_posix()}'}}\n"
        f"  excel_interne: '{cfg.excel_interne.as_posix()}'\n  referentiel_url: '{cfg.referentiel_url}'\n"
        f"entrepot_url: '{cfg.entrepot_url}'\ndossier_staging: '{(tmp_path / 'st').as_posix()}'\n"
        f"dossier_rapports: '{(tmp_path / 'rap').as_posix()}'\n",
        encoding="utf-8",
    )
    main(["--config", str(config), "--fin", "2026-12-04"])
    assert (tmp_path / "rap" / "dernier.html").exists()
    assert controler_chargement(cfg)["societes"] == 12

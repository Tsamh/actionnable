import os
from datetime import date

import pytest

# Spark en local, sans dépendre du nom d'hôte de la machine
os.environ.setdefault("SPARK_LOCAL_IP", "127.0.0.1")
os.environ.setdefault("PYSPARK_PYTHON", os.environ.get("PYSPARK_PYTHON", "python"))


@pytest.fixture(scope="session")
def spark():
    from actionnable.spark import session_spark

    s = session_spark("tests-actionnable")
    yield s
    s.stop()


@pytest.fixture
def donnees_demo(tmp_path):
    """Référentiel SQLite, Excel interne et CSV de cours générés dans un dossier temporaire."""
    from sources.generate import creer_excel_interne, creer_referentiel, generer_cours

    url = f"sqlite:///{tmp_path / 'referentiel.db'}"
    creer_referentiel(url)
    excel = tmp_path / "finances_internes.xlsx"
    creer_excel_interne(excel)
    dossier = tmp_path / "cours"
    generer_cours(dossier, date(2026, 12, 4), nb_jours=200)
    return {"url": url, "excel": excel, "cours": dossier, "dossier": tmp_path}

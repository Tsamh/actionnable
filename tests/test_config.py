import pytest

from actionnable.config import ConfigError, charger_config

BASE = """
periode: {jours_historique: 100}
sources:
  cours: {type: fichier, dossier_csv: data/cours}
  excel_interne: data/x.xlsx
  referentiel_url: ${REF_URL}
entrepot_url: sqlite:///e.db
"""


def test_config_valide_avec_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("REF_URL", "sqlite:///r.db")
    f = tmp_path / "c.yaml"
    f.write_text(BASE, encoding="utf-8")
    cfg = charger_config(f)
    assert cfg.referentiel_url == "sqlite:///r.db"
    assert cfg.source_cours == "fichier"
    assert cfg.indicateurs.moyennes_mobiles == [20, 50]


def test_variable_manquante(tmp_path, monkeypatch):
    monkeypatch.delenv("REF_URL", raising=False)
    f = tmp_path / "c.yaml"
    f.write_text(BASE, encoding="utf-8")
    with pytest.raises(ConfigError, match="REF_URL"):
        charger_config(f)


@pytest.mark.parametrize("remplacement,message", [
    ("jours_historique: 100", "jours_historique: 0"),
    ("type: fichier", "type: bloomberg"),
])
def test_valeurs_invalides(tmp_path, monkeypatch, remplacement, message):
    monkeypatch.setenv("REF_URL", "x")
    f = tmp_path / "c.yaml"
    f.write_text(BASE.replace(remplacement, message), encoding="utf-8")
    with pytest.raises(ConfigError):
        charger_config(f)


def test_yaml_invalide_et_absent(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("a: [b", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML"):
        charger_config(f)
    with pytest.raises(ConfigError, match="introuvable"):
        charger_config(tmp_path / "absent.yaml")

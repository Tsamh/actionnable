"""Le DAG n'est vérifié que si Airflow est installé (c'est le cas dans l'image Docker)."""
import importlib.util
from pathlib import Path

import pytest

DAG_FICHIER = Path(__file__).resolve().parents[1] / "dags" / "actionnable_quotidien.py"


def test_dag_syntaxe_valide():
    compile(DAG_FICHIER.read_text(encoding="utf-8"), str(DAG_FICHIER), "exec")


@pytest.mark.skipif(importlib.util.find_spec("airflow") is None, reason="Airflow non installé")
def test_dag_structure():
    from airflow.models import DagBag

    bag = DagBag(dag_folder=str(DAG_FICHIER.parent), include_examples=False)
    assert not bag.import_errors
    dag = bag.get_dag("actionnable_quotidien")
    assert [t.task_id for t in dag.topological_sort()] == ["verifier_sources", "pipeline_etl", "controle_chargement"]
    assert "--fin" in dag.get_task("pipeline_etl").bash_command

"""DAG Airflow : mise à jour quotidienne de l'entrepôt financier, après la clôture des marchés.

verifier_sources -> pipeline_etl -> controle_chargement
Chaque tâche appelle le même point d'entrée que la ligne de commande (python -m actionnable.pipeline).
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator

DOSSIER = os.environ.get("ACTIONNABLE_HOME", "/opt/actionnable")
PYTHON = os.environ.get("ACTIONNABLE_PYTHON", "python")  # environnement virtuel du pipeline dans l'image
COMMANDE = f"cd {DOSSIER} && {PYTHON} -m actionnable.pipeline --config config/config.yaml"

with DAG(
    dag_id="actionnable_quotidien",
    description="Cours Yahoo Finance + résultats internes -> Spark -> PostgreSQL -> rapport",
    schedule="30 22 * * 1-5",  # du lundi au vendredi, après la clôture de Wall Street (UTC)
    start_date=datetime(2026, 12, 1),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=10)},
    tags=["finance", "etl", "spark"],
) as dag:
    verifier = BashOperator(task_id="verifier_sources", bash_command=f"{COMMANDE} --etape verifier")
    pipeline = BashOperator(
        task_id="pipeline_etl",
        bash_command=f"{COMMANDE} --etape executer --fin {{{{ data_interval_end | ds }}}}",
        execution_timeout=timedelta(hours=1),
    )
    controle = BashOperator(task_id="controle_chargement", bash_command=f"{COMMANDE} --etape controler", retries=0)

    verifier >> pipeline >> controle

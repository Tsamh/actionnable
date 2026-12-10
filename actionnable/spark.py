"""Création d'une session Spark locale configurée pour le pipeline."""
from __future__ import annotations

import os
import sys

from pyspark.sql import SparkSession


def session_spark(nom: str = "actionnable") -> SparkSession:
    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    maitre = os.environ.get("SPARK_MASTER", "local[*]")
    session = (
        SparkSession.builder.appName(nom)
        .master(maitre)
        .config("spark.ui.enabled", "false")
        .config("spark.driver.host", os.environ.get("SPARK_DRIVER_HOST", "127.0.0.1"))
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", os.environ.get("SPARK_PARTITIONS", "4"))
        .getOrCreate()
    )
    session.sparkContext.setLogLevel("ERROR")
    return session

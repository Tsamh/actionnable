# Image Airflow + Java (requis par PySpark) + code du pipeline.
# Le pipeline tourne dans son propre environnement virtuel : ses dépendances (SQLAlchemy 2, pandas 2,
# PySpark) restent indépendantes de celles d'Airflow.
FROM apache/airflow:2.10.4-python3.11

USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless \
    && apt-get clean && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /opt/actionnable && chown airflow:root /opt/actionnable
ENV JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 \
    ACTIONNABLE_HOME=/opt/actionnable \
    ACTIONNABLE_PYTHON=/opt/actionnable/venv/bin/python

USER airflow
COPY --chown=airflow:root requirements.txt /opt/actionnable/requirements.txt
RUN python -m venv /opt/actionnable/venv \
    && /opt/actionnable/venv/bin/pip install --no-cache-dir -r /opt/actionnable/requirements.txt

COPY --chown=airflow:root actionnable /opt/actionnable/actionnable
COPY --chown=airflow:root sources /opt/actionnable/sources
COPY --chown=airflow:root config /opt/actionnable/config
COPY --chown=airflow:root dags /opt/airflow/dags
WORKDIR /opt/actionnable

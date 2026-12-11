-- Bases annexes créées au premier démarrage du conteneur PostgreSQL :
-- l'entrepôt (base "entrepot") est créé par l'image ; Airflow et Metabase ont leur propre base.
CREATE DATABASE airflow;
CREATE DATABASE metabase;

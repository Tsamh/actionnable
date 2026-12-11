"""Transformations PySpark : indicateurs techniques sur les cours et KPI financiers trimestriels.

Toutes les fonctions prennent et renvoient des DataFrames Spark afin que le même code
tourne en local (local[*]) comme sur un cluster.
"""
from __future__ import annotations

import logging
import math

import pandas as pd
from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql import types as T

from actionnable.config import Indicateurs

log = logging.getLogger(__name__)

SCHEMA_COURS = T.StructType([
    T.StructField("date", T.DateType()),
    T.StructField("ticker", T.StringType()),
    T.StructField("ouverture", T.DoubleType()),
    T.StructField("haut", T.DoubleType()),
    T.StructField("bas", T.DoubleType()),
    T.StructField("cloture", T.DoubleType()),
    T.StructField("cloture_ajustee", T.DoubleType()),
    T.StructField("volume", T.LongType()),
])

SCHEMA_RESULTATS = T.StructType([
    T.StructField("ticker", T.StringType()),
    T.StructField("annee", T.IntegerType()),
    T.StructField("trimestre", T.IntegerType()),
    T.StructField("chiffre_affaires", T.DoubleType()),
    T.StructField("resultat_net", T.DoubleType()),
    T.StructField("devise", T.StringType()),
])

SCHEMA_TAUX = T.StructType([
    T.StructField("devise", T.StringType()),
    T.StructField("taux_usd", T.DoubleType()),
])

SCHEMA_REFERENTIEL = T.StructType([
    T.StructField("ticker", T.StringType()),
    T.StructField("nom", T.StringType()),
    T.StructField("secteur", T.StringType()),
    T.StructField("region", T.StringType()),
    T.StructField("pays", T.StringType()),
    T.StructField("devise", T.StringType()),
])


def vers_spark(spark: SparkSession, pdf: pd.DataFrame, schema: T.StructType) -> DataFrame:
    """Convertit un DataFrame pandas en DataFrame Spark typé (NaN -> null)."""
    colonnes = [c.name for c in schema.fields]
    manquantes = set(colonnes) - set(pdf.columns)
    if manquantes:
        raise ValueError(f"colonnes absentes : {sorted(manquantes)}")
    lignes = []
    for ligne in pdf[colonnes].itertuples(index=False, name=None):
        propre = []
        for valeur, champ in zip(ligne, schema.fields):
            if valeur is None or (isinstance(valeur, float) and math.isnan(valeur)):
                propre.append(None)
            elif isinstance(champ.dataType, T.DoubleType):
                propre.append(float(valeur))
            elif isinstance(champ.dataType, (T.LongType, T.IntegerType)):
                propre.append(int(valeur))
            elif isinstance(champ.dataType, T.DateType) and isinstance(valeur, pd.Timestamp):
                propre.append(valeur.date())
            else:
                propre.append(valeur)
        lignes.append(tuple(propre))
    return spark.createDataFrame(lignes, schema)


def _moyenne_fenetre(col: str, fenetre: Window, n: int) -> F.Column:
    """Moyenne mobile sur n lignes, nulle tant que la fenêtre n'est pas complète."""
    return F.when(F.count(col).over(fenetre) == n, F.avg(col).over(fenetre))


def calculer_indicateurs(cours: DataFrame, ind: Indicateurs) -> DataFrame:
    """Nettoie les cours puis ajoute rendement, moyennes mobiles, volatilité annualisée et RSI.

    - doublons (ticker, date) supprimés, cours nuls ou négatifs écartés ;
    - rendement journalier = taux de variation de la clôture ajustée ;
    - volatilité = écart type des rendements sur la fenêtre, annualisé (racine de jours_bourse_par_an) ;
    - RSI (moyennes simples des hausses et des baisses sur fenetre_rsi séances).
    """
    propres = (
        cours.dropna(subset=["date", "ticker", "cloture_ajustee"])
        .filter(F.col("cloture_ajustee") > 0)
        .dropDuplicates(["ticker", "date"])
    )
    par_ticker = Window.partitionBy("ticker").orderBy("date")
    precedent = F.lag("cloture_ajustee").over(par_ticker)
    df = propres.withColumn("rendement", F.col("cloture_ajustee") / precedent - 1)

    for n in ind.moyennes_mobiles:
        fen = par_ticker.rowsBetween(-(n - 1), 0)
        df = df.withColumn(f"mm_{n}", _moyenne_fenetre("cloture_ajustee", fen, n))

    nv = ind.fenetre_volatilite
    fen_vol = par_ticker.rowsBetween(-(nv - 1), 0)
    df = df.withColumn(
        "volatilite",
        F.when(F.count("rendement").over(fen_vol) == nv,
               F.stddev_samp("rendement").over(fen_vol) * math.sqrt(ind.jours_bourse_par_an)),
    )

    nr = ind.fenetre_rsi
    fen_rsi = par_ticker.rowsBetween(-(nr - 1), 0)
    variation = F.col("cloture_ajustee") - precedent
    df = (
        df.withColumn("_hausse", F.when(variation.isNull(), None).otherwise(F.greatest(variation, F.lit(0.0))))
        .withColumn("_baisse", F.when(variation.isNull(), None).otherwise(F.greatest(-variation, F.lit(0.0))))
        .withColumn("_mh", _moyenne_fenetre("_hausse", fen_rsi, nr))
        .withColumn("_mb", _moyenne_fenetre("_baisse", fen_rsi, nr))
        .withColumn(
            "rsi",
            F.when(F.col("_mh").isNull(), None)
            .when(F.col("_mb") == 0, F.when(F.col("_mh") == 0, F.lit(50.0)).otherwise(F.lit(100.0)))
            .otherwise(100 - 100 / (1 + F.col("_mh") / F.col("_mb"))),
        )
        .drop("_hausse", "_baisse", "_mh", "_mb")
    )
    return df


def enrichir(df: DataFrame, referentiel: DataFrame, colonnes=("nom", "secteur", "region", "pays")) -> DataFrame:
    """Jointure avec le référentiel : les tickers inconnus sont écartés et signalés."""
    ref = referentiel.select("ticker", *colonnes)
    inconnus = [r.ticker for r in df.select("ticker").distinct().join(ref, "ticker", "left_anti").collect()]
    if inconnus:
        log.warning("tickers absents du référentiel, écartés : %s", sorted(inconnus))
    return df.join(F.broadcast(ref), "ticker", "inner")


def transformer_cours(cours: DataFrame, referentiel: DataFrame, ind: Indicateurs) -> DataFrame:
    """Table de faits des cours journaliers, enrichie du secteur et de la région."""
    return enrichir(calculer_indicateurs(cours, ind), referentiel).orderBy("ticker", "date")


def transformer_finances(resultats: DataFrame, taux: DataFrame, referentiel: DataFrame) -> DataFrame:
    """KPI trimestriels en dollars : marge nette, croissance trimestrielle et annuelle du chiffre d'affaires.

    Les doublons (ticker, année, trimestre) sont supprimés ; une devise sans taux de change
    est signalée et la ligne écartée.
    """
    propres = resultats.dropna(subset=["ticker", "annee", "trimestre"]).dropDuplicates(["ticker", "annee", "trimestre"])
    sans_taux = [r.devise for r in propres.select("devise").distinct().join(taux, "devise", "left_anti").collect()]
    if sans_taux:
        log.warning("devises sans taux de change, lignes écartées : %s", sorted(sans_taux))
    df = (
        propres.join(F.broadcast(taux), "devise", "inner")
        .withColumn("chiffre_affaires_usd", F.col("chiffre_affaires") * F.col("taux_usd"))
        .withColumn("resultat_net_usd", F.col("resultat_net") * F.col("taux_usd"))
        .withColumn(
            "marge_nette",
            F.when(F.col("chiffre_affaires") > 0, F.col("resultat_net") / F.col("chiffre_affaires")),
        )
        .withColumn("periode", F.col("annee") * 4 + F.col("trimestre"))
    )
    par_ticker = Window.partitionBy("ticker").orderBy("periode")

    def croissance(decalage: int) -> F.Column:
        prec_periode = F.lag("periode", decalage).over(par_ticker)
        prec_val = F.lag("chiffre_affaires", decalage).over(par_ticker)
        # On ne compare que des trimestres réellement consécutifs (pas de trou dans les données)
        return F.when(
            (prec_periode == F.col("periode") - decalage) & (prec_val > 0),
            F.col("chiffre_affaires") / prec_val - 1,
        )

    df = (
        df.withColumn("croissance_ca_trim", croissance(1))
        .withColumn("croissance_ca_annuelle", croissance(4))
        .drop("periode")
    )
    return enrichir(df, referentiel).orderBy("ticker", "annee", "trimestre")

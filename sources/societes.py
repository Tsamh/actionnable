"""Référentiel des sociétés suivies (utilisé par le générateur de données de démonstration)."""

SOCIETES = [
    # ticker, nom, secteur, région, pays, devise
    ("AAPL", "Apple", "Technologie", "Amérique du Nord", "États-Unis", "USD"),
    ("MSFT", "Microsoft", "Technologie", "Amérique du Nord", "États-Unis", "USD"),
    ("JPM", "JPMorgan Chase", "Finance", "Amérique du Nord", "États-Unis", "USD"),
    ("XOM", "ExxonMobil", "Énergie", "Amérique du Nord", "États-Unis", "USD"),
    ("TTE.PA", "TotalEnergies", "Énergie", "Europe", "France", "EUR"),
    ("MC.PA", "LVMH", "Consommation", "Europe", "France", "EUR"),
    ("BNP.PA", "BNP Paribas", "Finance", "Europe", "France", "EUR"),
    ("SAP.DE", "SAP", "Technologie", "Europe", "Allemagne", "EUR"),
    ("NESN.SW", "Nestlé", "Consommation", "Europe", "Suisse", "CHF"),
    ("7203.T", "Toyota Motor", "Industrie", "Asie", "Japon", "JPY"),
    ("NPN.JO", "Naspers", "Technologie", "Afrique", "Afrique du Sud", "ZAR"),
    ("MTN.JO", "MTN Group", "Télécommunications", "Afrique", "Afrique du Sud", "ZAR"),
]

TICKERS = [s[0] for s in SOCIETES]

# Taux de conversion indicatifs vers le dollar (feuille "taux_change" du fichier Excel interne)
TAUX_USD = {"USD": 1.0, "EUR": 1.08, "CHF": 1.13, "JPY": 0.0066, "ZAR": 0.054}

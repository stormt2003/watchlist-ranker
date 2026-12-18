"""
Watchlist Ranker — Streamlit-app
--------------------------------
Live koersdata via yfinance, MA's (20w/50w/200w/200d) lokaal berekend,
score-ranglijst gesplitst in Aandelen/ETF's (links) en Crypto (rechts),
elk met de bijbehorende Fear & Greed-gauge erboven.

Lokaal draaien:
    pip install -r requirements.txt
    streamlit run app.py
"""

import hashlib
import hmac
import html
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pandas as pd
import requests
import streamlit as st
import yfinance as yf

try:
    from yfinance.exceptions import YFRateLimitError
except ImportError:  # oudere yfinance
    class YFRateLimitError(Exception):
        pass

try:  # om threads aan de Streamlit-sessie te koppelen (voorkomt waarschuwingen)
    from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
except ImportError:  # pragma: no cover
    add_script_run_ctx = get_script_run_ctx = None

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

DEFAULT_TICKERS = [
    # Aandelen & ETF's
    "VWRL.AS", "BESI.AS", "MU", "NFLX", "MSTR", "GOOGL", "NVDA", "VRT",
    # Crypto (Yahoo gebruikt bij naamconflicten een nummer, bv. HYPE32196-USD)
    "BTC-USD", "ETH-USD", "SOL-USD", "ADA-USD", "HYPE32196-USD",
    "NEAR-USD", "AAVE-USD", "INJ-USD", "VIRTUAL-USD", "LIT39125-USD",
]

# Vaste watchlist bij het openen. Tickers die al in je portefeuille staan
# (bv. AMZN, NVDA, BESI) hoeven hier niet: die komen er automatisch bij.
DEFAULT_WATCHLIST = [
    # Gevraagd
    "ASML.AS", "NVDA", "BABA", "META",
    # Rest van de 'Magnificent 7'
    "AAPL", "MSFT", "GOOGL", "TSLA", "AMZN",
    # Uit je portefeuille gehaald, maar nog wel volgen
    "ACHR", "ONDO-USD", "BSX", "PATH", "NBIS", "APP",
    # Grootste bedrijven ter wereld naar beurswaarde (top 20)
    "AVGO", "TSM", "BRK-B", "LLY", "WMT", "JPM", "2222.SR", "V", "ORCL",
    "0700.HK", "XOM", "MA", "JNJ",
    # Uit je TradingView-lijst
    "ASM.AS", "HIMS", "LMND", "CRM", "AMD", "NOW", "PLTR", "LTC-USD",
    # AI, chips & datacenters
    "000660.KS", "005930.KS", "8035.T", "6857.T", "AMAT", "LRCX", "ANET", "SU.PA", "MOD",
    # Kernenergie & stroom voor AI
    "CEG", "VST", "GEV", "CCJ", "ENR.DE", "RR.L", "OKLO", "SMR",
    # Quantum, ruimtevaart, drones & robotica
    "IONQ", "RGTI", "QBTS", "RKLB", "ASTS", "RHM.DE", "AVAV", "SYM", "ISRG", "JOBY",
    # Uit 'My Top 11 Investing Opportunities for 2027'
    "ARM", "CRWD",
]

# Aantal stukken per aandeel/ETF in je portefeuille (uit DEGIRO). In de app kun je ze
# aanpassen onder 'Aantallen aanpassen'; daar staat ook de regel om hier te plakken.
DEFAULT_AANTALLEN = {
    "VWRL.AS": 55, "BESI.AS": 2, "MU": 1, "NFLX": 6, "MSTR": 17, "GOOGL": 1, "NVDA": 30, "VRT": 1,
}


# Sector- en thema-ETF's: altijd bovenaan de stijgers & dalers in de watchlist
# (aandelen). Amerikaanse fondsen: ideaal om te volgen, voor NL-beleggers vaak
# niet te koop (daar bestaan Europese varianten van).
SECTOR_ETFS = [
    # (ticker, naam, uitleg)
    ("SPY", "S&P 500", "De 500 grootste Amerikaanse bedrijven. Dé graadmeter voor de Amerikaanse beurs; vergelijk de sectoren hiermee."),
    ("QQQ", "Nasdaq 100", "De 100 grootste niet-financiële bedrijven op de Nasdaq, vooral tech. Laat zien hoe het met de groeiaandelen gaat."),
    ("XLK", "Technologie", "Software, hardware en chips, zoals Apple, Microsoft en NVIDIA."),
    ("XLC", "Communicatie", "Internet, media en telecom, zoals Meta, Alphabet en Netflix."),
    ("XLY", "Luxe consumptie", "Wat mensen kopen als het goed gaat: Amazon, Tesla, McDonald's, Nike. Stijgt vaak als consumenten vertrouwen hebben."),
    ("XLP", "Basisconsumptie", "Dagelijkse benodigdheden die altijd verkocht worden: Procter & Gamble, Coca-Cola, Costco. Defensief: doet het relatief goed als de markt bang is."),
    ("XLE", "Energie", "Olie- en gasbedrijven, zoals ExxonMobil en Chevron. Beweegt sterk mee met de olieprijs."),
    ("XLF", "Financials", "Banken, verzekeraars en betaalbedrijven, zoals Berkshire Hathaway, JPMorgan en Visa."),
    ("XLV", "Gezondheidszorg", "Farmacie, biotech, medische apparatuur en zorgverzekeraars, zoals Eli Lilly en Johnson & Johnson."),
    ("XLI", "Industrie", "Luchtvaart, defensie, machines en transport, zoals GE Aerospace, Caterpillar en Uber."),
    ("XLB", "Grondstoffen", "Chemie, metalen, mijnbouw en verpakkingen, zoals Linde."),
    ("XLU", "Nutsbedrijven", "Stroom-, gas- en waterbedrijven. Normaal defensief, maar door de stroomhonger van AI-datacenters ook een AI-speler."),
    ("XLRE", "Vastgoed", "Vastgoedfondsen: kantoren, winkels, woningen, maar ook datacenters en zendmasten. Gevoelig voor de rente."),
    ("SMH", "Halfgeleiders", "De grootste chipbedrijven ter wereld, zoals NVIDIA, TSMC, Broadcom en ASML. Dé AI-chip-graadmeter."),
    ("URA", "Uranium & kernenergie", "Uraniummijnen en kernenergiebedrijven, zoals Cameco. Profiteert van de vraag naar kernstroom voor AI."),
    ("QTUM", "Quantum & AI", "Bedrijven in quantumcomputing en machine learning; breed gespreid, ook over grote techbedrijven."),
    ("UFO", "Ruimtevaart", "Satellieten, raketten en ruimtevaartdiensten, zoals Rocket Lab en AST SpaceMobile."),
    ("BOTZ", "Robotica & AI", "Robot- en automatiseringsbedrijven, zoals NVIDIA, ABB en Intuitive Surgical."),
    ("ITA", "Defensie & luchtvaart", "Amerikaanse defensie- en luchtvaartbedrijven, zoals GE Aerospace, RTX en Boeing."),
]
SECTOR_TICKERS = [t for t, _, _ in SECTOR_ETFS]
ETF_UITLEG = {t: u for t, _, u in SECTOR_ETFS}

DEFAULT_WEIGHTS = {"20w": 1.0, "50w": 1.5, "200w": 2.0, "200d": 1.5}

# Leesbare namen. Tickers die hier niet staan krijgen automatisch de naam
# van Yahoo Finance; zet een ticker hier om die naam te overschrijven.
NAMES = {
    "VWRL.AS": "Vanguard FTSE All-World",
    "AMZN": "Amazon",
    "ACHR": "Archer Aviation",
    "BESI.AS": "BE Semiconductor (Besi)",
    "BSX": "Boston Scientific",
    "MU": "Micron Technology",
    "NFLX": "Netflix",
    "MSTR": "Strategy (MicroStrategy)",
    "TSLA": "Tesla",
    "PATH": "UiPath",
    "NBIS": "Nebius Group",
    "BTC-USD": "Bitcoin",
    "ETH-USD": "Ethereum",
    "SOL-USD": "Solana",
    "ADA-USD": "Cardano",
    "HYPE32196-USD": "Hyperliquid",
    "NEAR-USD": "NEAR Protocol",
    "AAVE-USD": "Aave",
    "ONDO-USD": "Ondo",
    "INJ-USD": "Injective",
    "VIRTUAL-USD": "Virtuals Protocol",
    "LIT39125-USD": "Lighter",
    # Watchlist
    "ASML.AS": "ASML",
    "NVDA": "NVIDIA",
    "BABA": "Alibaba",
    "META": "Meta Platforms",
    "AAPL": "Apple",
    "MSFT": "Microsoft",
    "GOOGL": "Alphabet (Google)",
    "AVGO": "Broadcom",
    "TSM": "TSMC",
    "BRK-B": "Berkshire Hathaway",
    "LLY": "Eli Lilly",
    "WMT": "Walmart",
    "JPM": "JPMorgan Chase",
    "2222.SR": "Saudi Aramco",
    "V": "Visa",
    "ORCL": "Oracle",
    "0700.HK": "Tencent",
    "XOM": "ExxonMobil",
    "MA": "Mastercard",
    "JNJ": "Johnson & Johnson",
    "ASM.AS": "ASM International",
    "HIMS": "Hims & Hers Health",
    "LMND": "Lemonade",
    "CRM": "Salesforce",
    "AMD": "AMD",
    "NOW": "ServiceNow",
    "PLTR": "Palantir",
    "APP": "AppLovin",
    "ARM": "Arm Holdings",
    "CRWD": "CrowdStrike",
    "LTC-USD": "Litecoin",
    "000660.KS": "SK Hynix",
    "005930.KS": "Samsung Electronics",
    "8035.T": "Tokyo Electron",
    "6857.T": "Advantest",
    "AMAT": "Applied Materials",
    "LRCX": "Lam Research",
    "ANET": "Arista Networks",
    "VRT": "Vertiv",
    "SU.PA": "Schneider Electric",
    "MOD": "Modine",
    "CEG": "Constellation Energy",
    "VST": "Vistra",
    "GEV": "GE Vernova",
    "CCJ": "Cameco",
    "ENR.DE": "Siemens Energy",
    "RR.L": "Rolls-Royce",
    "OKLO": "Oklo",
    "SMR": "NuScale Power",
    "IONQ": "IonQ",
    "RGTI": "Rigetti Computing",
    "QBTS": "D-Wave Quantum",
    "RKLB": "Rocket Lab",
    "ASTS": "AST SpaceMobile",
    "RHM.DE": "Rheinmetall",
    "AVAV": "AeroVironment",
    "SYM": "Symbotic",
    "ISRG": "Intuitive Surgical",
    "JOBY": "Joby Aviation",
}

NAMES.update({t: naam for t, naam, _ in SECTOR_ETFS})

CRYPTO_SUFFIXES = ("-USD", "-EUR", "-USDT")

# Voor- en nabeurs: alleen VS-beurzen hebben die op Yahoo.
# Handelstijden in Eastern Time, als minuten na middernacht.
US_TZ = "America/New_York"
US_PRE_START = 4 * 60          # 04:00 voorbeurs begint
US_OPEN = 9 * 60 + 30          # 09:30 reguliere handel
US_CLOSE = 16 * 60             # 16:00 nabeurs begint
US_POST_END = 20 * 60          # 20:00 nabeurs eindigt
EXT_MAX_AGE = pd.Timedelta(minutes=60)  # oudere voor-/nabeurskoers = niet meer actief

FX_TICKER = "EURUSD=X"  # euro/dollar-wisselkoers (dollars per euro) voor het omrekenen


# ---------------------------------------------------------------------------
# MARKTTHERMOMETER: waardering op basis van de afstand tot de 200-weeks MA
# ---------------------------------------------------------------------------
# Per zone: (tot en met dit % boven de 200w-MA, naam). Alles boven de laatste
# grens valt in de laatste zone. "min"/"max" = bereik van de meter.
# Pas de grenzen hier aan als de markt verandert (bv. minder BTC-uitschieters).
THERMO_MA_WEKEN = 200
THERMO = {
    "aandelen": dict(
        ticker="VWRL.AS", min=-10, max=50,
        valuta={"EUR": "VWRL.AS"},  # koers en MA tonen in deze valuta('s), via deze ticker
        zones=[
            (0, "Spotgoedkoop"),     # op of onder de 200w-MA
            (10, "Zeer goedkoop"),
            (20, "Goedkoop"),
            (30, "Redelijk"),
            (40, "Duur"),
            (50, "Zeer duur"),       # en alles daarboven
        ],
    ),
    "crypto": dict(
        ticker="BTC-USD", min=-50, max=200,
        valuta={"EUR": "BTC-EUR", "USD": "BTC-USD"},
        zones=[
            (0, "Zeer goedkoop"),    # op of onder de 200w-MA
            (50, "Goedkoop"),
            (100, "Redelijk"),
            (150, "Duur"),
            (200, "Zeer duur"),      # en alles daarboven
        ],
    ),
}
ZONE_KLEUREN = {
    "Spotgoedkoop": "#1b7a43",
    "Zeer goedkoop": "#2e9e58",
    "Goedkoop": "#9acd5c",
    "Redelijk": "#e9c440",
    "Duur": "#ee8a35",
    "Zeer duur": "#d64545",
}
# Donkerdere tint voor de zonenaam onder het getal (geel/lichtgroen is slecht leesbaar)
ZONE_TEKSTKLEUREN = {"Goedkoop": "#5f9a2c", "Redelijk": "#b08a0c"}
# Afbreken van lange namen in de meter
ZONE_AFBREKEN = {"Spotgoedkoop": "Spot- goedkoop"}

st.set_page_config(page_title="Watchlist Ranker", page_icon="📉", layout="wide")


# ---------------------------------------------------------------------------
# DATA
# ---------------------------------------------------------------------------

# Zet op True zodra Yahoo 'Too Many Requests' teruggeeft; de pagina toont dan
# een duidelijke melding in plaats van stilletjes lege data.
RATE_LIMIT = {"geraakt": False, "tijd": None}


def _markeer_rate_limit():
    RATE_LIMIT["geraakt"] = True
    RATE_LIMIT["tijd"] = pd.Timestamp.now(tz="Europe/Amsterdam")


def _intraday_een(ticker: str) -> pd.Series:
    """5-minuten-closes (2 dagen, incl. voor- en nabeurs VS) voor één ticker."""
    try:
        hist = yf.Ticker(ticker).history(
            period="2d", interval="5m", auto_adjust=True, prepost=True,
        )
    except YFRateLimitError:
        _markeer_rate_limit()
        raise
    s = hist["Close"].dropna() if not hist.empty else pd.Series(dtype=float)
    if not s.empty and s.index.tz is None:
        s.index = s.index.tz_localize("UTC")
    return s


def _download_intraday(tickers: tuple) -> dict:
    """Intraday-data voor een lijst tickers, via de gedeelde pool (vast aantal
    threads). Niet via yf.download: die start intern één thread per ticker en
    is niet veilig om vanuit meerdere sessies tegelijk aan te roepen.
    prepost=True: voor- en nabeurskoersen worden in compute_row weer van de
    reguliere handel gescheiden."""
    if not tickers:
        return {}
    res = parallel(_intraday_een, tickers)
    return {t: (s if s is not None else pd.Series(dtype=float)) for t, s in zip(tickers, res)}


@st.cache_data(ttl=12, max_entries=4, show_spinner=False)
def fetch_intraday_batch(tickers: tuple) -> dict:
    """Intraday-koersen voor alle tickers, 12 sec bewaard (elke ververs-ronde vers)."""
    RATE_LIMIT["geraakt"] = False
    return _download_intraday(tickers)


_SUFFIX_RE = re.compile(
    r"[,\s]+(inc\.?|incorporated|corp\.?|corporation|n\.?v\.?|plc|ltd\.?|limited|"
    r"s\.a\.?|se|ag|co\.?|company|holdings?)$",
    re.IGNORECASE,
)


def clean_name(name: str, crypto: bool) -> str:
    """'Amazon.com, Inc.' -> 'Amazon.com', 'Bitcoin USD' -> 'Bitcoin'."""
    name = " ".join((name or "").split())
    if crypto:
        name = re.sub(r"\s+(USD|EUR|USDT)$", "", name)
    prev = None
    while prev != name:  # meerdere achtervoegsels, bv. 'Holdings, Inc.'
        prev = name
        name = _SUFFIX_RE.sub("", name).strip().rstrip(",&").strip()
    return name


def fetch_meta(ticker: str) -> dict:
    """Metadata met cache; lukt het ophalen niet (bv. rate limit bij Yahoo), dan
    een tijdelijke gok op basis van de tickernaam die NIET 7 dagen bewaard wordt."""
    try:
        return _fetch_meta_cached(ticker)
    except Exception:  # noqa: BLE001
        return _meta_terugval(ticker)


def _meta_terugval(ticker: str) -> dict:
    t = ticker.upper()
    crypto = looks_like_crypto(t)
    return {
        "naam": NAMES.get(t) or ticker, "crypto": crypto, "soort": None,
        "valuta": "EUR" if t.endswith(("-EUR", ".AS", ".PA", ".DE", ".BR")) else "USD",
        "tz": US_TZ if not crypto and "." not in t else None,
    }


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _fetch_meta_cached(ticker: str) -> dict:
    """Soort (crypto of aandeel/ETF), naam, valuta en beurs-tijdzone, 6 uur gecachet.
    De soort komt van Yahoo zelf (quoteType), zodat ook nieuwe tickers goed
    worden ingedeeld; alleen als Yahoo niet antwoordt kijken we naar de tickernaam.
    De naam komt uit Ticker.info (zwaar verzoek), dus alleen voor tickers
    die niet in NAMES staan."""
    t = ticker.upper()
    meta = {"naam": NAMES.get(t), "valuta": None, "tz": None, "soort": None}
    try:
        fi = yf.Ticker(ticker).fast_info
        meta["valuta"] = fi["currency"]
        meta["tz"] = fi["timezone"]
        meta["soort"] = fi["quoteType"]
    except YFRateLimitError:
        _markeer_rate_limit()
        raise  # niet cachen: straks opnieuw proberen
    except Exception:  # noqa: BLE001
        pass
    if not meta["naam"]:
        try:
            info = yf.Ticker(ticker).info or {}
            meta["soort"] = meta["soort"] or info.get("quoteType")
            meta["naam"] = info.get("longName") or info.get("shortName")
        except YFRateLimitError:
            _markeer_rate_limit()
            raise
        except Exception:  # noqa: BLE001
            pass
    soort = str(meta["soort"] or "").upper()
    meta["crypto"] = soort == "CRYPTOCURRENCY" if soort else looks_like_crypto(t)
    meta["naam"] = clean_name(meta["naam"] or "", meta["crypto"]) or ticker
    # terugval op basis van de tickernaam
    if not meta["valuta"]:
        meta["valuta"] = "EUR" if t.endswith(("-EUR", ".AS", ".PA", ".DE", ".BR")) else "USD"
    if not meta["tz"] and not meta["crypto"] and "." not in t:
        meta["tz"] = US_TZ  # ticker zonder beurs-achtervoegsel = VS
    return meta


def us_session(ts: pd.Timestamp) -> str:
    """'pre', 'regulier', 'post' of 'dicht' voor een tijdstip (VS-handelstijden)."""
    t = ts.tz_convert(US_TZ)
    if t.weekday() >= 5:
        return "dicht"
    m = t.hour * 60 + t.minute
    if US_PRE_START <= m < US_OPEN:
        return "pre"
    if US_OPEN <= m < US_CLOSE:
        return "regulier"
    if US_CLOSE <= m < US_POST_END:
        return "post"
    return "dicht"


MAX_THREADS = 6  # totaal voor de hele app, over alle sessies en fragmenten heen


@st.cache_resource
def _gedeelde_pool() -> ThreadPoolExecutor:
    """Eén vaste pool met een paar threads voor de hele app. Voorheen werd er
    bij elke verversing een nieuwe pool gemaakt en startte yf.download één
    thread per ticker; op Streamlit Cloud gaf dat 'can't start new thread'."""
    return ThreadPoolExecutor(max_workers=MAX_THREADS, thread_name_prefix="yahoo")


def parallel(fn, items) -> list:
    """fn(x) voor elke x, verdeeld over de gedeelde pool. Geeft per item het
    resultaat terug, of None als het mislukte."""
    items = list(items)
    if not items:
        return []
    ctx = get_script_run_ctx() if get_script_run_ctx else None

    def taak(x):
        if ctx is not None:
            add_script_run_ctx(threading.current_thread(), ctx)
        try:
            return fn(x)
        except Exception:  # noqa: BLE001
            return None

    if len(items) == 1:
        return [taak(items[0])]
    return list(_gedeelde_pool().map(taak, items))


def vooraf_ophalen(fn, items):
    """Roept een gecachte functie voor veel tickers tegelijk aan, zodat de cache
    gevuld is. Fouten worden genegeerd: die komen later per ticker netjes terug."""
    items = list(items)
    if len(items) >= 2:
        parallel(fn, items)


def crypto_pair(ticker: str, valuta: str) -> str:
    """BTC-USD -> BTC-EUR (of andersom): hetzelfde coin in een andere valuta."""
    return ticker.upper().rsplit("-", 1)[0] + f"-{valuta}"


def fx_rate(van: str, naar: str, intraday_map: dict):
    """Wisselkoers: 1 `van` = x `naar`. Eerst live (intraday), dan de laatste
    dagkoers; Yahoo heeft niet elk paar in beide richtingen, dus ook omgekeerd."""
    if van == naar:
        return 1.0
    for paar, omkeren in ((f"{van}{naar}=X", False), (f"{naar}{van}=X", True)):
        s = intraday_map.get(paar)
        if s is not None and not s.empty:
            r = float(s.iloc[-1])
            return 1 / r if omkeren else r
    for paar, omkeren in ((f"{van}{naar}=X", False), (f"{naar}{van}=X", True)):
        try:
            r = float(fetch_daily_closes(paar).iloc[-1])
            return 1 / r if omkeren else r
        except Exception:  # noqa: BLE001
            continue
    return None


def convert(prijs: float, valuta: str, naar: str, intraday_map: dict):
    """Prijs omrekenen naar `naar`; None als er geen wisselkoers is."""
    if valuta == "GBp":  # Londen noteert in pence
        prijs, valuta = prijs / 100, "GBP"
    r = fx_rate(valuta, naar, intraday_map)
    return prijs * r if r else None


@st.cache_data(ttl=900, show_spinner=False)
def fetch_daily_closes(ticker: str) -> pd.Series:
    """Dagelijkse closes (5 jaar). Ticker.history geeft altijd platte kolommen,
    in tegenstelling tot yf.download (die recent MultiIndex-kolommen teruggeeft)."""
    try:
        hist = yf.Ticker(ticker).history(period="5y", interval="1d", auto_adjust=True)
    except YFRateLimitError:
        _markeer_rate_limit()
        raise ValueError("Yahoo: te veel verzoeken, probeer het over een paar minuten opnieuw")
    if hist.empty:
        raise ValueError("geen data (verkeerde ticker of Yahoo onbereikbaar)")
    closes = hist["Close"].dropna()
    if closes.index.tz is not None:
        closes.index = closes.index.tz_localize(None)
    return closes


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def fetch_weekly_max(ticker: str) -> pd.Series:
    """Weekslotkoersen over de hele beschikbare historie (voor de thermometer)."""
    hist = yf.Ticker(ticker).history(period="max", interval="1d", auto_adjust=True)
    if hist.empty:
        raise ValueError("geen historie")
    closes = hist["Close"].dropna()
    if closes.index.tz is not None:
        closes.index = closes.index.tz_localize(None)
    return closes.resample("W").last().dropna()


def thermometer(ticker: str, live_price=None) -> dict:
    """Afstand van de koers tot de 200w-MA, plus de historische uitersten als context."""
    weekly = fetch_weekly_max(ticker)
    ma = weekly.rolling(THERMO_MA_WEKEN).mean()
    afstand = (weekly / ma - 1).dropna() * 100
    if afstand.empty:
        raise ValueError("te weinig historie voor een 200w-MA")
    verleden = afstand.iloc[:-1] if len(afstand) > 1 else afstand  # lopende week niet
    prijs = live_price if live_price is not None else float(weekly.iloc[-1])
    ma_nu = float(ma.iloc[-1])
    return {
        "afstand": (prijs / ma_nu - 1) * 100,
        "prijs": prijs,
        "ma": ma_nu,
        "laagste": (float(verleden.min()), verleden.idxmin()),
        "hoogste": (float(verleden.max()), verleden.idxmax()),
        "sinds": verleden.index[0],
    }


def thermo_zone(afstand: float, cfg: dict) -> tuple:
    """(naam, ondergrens, bovengrens) van de zone waar de afstand in valt."""
    onder = None
    for tot, naam in cfg["zones"]:
        if afstand <= tot:
            return naam, onder, tot
        onder = tot
    return cfg["zones"][-1][1], cfg["zones"][-2][0], None


# Crypto Fear & Greed: CoinMarketCap, met alternative.me als terugval.
# - Met een (gratis) CMC API-sleutel in .streamlit/secrets.toml (CMC_API_KEY = "...")
#   gebruikt de app de officiële API.
# - Zonder sleutel: het JSON-endpoint dat de CMC-website zelf gebruikt. Geen
#   officiële API, dus kan zonder aankondiging veranderen.
# - Lukt beide niet, dan alternative.me (die werkt maar één keer per dag bij).
CMC_FNG_LATEST = "https://pro-api.coinmarketcap.com/v3/fear-and-greed/latest"
CMC_FNG_CHART = "https://api.coinmarketcap.com/data-api/v3/fear-greed/chart"
ALT_FNG_URL = "https://api.alternative.me/fng/?limit=1"


def _cmc_api_key():
    try:
        return st.secrets.get("CMC_API_KEY")
    except Exception:  # noqa: BLE001  (geen secrets.toml)
        return None


@st.cache_data(ttl=900, show_spinner=False)
def fetch_crypto_fear_greed() -> dict:
    fouten = []
    sleutel = _cmc_api_key()
    if sleutel:
        try:
            resp = requests.get(
                CMC_FNG_LATEST, timeout=10,
                headers={"X-CMC_PRO_API_KEY": sleutel, "Accept": "application/json"},
            )
            resp.raise_for_status()
            d = resp.json()["data"]
            return {"waarde": int(round(float(d["value"]))),
                    "classificatie": d.get("value_classification", ""),
                    "bron": "CoinMarketCap", "zones": "cmc"}
        except Exception as e:  # noqa: BLE001
            fouten.append(f"CMC-API: {e}")
    try:
        nu = int(time.time())
        resp = requests.get(
            CMC_FNG_CHART, params={"start": nu - 7 * 86400, "end": nu},
            headers={"User-Agent": CNN_HEADERS["User-Agent"], "Accept": "application/json"},
            timeout=10,
        )
        resp.raise_for_status()
        d = resp.json()["data"]
        laatste = (d.get("historicalValues") or {}).get("now") or d["dataList"][-1]
        return {"waarde": int(round(float(laatste["score"]))),
                "classificatie": laatste.get("name", ""),
                "bron": "CoinMarketCap", "zones": "cmc"}
    except Exception as e:  # noqa: BLE001
        fouten.append(f"CMC-website: {e}")
    resp = requests.get(ALT_FNG_URL, timeout=10)
    resp.raise_for_status()
    d = resp.json()["data"][0]
    return {"waarde": int(d["value"]), "classificatie": d["value_classification"],
            "bron": "alternative.me", "zones": "standaard", "fouten": fouten}


# ---------------------------------------------------------------------------
# BITVAVO: je crypto-wallet (alleen lezen)
# ---------------------------------------------------------------------------
# Sleutel in .streamlit/secrets.toml (of Streamlit Cloud -> Settings -> Secrets):
#   BITVAVO_API_KEY = "..."
#   BITVAVO_API_SECRET = "..."
# Munten in vaste staking komen automatisch mee via /stakingBalance.
# Gebruik een sleutel met ALLEEN 'View access'. Zonder sleutel werkt alles zoals
# vroeger: dan komt 'Mijn crypto' uit het tekstveld in de zijbalk.
BITVAVO_URL = "https://api.bitvavo.com/v2"
# Munt op Bitvavo -> ticker op Yahoo. Standaard wordt dat <MUNT>-USD; alleen
# munten waarvoor Yahoo een nummer gebruikt (naamconflict) moeten hier staan.
BITVAVO_YAHOO = {"HYPE": "HYPE32196-USD", "LIGHTER": "LIT39125-USD", "LIT": "LIT39125-USD"}
BITVAVO_MIN_WAARDE = 1.0  # posities onder € 1 (stof van oude trades) niet tonen
# Hoe lang saldo, staking en koersen van Bitvavo bewaard blijven (seconden). Lager = vaker
# vers. Elke ronde kost ~11 van de (ruim) 1.000 'gewichtspunten' per minuut die Bitvavo toestaat.
BITVAVO_VERS_SEC = 15


def _bitvavo_sleutel():
    try:
        key, secret = st.secrets.get("BITVAVO_API_KEY"), st.secrets.get("BITVAVO_API_SECRET")
    except Exception:  # noqa: BLE001  (geen secrets.toml)
        return None
    return (key, secret) if key and secret else None


def _bitvavo_privé(pad: str):
    """GET met Bitvavo's handtekening: HMAC-SHA256 over tijd + methode + pad."""
    sleutel = _bitvavo_sleutel()
    if not sleutel:
        raise ValueError("geen Bitvavo-sleutel in de geheime instellingen")
    key, secret = sleutel
    tijd = str(int(time.time() * 1000))
    handtekening = hmac.new(secret.encode(), f"{tijd}GET/v2{pad}".encode(), hashlib.sha256).hexdigest()
    resp = requests.get(BITVAVO_URL + pad, timeout=10, headers={
        "Bitvavo-Access-Key": key, "Bitvavo-Access-Signature": handtekening,
        "Bitvavo-Access-Timestamp": tijd, "Bitvavo-Access-Window": "10000",
    })
    if resp.status_code != 200:
        try:
            melding = resp.json().get("error", resp.text)
        except Exception:  # noqa: BLE001
            melding = resp.text
        raise ValueError(f"Bitvavo {resp.status_code}: {melding}")
    return resp.json()


@st.cache_data(ttl=BITVAVO_VERS_SEC, show_spinner=False)
def fetch_bitvavo_saldo() -> dict:
    """{munt: (beschikbaar, in orders)}, BITVAVO_VERS_SEC bewaard. Vaste staking zit hier niet in."""
    uit = {}
    for r in _bitvavo_privé("/balance"):
        beschikbaar, in_order = float(r.get("available") or 0), float(r.get("inOrder") or 0)
        if beschikbaar + in_order > 0:
            uit[r["symbol"]] = (beschikbaar, in_order)
    return uit


@st.cache_data(ttl=BITVAVO_VERS_SEC, show_spinner=False)
def fetch_bitvavo_staking() -> dict:
    """{munt: aantal in vaste staking}, BITVAVO_VERS_SEC bewaard (GET /stakingBalance)."""
    uit = {}
    for r in _bitvavo_privé("/stakingBalance"):
        aantal = float(r.get("amount") or 0)
        if aantal > 0:
            uit[r["symbol"]] = uit.get(r["symbol"], 0.0) + aantal
    return uit


@st.cache_data(ttl=BITVAVO_VERS_SEC, show_spinner=False)
def fetch_bitvavo_koersen() -> dict:
    """Openbare koersen van Bitvavo, {markt: prijs}, BITVAVO_VERS_SEC bewaard."""
    resp = requests.get(BITVAVO_URL + "/ticker/price", timeout=10)
    resp.raise_for_status()
    return {r["market"]: float(r["price"]) for r in resp.json() if r.get("price")}


def bitvavo_wallet():
    """None zonder sleutel. Anders {'posities': [...], 'euro': x, 'geen_koers': [...]} of {'fout': '...'}.
    Elke positie: munt, Yahoo-ticker, aantal (wallet + in orders + vaste staking), koers en waarde
    in euro. Lukt de staking-opvraag niet, dan staat de reden in 'staking_fout'."""
    if not _bitvavo_sleutel():
        return None
    try:
        saldo = fetch_bitvavo_saldo()
        koersen = fetch_bitvavo_koersen()
    except Exception as e:  # noqa: BLE001
        return {"fout": str(e)}
    try:
        staking, staking_fout = fetch_bitvavo_staking(), None
    except Exception as e:  # noqa: BLE001
        staking, staking_fout = {}, str(e)
    posities, geen_koers = [], []
    for munt in sorted(set(saldo) | set(staking)):
        if munt == "EUR":
            continue
        beschikbaar, in_order = saldo.get(munt, (0.0, 0.0))
        gestaked = staking.get(munt, 0.0)
        aantal = beschikbaar + in_order + gestaked
        koers = koersen.get(f"{munt}-EUR")
        waarde = aantal * koers if koers else None
        if waarde is None:
            geen_koers.append(munt)
        elif waarde < BITVAVO_MIN_WAARDE:
            continue
        posities.append({"munt": munt, "ticker": BITVAVO_YAHOO.get(munt, f"{munt}-USD"),
                         "aantal": aantal, "beschikbaar": beschikbaar, "in_order": in_order,
                         "gestaked": gestaked, "koers": koers, "waarde": waarde})
    posities.sort(key=lambda p: p["waarde"] or 0, reverse=True)
    return {"posities": posities, "euro": sum(saldo.get("EUR", (0.0, 0.0))), "geen_koers": geen_koers,
            "staking_fout": staking_fout}


CMC_FNG_HISTORICAL = "https://pro-api.coinmarketcap.com/v3/fear-and-greed/historical"
FNG_HISTORIE_START = pd.Timestamp("2018-01-01", tz="UTC")


def _cmc_tijd(t) -> pd.Timestamp:
    """CMC-tijdstempel (seconden of milliseconden, als tekst of getal) -> datum."""
    t = float(t)
    return pd.Timestamp(t, unit="ms" if t > 1e11 else "s", tz="UTC").normalize().tz_localize(None)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def fetch_crypto_fear_greed_historie() -> pd.DataFrame:
    """Dagwaarden van de CoinMarketCap Fear & Greed (dezelfde bron als de meter),
    met de BTC-prijs erbij. Kolommen: datum, fng, btc. 6 uur bewaard.
    Eerst de grafiekdata van de CMC-website (gratis, met BTC-prijs), per jaar
    opgehaald; lukt dat niet, dan de officiële API (kost credits)."""
    rijen = []
    nu = pd.Timestamp.now(tz="UTC")
    try:
        van = FNG_HISTORIE_START
        while van < nu:
            tot = min(van + pd.Timedelta(days=365), nu)
            resp = requests.get(
                CMC_FNG_CHART,
                params={"start": int(van.timestamp()), "end": int(tot.timestamp())},
                headers={"User-Agent": CNN_HEADERS["User-Agent"], "Accept": "application/json"},
                timeout=15,
            )
            resp.raise_for_status()
            for d in (resp.json().get("data") or {}).get("dataList") or []:
                btc = d.get("btcPrice")
                rijen.append({"datum": _cmc_tijd(d["timestamp"]), "fng": float(d["score"]),
                              "btc": float(btc) if btc not in (None, "") else None})
            van = tot
    except Exception:  # noqa: BLE001
        rijen = []
    sleutel = _cmc_api_key()
    if not rijen and sleutel:
        for pagina in range(10):  # 500 dagen per verzoek
            resp = requests.get(
                CMC_FNG_HISTORICAL, params={"start": 1 + pagina * 500, "limit": 500}, timeout=15,
                headers={"X-CMC_PRO_API_KEY": sleutel, "Accept": "application/json"},
            )
            resp.raise_for_status()
            data = resp.json().get("data") or []
            rijen += [{"datum": _cmc_tijd(d["timestamp"]), "fng": float(d["value"]), "btc": None}
                      for d in data]
            if len(data) < 500:
                break
    if not rijen:
        raise ValueError("geen Fear & Greed-geschiedenis van CoinMarketCap")
    df = (pd.DataFrame(rijen).dropna(subset=["fng"])
          .sort_values("datum").drop_duplicates("datum", keep="last"))
    # BTC-prijs ontbreekt (API-route of losse dagen): aanvullen met Yahoo-dagkoersen
    if df["btc"].isna().any():
        try:
            yahoo = fetch_daily_closes("BTC-USD")
            yahoo.index = pd.to_datetime(yahoo.index).normalize()
            df["btc"] = df["btc"].fillna(df["datum"].map(yahoo))
        except Exception:  # noqa: BLE001
            pass
    return df.dropna(subset=["btc"]).reset_index(drop=True)


CNN_FNG_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
CNN_HEADERS = {
    # CNN weigert verzoeken zonder browser-achtige headers
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Referer": "https://edition.cnn.com/markets/fear-and-greed",
}


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_stock_fear_greed() -> dict:
    """CNN Fear & Greed (aandelen). Geen officiële API: dit is het JSON-endpoint
    dat CNN's eigen pagina gebruikt. Kan zonder aankondiging veranderen."""
    resp = requests.get(CNN_FNG_URL, headers=CNN_HEADERS, timeout=10)
    resp.raise_for_status()
    data = resp.json()["fear_and_greed"]
    return {"waarde": int(round(float(data["score"]))), "classificatie": data["rating"]}


def looks_like_crypto(ticker: str) -> bool:
    """Gok op basis van de tickernaam (BTC-USD, ETH-EUR, ...)."""
    return ticker.upper().endswith(CRYPTO_SUFFIXES)


def is_crypto(ticker: str) -> bool:
    """Crypto volgens Yahoo (zie fetch_meta), met de tickernaam als terugval."""
    return fetch_meta(ticker)["crypto"]


def _pct(now, ref):
    if ref is None or pd.isna(ref) or ref == 0:
        return None
    return round((now / ref - 1) * 100, 2)


def _at_or_before(series: pd.Series, ts):
    s = series[series.index <= ts]
    return float(s.iloc[-1]) if not s.empty else None


@st.cache_data(ttl=12 * 3600, max_entries=500, show_spinner=False)
def _yahoo_vorige_slot(ticker: str, handelsdag: str) -> float:
    """Yahoo's eigen vorige slotkoers (regularMarketPreviousClose): hetzelfde getal
    waarmee de Yahoo-website en brokers het dagpercentage berekenen.
    `handelsdag` (vandaag op de beurs) zit in de cache-sleutel, zodat er per
    handelsdag precies één keer opgehaald wordt. Fouten worden niet gecachet."""
    try:
        info = yf.Ticker(ticker).info or {}
    except YFRateLimitError:
        _markeer_rate_limit()
        raise
    ref = info.get("regularMarketPreviousClose") or info.get("previousClose")
    if not ref:
        raise ValueError("geen vorige slotkoers van Yahoo")
    # Controle: Yahoo's quote moet al over deze handelsdag gaan. Anders is
    # 'vorige slotkoers' nog die van een dag eerder (niet cachen, later opnieuw).
    t = info.get("regularMarketTime")
    tz = info.get("exchangeTimezoneName")
    if t and tz:
        quote_dag = pd.Timestamp(t, unit="s", tz="UTC").tz_convert(tz).date().isoformat()
        if quote_dag != handelsdag:
            raise ValueError("Yahoo-quote nog niet bijgewerkt voor vandaag")
    return float(ref)


def vorige_slotkoers(ticker: str, handelsdag) -> float | None:
    """Vorige slotkoers volgens Yahoo, of None als die (nog) niet op te halen is."""
    try:
        return _yahoo_vorige_slot(ticker, handelsdag.isoformat())
    except Exception:  # noqa: BLE001
        return None


def vorige_werkdag(dag):
    """Werkdag vóór `dag` (ma -> vr). Feestdagen kent dit niet."""
    dag -= timedelta(days=1)
    while dag.weekday() >= 5:
        dag -= timedelta(days=1)
    return dag


@st.cache_data(ttl=900, show_spinner=False)
def daily_stats(ticker: str) -> dict:
    """Alles wat alleen van de dagdata afhangt (5 jaar historie, MA's), 15 min
    bewaard. Scheelt bij elke verversing het opnieuw doorrekenen van de MA's."""
    daily = fetch_daily_closes(ticker)
    weekly = daily.resample("W").last().dropna()  # laatste bar = lopende week
    return {
        "daily": daily,
        "mas": {
            "20w": weekly.rolling(20).mean().iloc[-1],
            "50w": weekly.rolling(50).mean().iloc[-1],
            "200w": weekly.rolling(200).mean().iloc[-1],
            "200d": daily.rolling(200).mean().iloc[-1],
        },
    }


def compute_row(ticker: str, weights: dict, intraday_map: dict) -> dict:
    stats = daily_stats(ticker)
    daily = stats["daily"]
    crypto = is_crypto(ticker)

    meta = fetch_meta(ticker)
    currency = meta["valuta"]
    now_utc = pd.Timestamp.now(tz="UTC")

    # Bij VS-aandelen zitten voor- en nabeursbars in de intraday-data.
    # Die halen we eruit, zodat prijs, score en 1u/dag op de reguliere handel blijven.
    raw = intraday_map.get(ticker, pd.Series(dtype=float))
    us_stock = not crypto and meta["tz"] == US_TZ
    if us_stock and not raw.empty:
        local = raw.index.tz_convert(US_TZ)
        mins = local.hour * 60 + local.minute
        regulier = (local.weekday < 5) & (mins >= US_OPEN) & (mins < US_CLOSE)
        intraday, ext_bars = raw[regulier], raw[~regulier]
    else:
        intraday, ext_bars = raw, pd.Series(dtype=float)

    if not intraday.empty:
        price = float(intraday.iloc[-1])
        last_ts = intraday.index[-1]
        # datum in tijdzone van de beurs
        last_date = (last_ts.tz_convert(meta["tz"]) if meta["tz"] else last_ts).date()
        updated = last_ts.tz_convert("Europe/Amsterdam").strftime("%d-%m %H:%M")
        # "Live" = laatste koers is recent (Yahoo vertraagt sommige beurzen ~15 min)
        live = now_utc - last_ts.tz_convert("UTC") < pd.Timedelta(minutes=45)
    else:
        price = float(daily.iloc[-1])
        last_ts, live = None, False
        last_date = daily.index[-1].date()
        updated = last_date.strftime("%d-%m")

    # Beurs dicht: gebruik de officiële slotkoers (incl. slotveiling)
    # in plaats van de laatste 5-minutenbar.
    if not crypto and not live and daily.index[-1].date() == last_date:
        price = float(daily.iloc[-1])

    # Voor-/nabeurs: alleen tonen als die sessie nu loopt en de koers vers is.
    ext_sessie = ext_prijs = ext_pct = None
    if us_stock and not ext_bars.empty:
        nu_sessie = us_session(now_utc)
        ext_ts = ext_bars.index[-1]
        if (
            nu_sessie in ("pre", "post")
            and us_session(ext_ts) == nu_sessie
            and now_utc - ext_ts.tz_convert("UTC") < EXT_MAX_AGE
        ):
            ext_sessie = nu_sessie
            ext_prijs = float(ext_bars.iloc[-1])
            ext_pct = _pct(ext_prijs, price)  # t.o.v. de laatste slotkoers
            updated = ext_ts.tz_convert("Europe/Amsterdam").strftime("%d-%m %H:%M")

    # Marktstatus voor het lampje: open (reguliere handel), voor-/nabeurs, of dicht.
    if crypto:
        markt = "open"  # crypto handelt 24/7
    elif ext_sessie:
        markt = ext_sessie
    elif live:
        markt = "open"
    else:
        markt = "dicht"

    # 1 uur: alleen zinvol als er nu gehandeld wordt
    ch_1h = _pct(price, _at_or_before(intraday, last_ts - pd.Timedelta(hours=1))) if live else None

    # 24 uur: crypto echt 24u terug; aandelen t.o.v. slotkoers vorige handelsdag.
    # Aandelen: alleen als er vandaag (kalenderdag op de beurs) al gehandeld is.
    # Anders is het percentage van een vorige dag; dan tonen we alleen de prijs
    # (de slotkoers) en eventueel de voorbeurs.
    vandaag_beurs = now_utc.tz_convert(meta["tz"] or "Europe/Amsterdam").date()
    dag_actueel = crypto or last_date == vandaag_beurs
    ref = None
    if crypto and last_ts is not None:
        ref = _at_or_before(intraday, last_ts - pd.Timedelta(hours=24))
    elif dag_actueel:
        # Referentie = Yahoo's eigen vorige slotkoers (zoals op de website).
        ref = vorige_slotkoers(ticker, last_date)
        if ref is None:
            # Terugval: dagdata, maar alleen als die rij echt van de vorige
            # handelsdag is. Yahoo mist soms de dagbar van gisteren; dan zou
            # het percentage stilletjes over twee dagen gaan. Liever "–".
            prev = daily[daily.index.date < last_date]
            if not prev.empty and prev.index[-1].date() >= vorige_werkdag(last_date):
                ref = float(prev.iloc[-1])
    ch_24h = _pct(price, ref)
    ref_24h = ref

    # 7 dagen: slotkoers van (uiterlijk) een week geleden
    week_ago = daily[daily.index.date <= last_date - timedelta(days=7)]
    ref_7d = float(week_ago.iloc[-1]) if not week_ago.empty else None
    ch_7d = _pct(price, ref_7d)

    # 30 dagen: slotkoers van (uiterlijk) 30 dagen geleden
    month_ago = daily[daily.index.date <= last_date - timedelta(days=30)]
    ref_30d = float(month_ago.iloc[-1]) if not month_ago.empty else None
    ch_30d = _pct(price, ref_30d)

    # Prijs in euro én dollar. Crypto: bij voorkeur het echte handelspaar op Yahoo
    # (bv. BTC-EUR naast BTC-USD). Verder omrekenen met de live wisselkoers.
    omgerekend_prijzen = {}
    for doel in ("EUR", "USD"):
        if currency == doel:
            omgerekend_prijzen[doel] = (price, False)
            continue
        paar = intraday_map.get(crypto_pair(ticker, doel)) if crypto else None
        if paar is not None and not paar.empty:
            omgerekend_prijzen[doel] = (float(paar.iloc[-1]), False)
        else:
            v = convert(price, currency, doel, intraday_map)
            omgerekend_prijzen[doel] = (v, v is not None)

    # Aandelen alleen in dollar of euro tonen. Andere valuta (pond, Zwitserse
    # frank, Deense kroon, ...) -> hoofdprijs in dollar, euro als tweede.
    # Percentages en MA-afstanden blijven in de eigen valuta (die gaan over het
    # aandeel zelf, niet over de wisselkoers).
    weergave_valuta, prijs_omgerekend = currency, False
    weergave_prijs, weergave_ext = price, ext_prijs
    if not crypto and currency not in ("USD", "EUR"):
        usd = omgerekend_prijzen["USD"][0]
        if usd is not None:
            factor = usd / price if price else None
            weergave_valuta, weergave_prijs, prijs_omgerekend = "USD", usd, True
            if ext_prijs is not None and factor:
                weergave_ext = ext_prijs * factor

    # Referentiekoersen in de weergavevaluta, voor de stijging/daling in geld.
    f = weergave_prijs / price if price else None
    refs = {k: (v * f if v is not None and f else None)
            for k, v in (("24u", ref_24h), ("7d", ref_7d), ("30d", ref_30d))}

    mas = stats["mas"]
    pcts = {
        k: None if pd.isna(v) else round((price - float(v)) / float(v) * 100, 2)
        for k, v in mas.items()
    }
    # Lager onder de MA = hogere score. Ontbrekende MA's tellen niet mee.
    score = sum(-p * weights[k] for k, p in pcts.items() if p is not None)

    return {
        "ticker": ticker,
        "naam": meta["naam"],
        "prijs": weergave_prijs,
        "prijs_omgerekend": prijs_omgerekend,
        "ext_sessie": ext_sessie,
        "ext_prijs": weergave_ext,
        "%_ext": ext_pct,
        "valuta": weergave_valuta,
        "eigen_valuta": currency,
        "dag_actueel": dag_actueel,
        "markt": markt,
        "bijgewerkt": updated,
        "%_1u": ch_1h,
        "%_24u": ch_24h,
        "%_7d": ch_7d,
        "%_30d": ch_30d,
        **{f"ref_{k}": v for k, v in refs.items()},
        "prijs_eur": omgerekend_prijzen["EUR"][0],
        "eur_omgerekend": omgerekend_prijzen["EUR"][1],
        "prijs_usd": omgerekend_prijzen["USD"][0],
        "usd_omgerekend": omgerekend_prijzen["USD"][1],
        **{f"%_vs_{k}": p for k, p in pcts.items()},
        "score": round(score, 1),
    }


def build_ranking(tickers: list, weights: dict):
    vooraf_ophalen(fetch_meta, tickers)
    # Alles in één verzoek: de tickers zelf, voor crypto het paar in de andere
    # valuta (BTC-EUR bij BTC-USD), en de wisselkoersen om de rest om te rekenen.
    batch = list(tickers)
    for t in tickers:
        if is_crypto(t):
            batch += [p for p in (crypto_pair(t, "EUR"), crypto_pair(t, "USD")) if p != t.upper()]
    batch.append(FX_TICKER)
    for cur in {fetch_meta(t)["valuta"] for t in tickers} - {"EUR", "USD"}:
        basis = "GBP" if cur == "GBp" else cur
        batch += [f"{basis}USD=X", f"{basis}EUR=X"]
    batch = list(dict.fromkeys(batch))  # dubbele eruit, volgorde behouden
    try:
        intraday_map = fetch_intraday_batch(tuple(batch))
    except Exception:  # noqa: BLE001
        intraday_map = {}  # val terug op dagdata

    vooraf_ophalen(daily_stats, tickers)  # 5 jaar historie + MA's, gelijktijdig
    rows, errors = [], []
    for t in tickers:
        try:
            rows.append(compute_row(t, weights, intraday_map))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}: {e}")
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values("score", ascending=False).reset_index(drop=True)
    return df, errors


# ---------------------------------------------------------------------------
# UI-ONDERDELEN (inline SVG/HTML, geen externe assets)
# ---------------------------------------------------------------------------

ZONES = [  # (van, tot, naam, kleur)
    (0, 25, "Extreme Fear", "#d64545"),
    (25, 45, "Fear", "#ee8a35"),
    (45, 55, "Neutral", "#e9c440"),
    (55, 75, "Greed", "#9acd5c"),
    (75, 100, "Extreme Greed", "#2e9e58"),
]


def _polar(cx, cy, r, value):
    angle = math.radians(180 - value / 100 * 180)
    return cx + r * math.cos(angle), cy - r * math.sin(angle)


# Donkerdere tint voor de zonenaam onder het getal (geel/lichtgroen is slecht leesbaar)
# CoinMarketCap deelt de index in vijf gelijke stukken van 20 in
CMC_ZONES = [
    (0, 20, "Extreme Fear", "#d64545"),
    (20, 40, "Fear", "#ee8a35"),
    (40, 60, "Neutral", "#e9c440"),
    (60, 80, "Greed", "#9acd5c"),
    (80, 100, "Extreme Greed", "#2e9e58"),
]
FNG_ZONES = {"standaard": ZONES, "cmc": CMC_ZONES}


def _ticks(zones) -> list:
    return [(g, str(g)) for g in sorted({lo for lo, *_ in zones} | {hi for _, hi, *_ in zones})]


FNG_TEKSTKLEUREN = {"Neutral": "#b08a0c", "Greed": "#5f9a2c"}


def gauge_svg(value, title: str, zones=ZONES, label=None, ticks=None,
              sublabel=None, sublabel_color="currentColor") -> str:
    """Halve-cirkelmeter. `value` (0-100) = stand van de naald, `zones` in
    dezelfde 0-100-schaal, `ticks` = [(positie, tekst)] langs de buitenkant."""
    cx, cy, r, w = 110, 105, 85, 20
    gap = 0.8
    parts = []
    for lo, hi, name, color in zones:
        a0, a1 = lo + (gap if lo > 0 else 0), hi - (gap if hi < 100 else 0)
        x0, y0 = _polar(cx, cy, r, a0)
        x1, y1 = _polar(cx, cy, r, a1)
        parts.append(
            f'<path d="M{x0:.1f},{y0:.1f} A{r},{r} 0 0 1 {x1:.1f},{y1:.1f}" '
            f'stroke="{color}" stroke-width="{w}" fill="none"/>'
        )
        # naam binnen de boog, bij twee woorden op twee regels
        tx, ty = _polar(cx, cy, r - w - 8, (lo + hi) / 2)
        woorden = ZONE_AFBREKEN.get(name, name).split(" ", 1)
        regels = "".join(
            f'<tspan x="{tx:.1f}" dy="{0 if i == 0 else 6.5}">{wd}</tspan>'
            for i, wd in enumerate(woorden)
        )
        parts.append(
            f'<text x="{tx:.1f}" y="{ty - (3 if len(woorden) > 1 else 0):.1f}" font-size="6" '
            f'text-anchor="middle" fill="currentColor" opacity="0.7">{regels}</text>'
        )
    for p, txt in ticks or []:
        tx, ty = _polar(cx, cy, r + w / 2 + 7, p)
        parts.append(
            f'<text x="{tx:.1f}" y="{ty + 2:.1f}" font-size="6" text-anchor="middle" '
            f'fill="currentColor" opacity="0.55">{txt}</text>'
        )
    if value is not None:
        nx, ny = _polar(cx, cy, r - 4, max(0, min(100, value)))
        parts.append(
            f'<line x1="{cx}" y1="{cy}" x2="{nx:.1f}" y2="{ny:.1f}" '
            f'stroke="currentColor" stroke-width="3" stroke-linecap="round"/>'
        )
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="5" fill="currentColor"/>')
        label = label if label is not None else f"{value}"
    else:
        label = "n.v.t."
    parts.append(
        f'<text x="{cx}" y="{cy + 22}" font-size="18" font-weight="600" '
        f'text-anchor="middle" fill="currentColor">{label}</text>'
    )
    if sublabel:
        parts.append(
            f'<text x="{cx}" y="{cy + 36}" font-size="10" font-weight="700" '
            f'text-anchor="middle" fill="{sublabel_color}">{sublabel}</text>'
        )
    return (
        f'<div style="text-align:center">'
        f'<div style="font-size:0.9rem;opacity:0.8">{title}</div>'
        f'<svg viewBox="0 -6 220 150" style="width:100%;max-width:240px">'
        f'{"".join(parts)}</svg></div>'
    )


CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "GBp": "p "}


def format_price(price: float, currency: str) -> str:
    decimals = 2 if price >= 1 else 4  # kleine coins (bv. ADA) meer decimalen
    sym = CURRENCY_SYMBOLS.get(currency, f"{currency} " if currency else "")
    # Nederlandse notatie: punt voor duizendtallen, komma voor decimalen
    txt = f"{price:,.{decimals}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{sym}{txt}"


def change_chip(label: str, pct) -> str:
    if pct is None or pd.isna(pct):
        val, color = "–", "inherit"
    else:
        val = f"{pct:+.1f}%".replace(".", ",")
        color = "#d64545" if pct < 0 else "#2e9e58"
    return (
        f'<span style="white-space:nowrap"><span style="opacity:0.6">{label}</span> '
        f'<span style="color:{color};font-weight:600;font-variant-numeric:tabular-nums">{val}</span></span>'
    )


def hoofdprijs(row: pd.Series, kolom: str = "prijs") -> str:
    """Prijs in de weergavevaluta; '≈' als hij uit een andere valuta is omgerekend."""
    approx = "≈ " if row.get("prijs_omgerekend") is True else ""
    return approx + format_price(row[kolom], row["valuta"])


EXT_LABELS = {
    "pre": ("Voorbeurs", "Koers in de voorbeurs (04:00–09:30 New Yorkse tijd), t.o.v. de vorige slotkoers"),
    "post": ("Nabeurs", "Koers in de nabeurs (16:00–20:00 New Yorkse tijd), t.o.v. de slotkoers van vandaag"),
}


def ext_chip_html(row: pd.Series) -> str:
    """Klein, gedempt label naast de prijs, alleen als voor-/nabeurs actief is."""
    sessie = row.get("ext_sessie")
    if not isinstance(sessie, str) or sessie not in EXT_LABELS:
        return ""
    label, uitleg = EXT_LABELS[sessie]
    pct = row.get("%_ext")
    if pct is None or pd.isna(pct):
        pct_html = ""
    else:
        color = "#d64545" if pct < 0 else "#2e9e58"
        pct_html = (
            f'<span style="color:{color};font-weight:600">'
            f'{f"{pct:+.2f}%".replace(".", ",")}</span>'
        )
    return (
        f'<span title="{uitleg}" style="display:inline-flex;align-items:baseline;gap:5px;'
        f'padding:1px 8px;border-radius:999px;background:rgba(128,128,128,0.14);'
        f'font-size:0.74rem;font-variant-numeric:tabular-nums;white-space:nowrap">'
        f'<span style="opacity:0.65">{label}</span>'
        f'<span style="opacity:0.85">{hoofdprijs(row, "ext_prijs")}</span>'
        f"{pct_html}</span>"
    )


LAMPJES = {  # status: (kleur, pulseren, uitleg)
    "open": ("#2e9e58", True, "Live: er wordt nu gehandeld"),
    "pre": ("#e0a030", True, "Voorbeurs: handel buiten de reguliere uren"),
    "post": ("#e0a030", True, "Nabeurs: handel buiten de reguliere uren"),
    "dicht": ("#888888", False, "Beurs dicht: laatste koers is de slotkoers"),
}


VOORBEURS_KLEUR = LAMPJES["pre"][0]  # zelfde oranje als het lampje


ZON_SVG = (
    '<svg width="12" height="12" viewBox="0 0 24 24" style="vertical-align:-1px">'
    '<circle cx="12" cy="12" r="5" fill="currentColor"/>'
    '<g stroke="currentColor" stroke-width="2.4" stroke-linecap="round">'
    '<path d="M12 1.5v3M12 19.5v3M1.5 12h3M19.5 12h3M4.6 4.6l2.1 2.1M17.3 17.3l2.1 2.1'
    'M4.6 19.4l2.1-2.1M17.3 6.7l2.1-2.1"/></g></svg>'
)
MAAN_SVG = (
    '<svg width="11" height="11" viewBox="0 0 24 24" style="vertical-align:-1px">'
    '<path fill="currentColor" d="M21 14.5A9 9 0 0 1 9.5 3a9 9 0 1 0 11.5 11.5z"/></svg>'
)
NABEURS_KLEUR = "#5b9bd5"
SESSIE_STIJL = {  # sessie: (label, kleur, icoon)
    "pre": ("PRE", VOORBEURS_KLEUR, ZON_SVG),
    "post": ("POST", NABEURS_KLEUR, MAAN_SVG),
}
DAG_KOLOMMEN = ("%_24u", "%_dag_rang")


def _getal(x) -> bool:
    return x is not None and pd.notna(x)


def _bedrag(x: float, decimalen: int) -> str:
    """Verandering in geld, met teken, Nederlandse notatie (geen valutateken)."""
    txt = f"{x:+,.{decimalen}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return txt.replace("-", "−")


def _procent(x: float) -> str:
    return f"{x:+.2f}%".replace(".", ",").replace("-", "−")


def verandering_html(prijs, ref, pct, decimalen: int) -> str:
    """'+15,68  +1,83%' in groen of rood. Zonder referentie alleen het percentage."""
    kleur = "#2e9e58" if pct >= 0 else "#d64545"
    delen = []
    if _getal(ref) and _getal(prijs):
        delen.append(_bedrag(prijs - ref, decimalen))
    delen.append(_procent(pct))
    return f'<span style="color:{kleur};font-weight:600">{"&nbsp;&nbsp;".join(delen)}</span>'


def koers_blok_html(row: pd.Series, col: str = "%_24u") -> str:
    """Rechterkant van een regel, in TradingView-stijl:
    prijs groot; eronder de verandering in geld en procent; tijdens voor-/nabeurs
    een extra regel met zon (PRE) of maan (POST), de prijs daar en de beweging
    t.o.v. de slotkoers. In de voorbeurs staat de dag van gisteren er níet bij."""
    prijs = row["prijs"]
    dec = 2 if prijs >= 1 else 4
    regel = ('<div style="font-size:0.74rem;white-space:nowrap;margin-top:2px;'
             'font-variant-numeric:tabular-nums">')
    regels = []
    if col in DAG_KOLOMMEN:
        dag = row.get("%_24u")
        if _getal(dag):
            regels.append(regel + verandering_html(prijs, row.get("ref_24u"), dag, dec) + "</div>")
        sessie, e = row.get("ext_sessie"), row.get("%_ext")
        if isinstance(sessie, str) and sessie in SESSIE_STIJL and _getal(e):
            label, kleur, icoon = SESSIE_STIJL[sessie]
            uitleg = EXT_LABELS[sessie][1]
            ext_prijs = row.get("ext_prijs")
            regels.append(
                f'{regel}<span title="{uitleg}" style="color:{kleur};font-weight:800;'
                f'font-size:0.92em">{icoon} {label}</span>&nbsp;'
                f'<span style="opacity:0.85">{hoofdprijs(row, "ext_prijs")}</span>&nbsp;&nbsp;'
                f'{verandering_html(ext_prijs, prijs, e, dec)}</div>'
            )
        elif not _getal(dag) and row.get("dag_actueel") is False:
            regels.append(f'{regel}<span style="opacity:0.5">slotkoers · beurs dicht</span></div>')
    else:
        pct = row.get(col)
        if _getal(pct):
            regels.append(regel + verandering_html(prijs, row.get("ref" + col[1:]), pct, dec) + "</div>")
    return (
        '<div style="text-align:right;flex-shrink:0;line-height:1.15">'
        f'<div style="font-weight:750;font-size:0.98rem;font-variant-numeric:tabular-nums;'
        f'white-space:nowrap">{hoofdprijs(row)}</div>{"".join(regels)}</div>'
    )


def lampje_html(row: pd.Series) -> str:
    """Klein rondje vóór de naam: groen = live, oranje = voor-/nabeurs, grijs = dicht."""
    status = row.get("markt")
    if not isinstance(status, str) or status not in LAMPJES:
        return ""
    kleur, puls, uitleg = LAMPJES[status]
    return (
        f'<span title="{uitleg}" class="{"lampje-puls" if puls else ""}" '
        f'style="display:inline-block;width:7px;height:7px;border-radius:50%;'
        f'background:{kleur};color:{kleur};flex-shrink:0;align-self:center;'
        f'{"" if puls else "opacity:0.6;"}"></span>'
    )


def title_html(row: pd.Series, size: str = "0.95rem", stacked: bool = False, tag: str = "",
               extra: str = "") -> str:
    """Naam als hoofdtekst, de ticker klein en gedempt erachter (of eronder)."""
    naam = html.escape(str(row.get("naam") or row["ticker"]))
    richting = "flex-direction:column;gap:0;line-height:1.2" if stacked else "align-items:baseline;gap:6px"
    tag_html = (
        f'<span style="font-size:0.62rem;padding:0 6px;border-radius:999px;white-space:nowrap;'
        f'background:rgba(46,158,88,0.14);color:#2e9e58;font-weight:600">{tag}</span>'
        if tag else ""
    )
    lampje = lampje_html(row)
    naam_html = (
        f'<span style="display:inline-flex;align-items:center;gap:6px;min-width:0">{lampje}'
        f'<span style="font-weight:650;font-size:{size};white-space:nowrap;overflow:hidden;'
        f'text-overflow:ellipsis">{naam}</span></span>'
    )
    return (
        f'<div style="display:flex;{richting};min-width:0">'
        f'{naam_html}'
        f'<span style="font-size:0.7rem;opacity:0.5;white-space:nowrap">{row["ticker"]}{extra}</span>'
        f"{tag_html}</div>"
    )


def other_prices(row: pd.Series) -> list:
    """De prijs in euro en/of dollar naast de eigen valuta.
    '≈' = omgerekend met de wisselkoers, zonder = echt handelspaar."""
    out = []
    for cur in ("EUR", "USD"):
        if row["valuta"] == cur:
            continue
        v = row.get(f"prijs_{cur.lower()}")
        if v is None or pd.isna(v):
            continue
        approx = "≈ " if row.get(f"{cur.lower()}_omgerekend") else ""
        out.append(f"{approx}{format_price(float(v), cur)}")
    return out


def _aantal_kort(x: float) -> str:
    """Aantal leesbaar afgerond: 27,26240314 -> '27,26', 2211,41 -> '2.211,41',
    0,04026513 -> '0,04027' (onder de 1: vier significante cijfers)."""
    if x >= 1:
        txt = f"{x:,.2f}"
    else:
        dec = max(2, 3 - math.floor(math.log10(x))) if x > 0 else 2
        txt = f"{x:.{dec}f}"
    txt = txt.rstrip("0").rstrip(".") if "." in txt else txt
    return txt.replace(",", "_").replace(".", ",").replace("_", ".")


def _aantal_nl(x: float) -> str:
    """0.06000000 -> '0,06', 1234.5 -> '1.234,5' (max. 8 decimalen)."""
    txt = f"{x:,.8f}".rstrip("0").rstrip(".")
    return txt.replace(",", "_").replace(".", ",").replace("_", ".")


# Per soort een eigen label voor de korte periode: crypto handelt 24/7,
# aandelen vergelijken we met de vorige slotkoers.
MOVER_PERIODES = {
    False: {"Dag": "%_24u", "7d": "%_7d", "30d": "%_30d"},
    True: {"24u": "%_24u", "7d": "%_7d", "30d": "%_30d"},
}
MOVERS_TOP = 3


def mover_row_html(rank: int, row: pd.Series, col: str) -> str:
    """Compacte regel: rang, naam (ticker en euro/dollar-prijs klein eronder),
    rechts de koers in TradingView-stijl voor de gekozen periode."""
    uitleg = ETF_UITLEG.get(row["ticker"])
    info = (
        '<span title="Klik voor uitleg" style="display:inline-flex;align-items:center;justify-content:center;'
        'width:14px;height:14px;border-radius:50%;border:1px solid currentColor;font-size:0.6rem;'
        'font-weight:700;opacity:0.5;margin-left:5px;flex-shrink:0;cursor:pointer">i</span>'
        if uitleg else ""
    )
    andere = "".join(f" · {p}" for p in other_prices(row))
    regel = (
        f'<div style="display:flex;align-items:center;gap:8px;padding:5px 9px">'
        f'<span style="opacity:0.45;font-size:0.75rem;width:14px;flex-shrink:0">{rank}</span>'
        f'<div style="flex:1;min-width:0;display:flex;align-items:center">'
        f'<div style="min-width:0">{title_html(row, "0.88rem", stacked=True, extra=andere)}</div>{info}</div>'
        f'{koers_blok_html(row, col)}</div>'
    )
    kader = 'border:1px solid rgba(128,128,128,0.18);border-radius:7px;margin-bottom:4px'
    if not uitleg:
        return f'<div style="{kader}">{regel}</div>'
    # <details>: klik op de regel klapt de uitleg open, zonder JavaScript
    return (
        f'<details class="etf-info" style="{kader}"><summary style="list-style:none;cursor:pointer">{regel}</summary>'
        f'<div style="padding:0 10px 7px 31px;font-size:0.78rem;opacity:0.75;line-height:1.4">'
        f"{html.escape(uitleg)}</div></details>"
    )


def render_mover_list(titel: str, part: pd.DataFrame, col: str, leeg: str, alles: bool):
    """Top 3, of met 'alles' de hele lijst als één doorlopende rij kaartjes."""
    st.markdown(f"**{titel}**")
    if part.empty:
        st.caption(leeg)
        return
    rows = [mover_row_html(i + 1, r, col)
            for i, (_, r) in enumerate(part.iterrows())]
    zichtbaar = rows if alles else rows[:MOVERS_TOP]
    stijl = "<style>details.etf-info summary::-webkit-details-marker{display:none}</style>"
    st.markdown(stijl + "".join(zichtbaar), unsafe_allow_html=True)
    if not alles and len(rows) > MOVERS_TOP:
        st.caption(f"Nog {len(rows) - MOVERS_TOP} meer, zet 'Toon alle' aan om ze te zien.")


def _dag_rangwaarde(row: pd.Series):
    """Waarde waarop de dag-lijst sorteert:
    - voorbeurs (nog geen handel vandaag): alleen de voorbeurs;
    - nabeurs: reguliere dag en nabeurs samen (t.o.v. de vorige slotkoers);
    - anders: de gewone dagverandering (crypto: 24 uur)."""
    dag, e, sessie = row.get("%_24u"), row.get("%_ext"), row.get("ext_sessie")
    heeft_dag = dag is not None and pd.notna(dag)
    heeft_ext = isinstance(sessie, str) and e is not None and pd.notna(e)
    if heeft_ext and sessie == "post" and heeft_dag:
        return ((1 + dag / 100) * (1 + e / 100) - 1) * 100
    if heeft_ext and sessie == "pre" and not heeft_dag:
        return e
    return dag if heeft_dag else None


def _mover_blok(data: pd.DataFrame, col: str, periode: str, alles: bool):
    """Stijgers links, dalers rechts, gesorteerd op de gekozen periode."""
    if col == "%_24u":
        data = data.assign(**{"%_dag_rang": data.apply(_dag_rangwaarde, axis=1)})
        col = "%_dag_rang"
    data = data.dropna(subset=[col])
    stijgers = data[data[col] > 0].sort_values(col, ascending=False)
    dalers = data[data[col] < 0].sort_values(col, ascending=True)
    left, right = st.columns(2, gap="medium")
    with left:
        render_mover_list(f"Stijgers ({periode})", stijgers, col,
                          "Geen stijgers in deze periode.", alles)
    with right:
        render_mover_list(f"Dalers ({periode})", dalers, col,
                          "Geen dalers in deze periode.", alles)


def render_movers(ranking: pd.DataFrame, crypto: bool, etfs=None):
    """Hardste stijgers & dalers. Met `etfs` eerst een blok sector-/thema-ETF's,
    daarna de rest; beide volgen dezelfde periodeknop en 'Toon alle'."""
    perioden = MOVER_PERIODES[crypto]
    st.subheader("Hardste stijgers & dalers")
    c1, c2 = st.columns([3, 1], vertical_alignment="center")
    with c1:
        periode = st.radio(
            "Periode", list(perioden), horizontal=True,
            key=f"mover_periode_{'crypto' if crypto else 'aandelen'}",
            label_visibility="collapsed",
        )
    with c2:
        # Een schakelaar i.p.v. een uitklapper: de lijst loopt zo gewoon door,
        # en de stand blijft bewaard bij het automatisch verversen.
        alles = st.toggle("Toon alle", value=True, key="mover_alles")
    col = perioden[periode]
    if col == "%_24u":
        st.caption("Laatste 24 uur." if crypto else
                   "Reguliere handel t.o.v. de vorige slotkoers. Voorbeurs (VS): gesorteerd op de "
                   "voorbeurs. Nabeurs: dag en nabeurs staan apart, gesorteerd op beide samen.")

    if etfs is not None and not etfs.empty:
        st.markdown("##### Sectoren & thema's")
        st.caption("Amerikaanse sector- en thema-ETF's. Klik op een regel met ⓘ voor uitleg.")
        _mover_blok(etfs, col, periode, alles)
        st.markdown("##### Aandelen")
    _mover_blok(ranking, col, periode, alles)


# Ophalen op de achtergrond ("stale-while-revalidate"):
# - De pagina leest altijd de laatst opgehaalde data uit een gedeeld geheugen;
#   dat is direct klaar, dus de pagina wordt niet grijs en loopt niet vast.
# - Is die data ouder dan VERS_SEC, dan start er op de achtergrond één
#   ophaal-taak. Bij de volgende verversing staat de nieuwe data klaar.
# - Alleen de allereerste keer (nog niets in het geheugen) wordt er gewacht.
VERS_SEC = 10
VERGEET_NA_SEC = 15 * 60  # data die zo lang niet gelezen is wordt opgeruimd


@st.cache_resource
def _data_geheugen() -> dict:
    return {"lock": threading.Lock(), "data": {}, "bezig": set()}


def _ophalen_en_bewaren(key: tuple):
    """Haalt de ranking op en zet hem in het gedeelde geheugen."""
    geh = _data_geheugen()
    tickers, gewichten = key
    try:
        ranking, errors = build_ranking(list(tickers), dict(gewichten))
    except Exception as e:  # noqa: BLE001  (oude data blijft staan)
        with geh["lock"]:
            oud = geh["data"].get(key)
            if oud:
                oud["errors"] = [f"Verversen mislukt: {e}"]
        return
    nu = time.time()
    with geh["lock"]:
        oud = geh["data"].get(key, {})
        geh["data"][key] = {"ranking": ranking, "errors": errors, "tijd": nu,
                            "gelezen": oud.get("gelezen", nu)}
        for k in [k for k, v in geh["data"].items() if nu - v["gelezen"] > VERGEET_NA_SEC]:
            del geh["data"][k]


def _achtergrond(key: tuple):
    geh = _data_geheugen()
    ctx = get_script_run_ctx() if get_script_run_ctx else None

    def taak():
        if ctx is not None:
            add_script_run_ctx(threading.current_thread(), ctx)
        try:
            _ophalen_en_bewaren(key)
        finally:
            with geh["lock"]:
                geh["bezig"].discard(key)

    with geh["lock"]:
        if key in geh["bezig"]:
            return  # er loopt al een ophaal-taak voor deze lijst
        geh["bezig"].add(key)
    threading.Thread(target=taak, daemon=True, name="verversen").start()


def _ranking_uit_geheugen(tickers: tuple, gewichten: tuple):
    key = (tickers, gewichten)
    geh = _data_geheugen()
    with geh["lock"]:
        entry = geh["data"].get(key)
    if entry is None:  # eerste keer: wachten tot de data er is
        with st.spinner("Koersen ophalen…"):
            _ophalen_en_bewaren(key)
        with geh["lock"]:
            entry = geh["data"].get(key)
        if entry is None:
            return pd.DataFrame(), ["Ophalen mislukt"], time.time()
    entry["gelezen"] = time.time()
    if time.time() - entry["tijd"] > VERS_SEC:
        _achtergrond(key)
    return entry["ranking"], entry["errors"], entry["tijd"]


def wis_data_geheugen():
    geh = _data_geheugen()
    with geh["lock"]:
        geh["data"].clear()


def laad_ranking(tickers: list, weights: dict, met_etfs: bool):
    """Koersen + berekening voor een lijst tickers, uit het gedeelde geheugen
    (zie hierboven). Met `met_etfs` komen de sector-ETF's mee en worden ze
    apart teruggegeven. Geeft ook het tijdstip van de data terug."""
    alles = tuple(dict.fromkeys(list(tickers) + (SECTOR_TICKERS if met_etfs else [])))
    ranking, errors, tijd = _ranking_uit_geheugen(alles, tuple(sorted(weights.items())))
    etfs = None
    if met_etfs and not ranking.empty:
        is_etf = ranking["ticker"].isin(SECTOR_TICKERS) & ~ranking["ticker"].isin(tickers)
        etfs, ranking = ranking[is_etf], ranking[~is_etf].reset_index(drop=True)
    return ranking, etfs, errors, tijd


def _klok(tijd: float) -> str:
    return pd.Timestamp(tijd, unit="s", tz="UTC").tz_convert("Europe/Amsterdam").strftime("%H:%M:%S")


# --- 4-jaarcyclus ------------------------------------------------------------
# Halving -> top was 526, 548 en 534 dagen (2016, 2020, 2024; de eerste cyclus
# van 2012 met 367 dagen laten we weg). Gemiddeld 536 dagen. Het theoretische
# einde van de bullrun = halving + 536 dagen. Top -> top (1.424 en 1.426 dagen)
# komt voor 2029 op vrijwel hetzelfde uit.
HALVING_NAAR_TOP = 536
HALVINGS = {
    2024: pd.Timestamp("2024-04-20"),
    2028: pd.Timestamp("2028-04-17"),  # SCHATTING op basis van het bloktempo; bijwerken als hij er is
}
KERN_MARGE = (pd.Timedelta(days=30), pd.Timedelta(days=30))       # kernzone rond het einde
AANDACHT_MARGE = (pd.Timedelta(days=180), pd.Timedelta(days=75))  # eerste top kan ~half jaar eerder (2013, 2021)


def cyclus_zones() -> list:
    """De laatste en de aankomende cyclus: theoretisch einde, kern- en aandachtszone."""
    zones = []
    for jaar, halving in sorted(HALVINGS.items()):
        einde = halving + pd.Timedelta(days=HALVING_NAAR_TOP)
        zones.append({
            "halving": halving, "einde": einde,
            "kern_van": einde - KERN_MARGE[0], "kern_tot": einde + KERN_MARGE[1],
            "aandacht_van": einde - AANDACHT_MARGE[0], "aandacht_tot": einde + AANDACHT_MARGE[1],
        })
    return zones


NL_MAANDEN = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


def _nl_datum(d: pd.Timestamp, dag: bool = True) -> str:
    """'5 okt 2029' of 'okt 2029' (los van de taalinstelling van de server)."""
    return (f"{d.day} " if dag else "") + f"{NL_MAANDEN[d.month - 1]} {d.year}"


def _aftelling(van: pd.Timestamp, tot: pd.Timestamp) -> str:
    """'2 jaar, 11 maanden en 12 dagen' (of minder delen als die 0 zijn)."""
    from dateutil.relativedelta import relativedelta
    r = relativedelta(tot.date(), van.date())
    delen = [(r.years, "jaar", "jaar"), (r.months, "maand", "maanden"), (r.days, "dag", "dagen")]
    tekst = [f"{n} {enk if n == 1 else mv}" for n, enk, mv in delen if n]
    if not tekst:
        return "vandaag"
    return tekst[0] if len(tekst) == 1 else ", ".join(tekst[:-1]) + " en " + tekst[-1]


def render_cyclus_kaart():
    """Aftelling naar het theoretische einde van de bullrun, met een balkje
    voor waar we tussen het vorige en het volgende theoretische einde staan."""
    vandaag = pd.Timestamp.now(tz="Europe/Amsterdam").tz_localize(None).normalize()
    zones = cyclus_zones()
    komend = next((z for z in zones if z["aandacht_tot"] >= vandaag), zones[-1])
    vorig = next((z for z in reversed(zones) if z["einde"] < komend["einde"]), None)

    if vandaag < komend["aandacht_van"]:
        fase, kleur = "opbouwfase: plan je exit-strategie, nog geen haast", "#2e9e58"
    elif vandaag < komend["kern_van"]:
        fase, kleur = "aandachtszone: let op een eerste top en bearish divergenties", "#ee8a35"
    elif vandaag <= komend["kern_tot"]:
        fase, kleur = "kernzone: historisch lag hier de top, voer je exit-plan uit", "#d64545"
    else:
        fase, kleur = "na de kernzone: historisch begint hier de bear market", "#d64545"

    if vandaag <= komend["einde"]:
        kop = (f"Nog <b>{_aftelling(vandaag, komend['einde'])}</b> tot het theoretische "
               f"einde van de bullrun (± {_nl_datum(komend['einde'])})")
    else:
        kop = (f"Theoretisch einde van de bullrun was {_aftelling(komend['einde'], vandaag)} "
               f"geleden (± {_nl_datum(komend['einde'])})")

    balk = ""
    if vorig is not None:
        totaal = (komend["einde"] - vorig["einde"]).days
        pct = min(max((vandaag - vorig["einde"]).days / totaal, 0), 1) * 100
        a = (komend["aandacht_van"] - vorig["einde"]).days / totaal * 100
        k = (komend["kern_van"] - vorig["einde"]).days / totaal * 100
        balk = (
            '<div style="position:relative;height:8px;border-radius:4px;margin:8px 0 3px;'
            'background:rgba(128,128,128,0.18);overflow:hidden">'
            f'<div style="position:absolute;left:{a:.1f}%;right:0;top:0;bottom:0;background:rgba(214,69,69,0.18)"></div>'
            f'<div style="position:absolute;left:{k:.1f}%;right:0;top:0;bottom:0;background:rgba(214,69,69,0.35)"></div>'
            f'<div style="position:absolute;left:0;width:{pct:.1f}%;top:0;bottom:0;background:#2a78d6;opacity:0.75"></div>'
            '</div>'
            '<div style="display:flex;justify-content:space-between;font-size:0.68rem;opacity:0.55">'
            f'<span>einde vorige run (± {_nl_datum(vorig["einde"], dag=False)})</span>'
            f'<span>{pct:.0f}% van de cyclus</span>'
            f'<span>± {_nl_datum(komend["einde"], dag=False)}</span></div>'
        )
    st.markdown(
        '<div style="border:1px solid rgba(128,128,128,0.22);border-radius:8px;padding:9px 12px;margin:4px 0 8px">'
        f'<div style="font-size:0.95rem">⏳ {kop}</div>'
        f'<div style="font-size:0.78rem;margin-top:2px"><span style="color:{kleur};font-weight:700">●</span> '
        f'<span style="opacity:0.75">{fase}</span></div>{balk}</div>',
        unsafe_allow_html=True,
    )
    st.caption(
        f"Op basis van de 4-jaarcyclus: halving + {HALVING_NAAR_TOP} dagen (gemiddelde van de "
        "laatste drie cycli). Een richtlijn, geen voorspelling. Halving 2028 is een schatting."
    )


FNG_PERIODES = {"1 jaar": 365, "2 jaar": 730, "4 jaar": 1460, "Alles": None}
RSI_PERIODE = 14


def rsi(closes: pd.Series, n: int = RSI_PERIODE) -> pd.Series:
    """RSI volgens Wilder (zoals TradingView): gemiddelde stijging vs. daling
    over n perioden, met Wilder-smoothing (alpha = 1/n)."""
    delta = closes.diff()
    stijg = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    daal = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + stijg / daal)


def btc_dagdata(df: pd.DataFrame) -> pd.DataFrame:
    """Zet BTC-prijs én RSI in df op dezelfde basis: de dagslotkoersen van Yahoo
    (dag sluit om 00:00 UTC, net als op TradingView). De prijs van CMC is een
    momentopname op een ander tijdstip van de dag; als we die tonen maar de RSI
    op Yahoo-slotkoersen berekenen, lopen prijs en RSI niet precies gelijk.
    De RSI wordt over de volledige 5 jaar berekend, zodat hij aan het begin van
    de grafiek al ingelopen is. Lukt Yahoo niet, dan alles op de CMC-prijs."""
    try:
        yahoo = fetch_daily_closes("BTC-USD").copy()
        yahoo.index = pd.to_datetime(yahoo.index).normalize()
        yahoo = yahoo[~yahoo.index.duplicated(keep="last")]
        prijs = df["datum"].map(yahoo)
        if prijs.notna().mean() > 0.9:
            return df.assign(btc=prijs.fillna(df["btc"]), rsi=df["datum"].map(rsi(yahoo)),
                             bron="Yahoo-slotkoersen")
    except Exception:  # noqa: BLE001
        pass
    return df.assign(rsi=rsi(df.set_index("datum")["btc"]).to_numpy(), bron="CoinMarketCap")


# Weeks-MA's in de BTC-prijsgrafiek: (aantal weken, kleur van de lijn)
BTC_WEEK_MAS = {"ma50w": (50, "#f2a900"), "ma200w": (200, "#2e9e58")}


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def btc_week_mas() -> pd.DataFrame:
    """50w- en 200w-MA van BTC op weekslotkoersen (hele historie), 12 uur bewaard.
    Wordt alleen opgehaald als een van de vinkjes aan staat."""
    weekly = fetch_weekly_max("BTC-USD")
    return pd.DataFrame({k: weekly.rolling(w).mean() for k, (w, _) in BTC_WEEK_MAS.items()})


def met_week_mas(df: pd.DataFrame, kolommen: list) -> pd.DataFrame:
    """Zet de gekozen week-MA's als kolom bij de dagdata. Elke dag krijgt de MA van
    de week waar hij in valt (trapjes, zoals een weeks-MA op een daggrafiek)."""
    mas = btc_week_mas()
    dagen = mas.reindex(df["datum"], method="bfill")  # weeklabel = zondag van die week
    return df.assign(**{k: dagen[k].to_numpy() for k in kolommen})


GRAFIEK_CSS_TELEFOON = """<style>
/* Zo breed mogelijk: de as-getallen rechts steken ~35px buiten het tekengebied uit
   en vallen zo net binnen de rand van het uitklapblok. Zo ver mogelijk naar links. */
.st-key-fng_grafiek { width: calc(100% - 2px) !important; max-width: calc(100% - 2px) !important;
                      margin-left: -18px !important; position: relative; }
/* Schakelaar 'Aflezen' rechtsboven in de prijsgrafiek, boven de hoogste prijs */
.st-key-fng_lock { position: absolute !important; top: 2px; right: 44px; z-index: 5;
                   width: auto !important; }
.st-key-fng_lock label p { font-size: 0.8rem; }
</style>"""
# Uit (standaard): aanraken is voor de pagina, overal vrij scrollen
GRAFIEK_CSS_SCROLLEN = """<style>
.st-key-fng_grafiek .vega-embed, .st-key-fng_grafiek canvas, .st-key-fng_grafiek svg { touch-action: auto; }
</style>"""
# Aan: aanraken is voor de grafiek (tikken/slepen), de pagina scrolt daar niet
GRAFIEK_CSS_AFLEZEN = """<style>
.st-key-fng_grafiek .vega-embed, .st-key-fng_grafiek canvas, .st-key-fng_grafiek svg { touch-action: none; }
</style>"""

# Vega-expressies voor Nederlandse datums (los van de taal van de browser)
_NL_MND = "['jan','feb','mrt','apr','mei','jun','jul','aug','sep','okt','nov','dec']"
# As-labels: '8 mrt' voor tussenliggende dagen, 'mrt' op de 1e, 'jan 2026' bij een nieuw jaar
X_LABEL_EXPR = (
    f"(date(datum.value) == 1 ? '' : date(datum.value) + ' ') + {_NL_MND}[month(datum.value)]"
    " + (month(datum.value) == 0 && date(datum.value) == 1 ? ' ' + year(datum.value) : '')"
)
DATUM_EXPR = f"date(datum.datum) + ' ' + {_NL_MND}[month(datum.datum)] + ' ' + year(datum.datum)"


def _y_domein(reeks: pd.Series, marge: float = 3, lo: float = 0, hi: float = 100) -> list:
    """y-as die meeschaalt met wat er te zien is (binnen 0–100)."""
    r = reeks.dropna()
    if r.empty:
        return [lo, hi]
    a, b = max(lo, float(r.min()) - marge), min(hi, float(r.max()) + marge)
    return [a, b] if b > a else [lo, hi]


def render_fng_grafiek():
    """BTC-prijs, CMC Fear & Greed en RSI op dagbasis, onder elkaar met een
    gedeelde datum-as. Twee weergaven (schakelaar bovenaan, standaard telefoon):
    - telefoon: periode kiezen met een schuifbalk met twee uiteinden, y-assen
      schalen mee met wat je ziet; tikken/slepen kiest een dag, het punt blijft
      staan, de waarden staan bij elk paneel;
    - pc: periodeknoppen, zoomen/schuiven met de muis, tooltip bij de muis.
    Draait als eigen fragment: alleen de grafiek ververst bij een klik."""
    import altair as alt  # wordt met Streamlit meegeleverd

    try:
        df = fetch_crypto_fear_greed_historie()
    except Exception as e:  # noqa: BLE001
        st.warning(f"Fear & Greed-geschiedenis niet opgehaald: {e}")
        return
    if df.empty:
        st.info("Geen data.")
        return
    # Prijs en RSI op dezelfde slotkoersen; RSI over de hele historie berekenen,
    # anders loopt hij bij elk venster opnieuw in.
    df = btc_dagdata(df)
    prijsbron = df["bron"].iloc[0]
    data_van, data_tot = df["datum"].min(), df["datum"].max()
    zones = cyclus_zones()

    k1, k2 = st.columns(2)
    with k1:
        pc = st.toggle("🖥️ Pc-weergave", key="fng_pc",
                       help="Uit = telefoon (aanraken en schuifbalk). "
                            "Aan = pc (zoomen en schuiven met de muis).")
    with k2:
        toon_cyclus = st.checkbox("Theoretisch einde bullrun", key="fng_cyclus",
                                  help="Kernzone (donker) en aandachtszone (licht) van de "
                                       "vorige en de aankomende cyclus.")
    m1, m2 = st.columns(2)
    with m1:
        toon_ma50 = st.checkbox(":orange[50w MA]", key="fng_ma50", value=False,
                                help="50-weeks voortschrijdend gemiddelde (weekslotkoersen).")
    with m2:
        toon_ma200 = st.checkbox(":green[200w MA]", key="fng_ma200", value=False,
                                 help="200-weeks voortschrijdend gemiddelde (weekslotkoersen).")
    ma_kolommen = [k for k, aan in (("ma50w", toon_ma50), ("ma200w", toon_ma200)) if aan]
    if ma_kolommen:
        try:
            df = met_week_mas(df, ma_kolommen)
        except Exception as e:  # noqa: BLE001
            st.caption(f"Week-MA's niet opgehaald: {e}")
            ma_kolommen = []

    as_tot = data_tot
    if toon_cyclus:
        as_tot = max(data_tot, max(z["aandacht_tot"] for z in zones) + pd.Timedelta(days=150))

    # --- welk stuk van de tijd is te zien -----------------------------------
    if pc:
        keuze = st.radio("Periode", list(FNG_PERIODES), index=0, horizontal=True,
                         key="fng_periode", label_visibility="collapsed")
        dagen = FNG_PERIODES[keuze]
        zicht = df[df["datum"] >= data_tot - pd.Timedelta(days=dagen)] if dagen else df
        x_van, x_tot = zicht["datum"].min(), as_tot
    else:
        laagste = max(data_van, data_tot - pd.DateOffset(years=4)).date()
        standaard = (max(data_van, data_tot - pd.DateOffset(years=1)).date(), data_tot.date())
        van, tot = st.slider(
            "Periode", min_value=laagste, max_value=as_tot.date(), value=standaard,
            step=timedelta(days=1), format="DD-MM-YYYY", key=f"fng_venster_{toon_cyclus}",
            help="Sleep de twee uiteinden om precies te kiezen welke periode je ziet.",
        )
        x_van, x_tot = pd.Timestamp(van), pd.Timestamp(tot)
        if x_tot <= x_van:
            x_tot = x_van + pd.Timedelta(days=1)
        zicht = df[(df["datum"] >= x_van) & (df["datum"] <= x_tot)]
    if zicht.empty:
        zicht = df.tail(1)
    # 'laatste' = meest recente dag in beeld: die waarden staan bij de panelen
    # zolang er (op de telefoon) nog geen dag gekozen is, zoals bij TradingView.
    zicht = zicht.assign(laatste=zicht["datum"] == zicht["datum"].max())

    aflezen = (not pc) and bool(st.session_state.get("fng_aflezen", False))

    # --- selecties -------------------------------------------------------------
    if pc:
        # Muis: punt volgt de muis, weg bij verlaten; zoomen/schuiven met de muis.
        hover = alt.selection_point(name="hover", nearest=True, fields=["datum"], empty=False,
                                    on="pointerover", clear="pointerout")
        zoom = alt.selection_interval(name="zoom", bind="scales", encodings=["x"])
        params = [hover]
        gekozen = {"param": "hover", "empty": False}
    else:
        # Telefoon heeft twee standen (schakelaar 'Aflezen' rechtsboven in de grafiek):
        # - uit (standaard): de grafiek reageert niet op aanraken, je scrolt overal vrij;
        # - aan: tikken en slepen kiest een dag, de pagina scrolt dan niet in de grafiek.
        #   Bij slepen rekenen we de dag uit via de x-positie (een gewone 'nearest'-
        #   selectie blijft bij touch hangen op het beginpunt). Na loslaten blijft het
        #   punt staan; opnieuw aanraken begint opnieuw.
        zoom = None
        if aflezen:
            hover = alt.selection_point(name="hover", nearest=True, fields=["datum"], empty=False,
                                        on="mousemove, touchstart", clear="mouseout")
            sleep = alt.selection_interval(name="sleep", encodings=["x"], clear="touchstart",
                                           on="[touchstart, touchend] > touchmove",
                                           translate=False, zoom=False,
                                           mark=alt.BrushConfig(fillOpacity=0, strokeOpacity=0))
            params = [hover, sleep]
            vinger = "data('sleep_store')[0].values[0][1]"  # datum onder de vinger
            # de dag waarin de vinger valt: datum <= vinger < datum + 1 dag
            gekozen = {"or": [
                {"and": ["length(data('sleep_store')) > 0",
                         f"+{vinger} - +datum.datum >= 0 && +{vinger} - +datum.datum < 86400000"]},
                {"and": ["length(data('sleep_store')) == 0", {"param": "hover", "empty": False}]},
            ]}
        else:
            params, gekozen = [], "false"

    def bij_keuze(aan, uit):
        return alt.value(uit, condition={"test": gekozen, "value": aan})

    x = alt.X("datum:T", title=None,
              axis=alt.Axis(grid=False, labelExpr=X_LABEL_EXPR, labelOverlap=True),
              scale=alt.Scale(domain=[x_van.isoformat(), x_tot.isoformat()]))
    basis = alt.Chart(zicht).encode(x=x)
    tooltip = [alt.Tooltip("datum:T", title="Datum", format="%d-%m-%Y"),
               alt.Tooltip("btc:Q", title="BTC ($)", format=",.0f"),
               alt.Tooltip("fng:Q", title="Fear & Greed", format=".0f"),
               alt.Tooltip("rsi:Q", title=f"RSI ({RSI_PERIODE})", format=".0f")]
    tooltip += [alt.Tooltip(f"{k}:Q", title=f"{BTC_WEEK_MAS[k][0]}w MA ($)", format=",.0f")
                for k in ma_kolommen]

    def hoverlagen(y_veld, *extra):
        # Alle selecties op deze ene (onzichtbare) laag per paneel: Altair verdubbelt
        # ze anders over de lagen heen ("Duplicate signal name").
        punten = basis.mark_point(opacity=0, size=60).encode(
            y=y_veld, **({"tooltip": tooltip} if pc else {})).add_params(*params, *extra)
        lijn = basis.mark_rule(color="#888", strokeDash=[3, 3]).encode(opacity=bij_keuze(0.8, 0))
        stip = basis.mark_circle(size=45).encode(y=y_veld, opacity=bij_keuze(1, 0))
        return [punten, lijn, stip]

    geen_keuze = ("length(data('hover_store')) == 0 && length(data('sleep_store')) == 0"
                  if (not pc and aflezen) else "true")

    def waarde_label(expr: str, kleur: str):
        """Telefoon: linksboven in het paneel de waarde van de gekozen dag, of van
        de laatste dag zolang er niets gekozen is. Dient meteen als paneelnaam."""
        if pc:
            return []
        stijl = dict(align="left", baseline="top", fontSize=12, fontWeight="bold",
                     color=kleur, dx=4, dy=4)
        plek = dict(x=alt.value(0), y=alt.value(0), text="t:N")
        return [
            basis.transform_calculate(t=expr).transform_filter(gekozen)
                 .mark_text(**stijl).encode(**plek),
            basis.transform_calculate(t=expr).transform_filter(f"{geen_keuze} && datum.laatste")
                 .mark_text(**stijl).encode(**plek),
        ]

    zone_lagen = []
    if toon_cyclus:
        zdf = pd.DataFrame(zones)
        zone_lagen = [
            alt.Chart(zdf).mark_rect(color="#d64545", opacity=0.07, clip=True).encode(
                x="aandacht_van:T", x2="aandacht_tot:T"),
            alt.Chart(zdf).mark_rect(color="#d64545", opacity=0.16, clip=True).encode(
                x="kern_van:T", x2="kern_tot:T"),
            alt.Chart(zdf).mark_rule(color="#d64545", strokeDash=[5, 3], opacity=0.8, clip=True).encode(
                x="einde:T"),
        ]

    # Telefoon: y-as-labels strak tegen de grafiek: geen streepjes en aslijn, 3px afstand
    # (was ~17px). Zo blijft er meer breedte over voor de grafiek zelf.
    y_as = {} if pc else dict(ticks=False, domain=False, labelPadding=3, labelFontSize=11)

    # --- prijs -------------------------------------------------------------------
    in_beeld = zicht[["btc", *ma_kolommen]]
    lo, hi = float(in_beeld.min().min()), float(in_beeld.max().max())
    btc_schaal = alt.Scale(type="log", domain=[lo * 0.95, hi * 1.05], nice=False)
    y_btc = alt.Y("btc:Q", title="BTC ($)" if pc else None, scale=btc_schaal,
                  axis=alt.Axis(orient="right", format="$~s", tickCount=5, **y_as))
    label = []
    if toon_cyclus:
        label = [alt.Chart(pd.DataFrame(zones)).mark_text(
            color="#d64545", fontSize=11, fontWeight="bold", baseline="top", align="right",
            dx=-5, clip=True,
        ).encode(x="einde:T", y=alt.value(4 if pc else 22),  # telefoon: onder de waarden
                 text=alt.value("theoretisch einde bullrun"))]
    prijs = alt.layer(
        *zone_lagen, *label,
        *[basis.mark_line(color=BTC_WEEK_MAS[k][1], strokeWidth=1.4, clip=True)
               .encode(y=alt.Y(f"{k}:Q", scale=btc_schaal)) for k in ma_kolommen],
        basis.mark_line(color="#2a78d6", strokeWidth=1.6, clip=True).encode(y=y_btc),
        *hoverlagen(y_btc, *([zoom] if zoom else [])),
        *waarde_label(f"{DATUM_EXPR} + '   BTC $' + format(datum.btc, ',.0f')", "#2a78d6"),
    ).properties(height=240)

    # --- Fear & Greed --------------------------------------------------------------
    # Banden en hulplijnen krijgen hetzelfde y-domein, anders rekt hun data
    # (0–100) de as weer op en schaalt hij niet mee.
    fng_dom = [0, 100] if pc else _y_domein(zicht["fng"])
    fng_banden = alt.Chart(pd.DataFrame(
        [{"van": a, "tot": b, "kleur": k} for a, b, _, k in CMC_ZONES]
    )).mark_rect(opacity=0.10, clip=True).encode(
        y=alt.Y("van:Q", scale=alt.Scale(domain=fng_dom, nice=False)), y2="tot:Q",
        color=alt.Color("kleur:N", scale=None, legend=None))
    y_fng = alt.Y("fng:Q", title="Fear & Greed" if pc else None,
                  scale=alt.Scale(domain=fng_dom, nice=False),
                  axis=alt.Axis(orient="right", tickCount=5, **y_as,
                                **({} if pc else {"labelExpr": "datum.value + '%'"})))
    index = alt.layer(
        fng_banden, *zone_lagen,
        basis.mark_line(color="#eb6834", strokeWidth=1.4, clip=True).encode(y=y_fng),
        *hoverlagen(y_fng),
        *waarde_label("'Fear & Greed ' + format(datum.fng, '.0f') + '%'", "#eb6834"),
    ).properties(height=130)

    # --- RSI: lichte banden boven 70 (overbought) en onder 30 (oversold) ----------
    rsi_dom = [0, 100] if pc else _y_domein(zicht["rsi"])
    rsi_schaal = alt.Scale(domain=rsi_dom, nice=False)
    rsi_banden = alt.Chart(pd.DataFrame([
        {"van": 70, "tot": 100, "kleur": "#2e9e58"}, {"van": 0, "tot": 30, "kleur": "#d64545"},
    ])).mark_rect(opacity=0.08, clip=True).encode(
        y=alt.Y("van:Q", scale=rsi_schaal), y2="tot:Q",
        color=alt.Color("kleur:N", scale=None, legend=None))
    rsi_lijnen = alt.Chart(pd.DataFrame({"y": [30, 50, 70]})).mark_rule(
        strokeDash=[4, 3], color="#888", opacity=0.6, clip=True).encode(
        y=alt.Y("y:Q", scale=rsi_schaal))
    y_rsi = alt.Y("rsi:Q", title=f"RSI ({RSI_PERIODE})" if pc else None,
                  scale=alt.Scale(domain=rsi_dom, nice=False),
                  axis=alt.Axis(orient="right", tickCount=5, **y_as))
    rsi_paneel = alt.layer(
        rsi_banden, *zone_lagen, rsi_lijnen,
        basis.mark_line(color="#6250d6", strokeWidth=1.4, clip=True).encode(y=y_rsi),
        *hoverlagen(y_rsi),
        *waarde_label(f"'RSI ({RSI_PERIODE}) ' + (isValid(datum.rsi) ? format(datum.rsi, '.0f') : '–')",
                      "#6250d6"),
    ).properties(height=110)

    grafiek = alt.vconcat(prijs, index, rsi_paneel, spacing=8).resolve_scale(x="shared")
    if pc:
        st.altair_chart(grafiek, use_container_width=True)
        uitleg = "Scrollen = zoomen, slepen = schuiven, dubbelklik = terug."
    else:
        # Geen zwevende tooltip op de telefoon: die hoort bij het punt waar je vinger
        # begon en klopt tijdens het slepen niet. De waarden staan bij de panelen.
        spec = grafiek.configure_mark(tooltip=False).to_dict()
        st.markdown(GRAFIEK_CSS_TELEFOON + (GRAFIEK_CSS_AFLEZEN if aflezen else GRAFIEK_CSS_SCROLLEN),
                    unsafe_allow_html=True)
        with st.container(key="fng_grafiek"):
            with st.container(key="fng_lock"):
                st.toggle("👆 Aflezen", key="fng_aflezen",
                          help="Aan: tik of sleep in de grafiek om een dag af te lezen. "
                               "Uit: vrij scrollen over de grafiek.")
            st.vega_lite_chart(spec, use_container_width=True)
        uitleg = ("Zet 'Aflezen' aan en tik of sleep in de grafiek om een dag te kiezen; het "
                  "punt blijft staan. Uit = vrij scrollen. De y-assen schalen mee met de periode.")
    st.caption(
        f"{uitleg} Fear & Greed: dagwaarden van CoinMarketCap ({data_van:%d-%m-%Y} t/m "
        f"{data_tot:%d-%m-%Y}). BTC-prijs en RSI: {prijsbron}. "
        f"RSI({RSI_PERIODE}) op dagslotkoersen, Wilder-methode (zoals TradingView)."
    )

# ---------------------------------------------------------------------------
# AANDELEN: CNN Fear & Greed naast koersen (S&P 500, VWRL, CNDX, ...)
# ---------------------------------------------------------------------------

# Vaste vinkjes: (ticker, naam). CNDX.AS = iShares Nasdaq 100 op Euronext Amsterdam.
MARKT_VINKJES = [("^GSPC", "S&P 500"), ("VWRL.AS", "VWRL"), ("CNDX.AS", "CNDX (Nasdaq 100)")]
MARKT_KLEUREN = ["#2a78d6", "#2e9e58", "#6250d6", "#d6a12a", "#d64545", "#1aa3a3",
                 "#a0522d", "#c2185b", "#555555", "#7cb342"]
MARKT_PERIODES = {"6 mnd": 182, "1 jaar": 365, "2 jaar": 730, "5 jaar": 1826}
CNN_FNG_START = "2020-07-15"  # CNN geeft ongeveer vanaf medio 2020 dagwaarden


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def fetch_stock_fear_greed_historie() -> pd.DataFrame:
    """Dagwaarden van de CNN Fear & Greed (aandelen). Kolommen: datum, fng.
    Zelfde onofficiële endpoint als de meter; met een startdatum erachter geeft
    CNN een langere reeks. Lukt dat niet, dan zonder datum (ongeveer 1 jaar)."""
    fouten = []
    for url in (f"{CNN_FNG_URL}/{CNN_FNG_START}", CNN_FNG_URL):
        try:
            resp = requests.get(url, headers=CNN_HEADERS, timeout=15)
            resp.raise_for_status()
            punten = resp.json()["fear_and_greed_historical"]["data"]
            df = pd.DataFrame({
                "datum": [pd.Timestamp(float(p["x"]), unit="ms").normalize() for p in punten],
                "fng": [float(p["y"]) for p in punten],
            })
            if not df.empty:
                return (df.dropna().sort_values("datum")
                          .drop_duplicates("datum", keep="last").reset_index(drop=True))
        except Exception as e:  # noqa: BLE001
            fouten.append(str(e))
    raise ValueError("CNN niet bereikbaar (" + "; ".join(fouten) + ")")


def _markt_naam(ticker: str) -> str:
    vast = dict(MARKT_VINKJES)
    if ticker in vast:
        return vast[ticker]
    try:
        return NAMES.get(ticker) or fetch_meta(ticker)["naam"] or ticker
    except Exception:  # noqa: BLE001
        return ticker


def render_markt_fng_grafiek(kandidaten: list):
    """Koersen (start periode = 100) met de CNN Fear & Greed eronder, gedeelde
    datum-as. Vinkjes voor S&P 500, VWRL en CNDX, plus vrij te kiezen extra's.
    Haalt pas iets op als 'Grafiek laden' aan staat: een dichtgeklapte expander
    voert zijn inhoud in Streamlit namelijk wél uit."""
    import altair as alt  # wordt met Streamlit meegeleverd

    if not st.toggle("Grafiek laden", key="mfng_aan",
                     help="Staat uit zodat de pagina snel blijft. Data wordt 6 uur (F&G) "
                          "en 15 minuten (koersen) bewaard."):
        st.caption("Zet 'Grafiek laden' aan om de grafiek te tonen.")
        return

    # --- wat staat er in de grafiek --------------------------------------------
    kolommen = st.columns(len(MARKT_VINKJES) + 1)
    gekozen = []
    for kol, (t, naam) in zip(kolommen, MARKT_VINKJES):
        with kol:
            if st.checkbox(naam, value=True, key=f"mfng_{t}"):
                gekozen.append(t)
    with kolommen[-1]:
        toon_fng = st.checkbox("Fear & Greed", value=True, key="mfng_fng")
    vast = {t for t, _ in MARKT_VINKJES}
    opties = [t for t in dict.fromkeys(SECTOR_TICKERS + list(kandidaten)) if t not in vast]
    extra = st.multiselect("Meer toevoegen", opties, key="mfng_extra",
                           format_func=lambda t: f"{_markt_naam(t)} ({t})",
                           placeholder="Kies uit je lijst of sector-ETF's")
    los = st.text_input("Andere ticker(s)", key="mfng_los", placeholder="bv. ASML.AS, SXRV.DE",
                        help="Yahoo-tickers, gescheiden door komma's of spaties.")
    gekozen += extra + [t for t in re.split(r"[,\s]+", los.upper()) if t and t not in gekozen + extra]
    periode = st.radio("Periode", list(MARKT_PERIODES), index=1, horizontal=True,
                       key="mfng_periode", label_visibility="collapsed")

    if not gekozen and not toon_fng:
        st.info("Vink minstens één lijn aan.")
        return

    # --- data ------------------------------------------------------------------
    eind = pd.Timestamp.now().normalize()
    begin = eind - pd.Timedelta(days=MARKT_PERIODES[periode])
    rijen, mislukt = [], []
    with st.spinner("Koersen ophalen…"):
        resultaten = parallel(_veilige_closes, gekozen) if gekozen else []
    for t, closes in zip(gekozen, resultaten):
        if closes is None or closes.empty:
            mislukt.append(t)
            continue
        c = closes.copy()
        c.index = pd.to_datetime(c.index).normalize()
        c = c[c.index >= begin]
        if c.empty:
            mislukt.append(t)
            continue
        rijen.append(pd.DataFrame({"datum": c.index, "koers": c.to_numpy(),
                                   "index": (c / c.iloc[0] * 100).to_numpy(),
                                   "naam": _markt_naam(t), "ticker": t}))
    if mislukt:
        st.caption("Geen koersdata voor: " + ", ".join(mislukt))
    prijzen = pd.concat(rijen, ignore_index=True) if rijen else pd.DataFrame()

    fng = pd.DataFrame()
    if toon_fng:
        try:
            fng = fetch_stock_fear_greed_historie()
            fng = fng[fng["datum"] >= begin]
        except Exception as e:  # noqa: BLE001
            st.warning(f"Fear & Greed-geschiedenis niet opgehaald: {e}")
    if prijzen.empty and fng.empty:
        st.info("Geen data om te tonen.")
        return

    # --- grafiek ---------------------------------------------------------------
    x = alt.X("datum:T", title=None, scale=alt.Scale(domain=[begin.isoformat(), eind.isoformat()]),
              axis=alt.Axis(grid=False, labelExpr=X_LABEL_EXPR, labelOverlap=True))
    hover = alt.selection_point(name="mhover", nearest=True, fields=["datum"], empty=False,
                                on="pointerover", clear="pointerout")
    panelen = []
    hover_gezet = False

    if not prijzen.empty:
        namen = list(dict.fromkeys(prijzen["naam"]))
        kleur = alt.Color("naam:N", title=None, sort=namen,
                          scale=alt.Scale(domain=namen, range=MARKT_KLEUREN[:len(namen)]),
                          legend=alt.Legend(orient="top", direction="horizontal", columns=3))
        basis = alt.Chart(prijzen).encode(x=x)
        y = alt.Y("index:Q", title="Start periode = 100", scale=alt.Scale(zero=False),
                  axis=alt.Axis(orient="right", tickCount=5))
        tooltip = [alt.Tooltip("datum:T", title="Datum", format="%d-%m-%Y"),
                   alt.Tooltip("naam:N", title="Naam"),
                   alt.Tooltip("koers:Q", title="Koers", format=",.2f"),
                   alt.Tooltip("index:Q", title="Sinds start (=100)", format=".1f")]
        panelen.append(alt.layer(
            alt.Chart(pd.DataFrame({"y": [100]})).mark_rule(strokeDash=[4, 3], color="#888",
                                                             opacity=0.6).encode(y="y:Q"),
            basis.mark_line(strokeWidth=1.6, clip=True).encode(y=y, color=kleur),
            basis.mark_point(opacity=0, size=60).encode(y=y, tooltip=tooltip).add_params(hover),
            basis.mark_rule(color="#888", strokeDash=[3, 3]).encode(
                opacity=alt.condition(hover, alt.value(0.8), alt.value(0))),
            basis.mark_circle(size=40).encode(y=y, color=kleur,
                                              opacity=alt.condition(hover, alt.value(1), alt.value(0))),
        ).properties(height=260))
        hover_gezet = True

    if not fng.empty:
        fbasis = alt.Chart(fng).encode(x=x)
        schaal = alt.Scale(domain=[0, 100], nice=False)
        y_f = alt.Y("fng:Q", title="Fear & Greed (CNN)", scale=schaal,
                    axis=alt.Axis(orient="right", values=[0, 25, 45, 55, 75, 100]))
        banden = alt.Chart(pd.DataFrame(
            [{"van": a, "tot": b, "kleur": k} for a, b, _, k in ZONES]
        )).mark_rect(opacity=0.10).encode(
            y=alt.Y("van:Q", scale=schaal), y2="tot:Q", color=alt.Color("kleur:N", scale=None, legend=None))
        ftip = [alt.Tooltip("datum:T", title="Datum", format="%d-%m-%Y"),
                alt.Tooltip("fng:Q", title="Fear & Greed", format=".0f")]
        lagen = [banden, fbasis.mark_line(color="#eb6834", strokeWidth=1.4, clip=True).encode(y=y_f)]
        if hover_gezet:  # zelfde verticale lijn als in de koersgrafiek
            lagen += [fbasis.mark_point(opacity=0, size=60).encode(y=y_f, tooltip=ftip),
                      fbasis.mark_rule(color="#888", strokeDash=[3, 3]).encode(
                          opacity=alt.condition(hover, alt.value(0.8), alt.value(0))),
                      fbasis.mark_circle(size=40, color="#eb6834").encode(
                          y=y_f, opacity=alt.condition(hover, alt.value(1), alt.value(0)))]
        else:
            lagen += [fbasis.mark_point(opacity=0, size=60).encode(y=y_f, tooltip=ftip)]
        panelen.append(alt.layer(*lagen).properties(height=150))

    grafiek = alt.vconcat(*panelen, spacing=8).resolve_scale(x="shared")
    st.altair_chart(grafiek, use_container_width=True)
    st.caption(
        "Koersen: Yahoo-dagslotkoersen, per lijn op 100 gezet aan het begin van de periode, "
        "zodat je ze kunt vergelijken (ook al noteren ze in andere valuta). De echte koers staat "
        "in de tooltip. Fear & Greed: CNN (onofficieel endpoint), zones 25/45/55/75."
    )


def _veilige_closes(ticker: str):
    try:
        return fetch_daily_closes(ticker)
    except Exception:  # noqa: BLE001
        return None

# ---------------------------------------------------------------------------
# PAGINA
# ---------------------------------------------------------------------------

SOORTEN = {
    "aandelen": dict(crypto=False, titel="Aandelen & ETF's", fetch=lambda: fetch_stock_fear_greed(),
                     gauge="Aandelen Fear & Greed", fout="CNN niet bereikbaar"),
    "crypto": dict(crypto=True, titel="Crypto", fetch=lambda: fetch_crypto_fear_greed(),
                   gauge="Crypto Fear & Greed", fout="Niet opgehaald"),
}

def parse_tickers(text: str) -> list:
    """Eén ticker per regel (komma's mogen ook), hoofdletters, zonder dubbele."""
    return list(dict.fromkeys(
        t.strip().upper() for t in text.replace(",", "\n").splitlines() if t.strip()
    ))


with st.sidebar:
    st.header("Tickers")
    port_text = st.text_area(
        "Mijn portefeuille", "\n".join(DEFAULT_TICKERS), height=190, key="port_tickers",
        help="Wat je nu bezit. Eén ticker per regel; crypto in yfinance-formaat, bv. BTC-USD.",
    )
    wl_text = st.text_area(
        "Watchlist (extra)", "\n".join(DEFAULT_WATCHLIST), height=160, key="wl_tickers",
        placeholder="bv.\nNVDA\nASML.AS\nLINK-USD",
        help="Tickers die je volgt maar niet bezit.",
    )
    portefeuille = parse_tickers(port_text)
    extra_ingevuld = parse_tickers(wl_text)
    dubbel = [t for t in extra_ingevuld if t in portefeuille]
    extra = [t for t in extra_ingevuld if t not in portefeuille]
    st.caption(
        "Je portefeuille staat automatisch ook in de watchlist, dus die hoef je "
        "daar niet nog eens in te vullen. Aandelen en crypto worden automatisch herkend."
    )
    if dubbel:
        st.caption(f"Al in je portefeuille, dus overgeslagen: {', '.join(dubbel)}")
    wallet = bitvavo_wallet()
    bitvavo_tickers = [p["ticker"] for p in wallet["posities"]] if wallet and "posities" in wallet else []
    if wallet and "fout" in wallet:
        st.warning(f"Bitvavo niet bereikbaar, 'Mijn crypto' komt uit het tekstveld: {wallet['fout']}")
    elif wallet is not None:
        st.caption(f"🔗 'Mijn crypto' komt automatisch uit je Bitvavo-wallet ({len(bitvavo_tickers)} munten). "
                   "De crypto in het veld hierboven telt daar niet mee.")

    weights = dict(DEFAULT_WEIGHTS)  # MA-gewichten (de ranglijst is weg; nodig voor de koersdata)
    st.subheader("Verversen")
    auto = st.toggle("Automatisch verversen", value=True)
    interval = st.select_slider(
        "Koersen en stijgers/dalers: elke … seconden", options=[15, 30, 60], value=15,
        disabled=not auto,
    )
    if st.button("Nu verversen"):
        st.cache_data.clear()
        wis_data_geheugen()

watchlist = portefeuille + extra
alle_tickers = list(dict.fromkeys(watchlist + bitvavo_tickers))
with st.spinner("Tickers indelen…"):
    vooraf_ophalen(fetch_meta, alle_tickers)
    indeling = {t: ("crypto" if is_crypto(t) else "aandelen") for t in alle_tickers}
    indeling.update({t: "crypto" for t in bitvavo_tickers})  # van Bitvavo = altijd crypto


def per_soort(tickers: list) -> dict:
    return {k: [t for t in tickers if indeling[t] == k] for k in SOORTEN}


port_per_soort = per_soort(portefeuille)
if bitvavo_tickers:
    port_per_soort["crypto"] = bitvavo_tickers  # 'Mijn crypto' = wat er echt op Bitvavo staat
in_bezit = tuple(dict.fromkeys(portefeuille + bitvavo_tickers))
wl_per_soort = per_soort(watchlist)

# Drie tabbladen. De portefeuille is per soort gesplitst; de watchlist
# krijgt een eigen, kleinere schakelaar voor aandelen/crypto.
WEERGAVEN = {
    "port_aandelen": ("Mijn aandelen & ETF's", lambda: len(port_per_soort["aandelen"])),
    "port_crypto": ("Mijn crypto", lambda: len(port_per_soort["crypto"])),
    "watchlist": ("Watchlist", lambda: len(watchlist)),
}

st.title("Watchlist Ranker")

st.markdown(
    """<style>
    .st-key-weergave button { min-height: 3rem; font-weight: 600; }
    .st-key-weergave button p { font-size: 1.05rem; }
    @keyframes lampje-puls {
        0%   { box-shadow: 0 0 0 0 currentColor; }
        70%  { box-shadow: 0 0 0 5px transparent; }
        100% { box-shadow: 0 0 0 0 transparent; }
    }
    .lampje-puls { animation: lampje-puls 2s ease-out infinite; }
    /* Tijdens het verversen niet grijs maken: de oude data blijft gewoon
       zichtbaar en bruikbaar tot de nieuwe er staat. */
    [data-stale="true"], .stale-element, .element-container.stale-element {
        opacity: 1 !important; transition: none !important; filter: none !important;
    }
    </style>""",
    unsafe_allow_html=True,
)


def schakelaar(key: str, opties: dict, default: str):
    """Segmented control over de volle breedte (met terugval voor oudere Streamlit)."""
    kwargs = dict(
        label=key, options=list(opties), default=default, required=True, key=key,
        label_visibility="collapsed", format_func=lambda k: opties[k],
    )
    try:
        keuze = st.segmented_control(**kwargs, width="stretch")
    except TypeError:
        keuze = st.segmented_control(**kwargs)
    return keuze or default


weergave = schakelaar(
    "weergave", {k: f"{titel}  ({n()})" for k, (titel, n) in WEERGAVEN.items()}, "port_aandelen"
)
if weergave == "watchlist":
    modus = "watchlist"
    soort = schakelaar(
        "wl_soort",
        {k: f"{SOORTEN[k]['titel']}  ({len(wl_per_soort[k])})" for k in SOORTEN},
        "aandelen",
    )
    lijst = wl_per_soort[soort]
else:
    modus = "portefeuille"
    soort = "aandelen" if weergave == "port_aandelen" else "crypto"
    lijst = port_per_soort[soort]


def render_gauge(fetch_fn, title: str, fout_prefix: str):
    """Fear & Greed-gauge, met de zone-indeling van de bron; bij een fout 'n.v.t.'."""
    try:
        fng = fetch_fn()
        waarde = fng["waarde"]
        zones = FNG_ZONES.get(fng.get("zones", "standaard"), ZONES)
        if fng.get("bron") and fng["bron"] != "CNN":
            title = f"{title} ({fng['bron']})"
        # zone volgens de bron zelf ("Extreme fear", "greed", ...), anders op basis van de waarde
        kleuren = {n.lower(): (n, c) for _, _, n, c in zones}
        naam, kleur = kleuren.get(
            str(fng.get("classificatie", "")).strip().lower(),
            next(((n, c) for lo, hi, n, c in zones if waarde < hi), zones[-1][2:]),
        )
        st.markdown(
            gauge_svg(waarde, title, zones=zones, ticks=_ticks(zones), sublabel=naam,
                      sublabel_color=FNG_TEKSTKLEUREN.get(naam, kleur)),
            unsafe_allow_html=True,
        )
    except Exception as e:  # noqa: BLE001
        st.markdown(gauge_svg(None, title, ticks=_ticks(ZONES)), unsafe_allow_html=True)
        st.caption(f"{fout_prefix}: {e}")


MAANDEN = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


def _maand(ts) -> str:
    return f"{MAANDEN[ts.month - 1]} {ts.year}"


def _pct_nl(v: float, dec: int = 0) -> str:
    return f"{v:+.{dec}f}%".replace(".", ",")


def render_thermometer(soort: str, ranking: pd.DataFrame):
    """Waarderingsmeter: afstand tot de 200w-MA, ingedeeld in vaste zones (zie THERMO)."""
    cfg = THERMO[soort]
    ticker = cfg["ticker"]
    titel = f"{NAMES.get(ticker, ticker)} t.o.v. 200w-MA"
    lo_m, hi_m = cfg["min"], cfg["max"]

    def pos(pct):  # % boven MA -> positie 0-100 op de meter
        return (max(lo_m, min(hi_m, pct)) - lo_m) / (hi_m - lo_m) * 100

    grenzen = [lo_m] + [tot for tot, _ in cfg["zones"]]
    grenzen[-1] = hi_m
    zones = [
        (pos(grenzen[i]), pos(grenzen[i + 1]), naam, ZONE_KLEUREN.get(naam, "#999"))
        for i, (_, naam) in enumerate(cfg["zones"])
    ]
    ticks = [(pos(g), f"{g:+d}%".replace("+0%", "0%")) for g in grenzen]

    live = ranking.loc[ranking["ticker"] == ticker, "prijs"]
    try:
        t = thermometer(ticker, float(live.iloc[0]) if not live.empty else None)
    except Exception as e:  # noqa: BLE001
        st.markdown(gauge_svg(None, titel, zones, ticks=ticks), unsafe_allow_html=True)
        st.caption(f"Niet berekend: {e}")
        return

    naam, onder, boven = thermo_zone(t["afstand"], cfg)
    st.markdown(
        gauge_svg(pos(t["afstand"]), titel, zones, label=_pct_nl(t["afstand"]), ticks=ticks,
                  sublabel=naam,
                  sublabel_color=ZONE_TEKSTKLEUREN.get(naam, ZONE_KLEUREN.get(naam, "currentColor"))),
        unsafe_allow_html=True,
    )
    # Koers en 200w-MA per valuta. Elke valuta heeft een eigen handelspaar
    # (BTC-EUR / BTC-USD), zodat de MA echt in die valuta berekend is.
    koersen, mas = [], []
    for cur, tk in cfg["valuta"].items():
        if tk == ticker:
            tc = t
        else:
            live_c = ranking.loc[ranking["ticker"] == ticker, f"prijs_{cur.lower()}"]
            live_c = float(live_c.iloc[0]) if not live_c.empty and pd.notna(live_c.iloc[0]) else None
            try:
                tc = thermometer(tk, live_c)
            except Exception:  # noqa: BLE001
                continue
        koersen.append(format_price(tc["prijs"], cur))
        mas.append(format_price(tc["ma"], cur))
    if koersen:
        # Als HTML i.p.v. st.caption: Streamlit leest twee $-tekens in een
        # bijschrift als een formule (ander lettertype/kleur). &#36; = $.
        regels = [f"Koers {' / '.join(koersen)}", f"200w-MA {' / '.join(mas)}"]
        st.markdown(
            '<div style="text-align:center;font-size:0.85rem;opacity:0.6;line-height:1.5;'
            'font-variant-numeric:tabular-nums">'
            + "<br>".join(html.escape(r).replace("$", "&#36;") for r in regels)
            + "</div>",
            unsafe_allow_html=True,
        )


RASTER = ('<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));'
          'column-gap:10px">{}</div>')


WALLET_PERIODES = [("24u", "%_24u"), ("7d", "%_7d"), ("30d", "%_30d")]


def wallet_rij_html(rang: int, p: dict, rij, kolom: str, totaal: float, euro: bool = False) -> str:
    """Eén positie in de stijl van de stijgers/dalers: naam met lampje links (munt, aantal en
    aandeel klein eronder), rechts de waarde en de winst/verlies in euro en procent."""
    waarde = p.get("waarde")
    deel = f"{waarde / totaal * 100:.1f}%".replace(".", ",") if waarde and totaal else ""
    sub2 = ""
    if euro:
        naam_html = '<span style="font-weight:650;font-size:0.88rem">Euro</span>'
        sub = "saldo" + (f" · {deel}" if deel else "")
    else:
        naam = html.escape(str(rij["naam"]) if rij is not None else p["munt"])
        lampje = lampje_html(rij) if rij is not None else ""
        naam_html = (f'<span style="display:inline-flex;align-items:center;gap:6px;min-width:0">{lampje}'
                     f'<span style="font-weight:650;font-size:0.88rem;white-space:nowrap;overflow:hidden;'
                     f'text-overflow:ellipsis">{naam}</span></span>')
        if p.get("koers"):
            usd = rij.get("prijs_usd") if rij is not None else None
            som = (f'{_aantal_kort(p["aantal"])} × {format_price(p["koers"], "EUR")}'
                   + (f' <span style="opacity:0.6">({format_price(float(usd), "USD")})</span>'
                      if _getal(usd) else ""))
        else:
            som = f'{_aantal_kort(p["aantal"])} {html.escape(p["munt"])} · geen euro-koers'
        delen = [html.escape(p["munt"])]
        if p.get("gestaked"):
            delen.append(f"{_aantal_kort(p['gestaked'])} gestaked")
        if deel:
            delen.append(deel)
        sub = som
        sub2 = " · ".join(delen)

    rechts = f'{format_price(waarde, "EUR") if waarde is not None else "geen koers"}'
    v = rij[kolom] if rij is not None and kolom in rij else None
    if waarde is not None and _getal(v):
        effect = waarde - waarde / (1 + v / 100)  # wat deze positie in de periode deed, in euro
        kleur = "#2e9e58" if effect >= 0 else "#d64545"
        onder = (f'<span style="color:{kleur};font-weight:600">{"+" if effect >= 0 else "−"}'
                 f'{format_price(abs(effect), "EUR")}&nbsp;&nbsp;{_procent(v)}</span>')
    else:
        onder = '<span style="opacity:0.4">–</span>' if not euro else ""
    return (
        '<div style="border:1px solid rgba(128,128,128,0.18);border-radius:7px;margin-bottom:4px">'
        '<div style="display:flex;align-items:center;gap:8px;padding:5px 9px">'
        f'<span style="opacity:0.45;font-size:0.75rem;width:14px;flex-shrink:0">{rang}</span>'
        f'<div style="flex:1;min-width:0;display:flex;flex-direction:column;line-height:1.25">{naam_html}'
        f'<span style="font-size:0.74rem;opacity:0.7;white-space:nowrap;overflow:hidden;'
        f'text-overflow:ellipsis;font-variant-numeric:tabular-nums">{sub}</span>'
        + (f'<span style="font-size:0.68rem;opacity:0.5;white-space:nowrap;overflow:hidden;'
           f'text-overflow:ellipsis">{sub2}</span>' if sub2 else "")
        + '</div><div style="text-align:right;flex-shrink:0;line-height:1.15">'
        f'<div style="font-weight:750;font-size:0.98rem;font-variant-numeric:tabular-nums;white-space:nowrap">'
        f'{rechts}</div><div style="font-size:0.74rem;white-space:nowrap;margin-top:2px;'
        f'font-variant-numeric:tabular-nums">{onder}</div></div></div></div>'
    )


def render_wallet(ranking: pd.DataFrame, wallet: dict):
    """Totale waarde van de Bitvavo-wallet en wat je huidige munten de afgelopen
    24 uur, 7 en 30 dagen deden (in euro en procent)."""
    posities = wallet["posities"]
    crypto = sum(p["waarde"] or 0 for p in posities)
    totaal = crypto + wallet["euro"]
    pct = ranking.set_index("ticker") if not ranking.empty else pd.DataFrame()
    chips, ontbreekt = [], set()
    for label, kolom in WALLET_PERIODES:
        verschil = basis = 0.0
        for p in posities:
            v = pct.at[p["ticker"], kolom] if p["ticker"] in pct.index else None
            if p["waarde"] is None or v is None or pd.isna(v):
                ontbreekt.add(p["munt"])
                continue
            toen = p["waarde"] / (1 + v / 100)  # wat deze munten toen waard waren
            verschil += p["waarde"] - toen
            basis += toen
        if basis:
            kleur = "#2e9e58" if verschil >= 0 else "#d64545"
            chips.append(
                f'<div style="flex:1;min-width:90px"><div style="font-size:0.72rem;opacity:0.6">{label}</div>'
                f'<div style="color:{kleur};font-weight:700;font-variant-numeric:tabular-nums">'
                f'{_procent(verschil / basis * 100)}</div>'
                f'<div style="color:{kleur};font-size:0.8rem;font-variant-numeric:tabular-nums">'
                f'{"+" if verschil >= 0 else "−"}{format_price(abs(verschil), "EUR")}</div></div>')
    st.markdown(
        '<div style="border:1px solid rgba(128,128,128,0.22);border-radius:10px;padding:10px 14px;margin:4px 0 10px">'
        '<div style="font-size:0.8rem;opacity:0.65">🔗 Mijn Bitvavo-wallet</div>'
        f'<div style="font-size:1.6rem;font-weight:800;font-variant-numeric:tabular-nums">'
        f'{format_price(totaal, "EUR")}</div>'
        f'<div style="font-size:0.8rem;opacity:0.65;font-variant-numeric:tabular-nums">'
        f'crypto {format_price(crypto, "EUR")} · euro {format_price(wallet["euro"], "EUR")}</div>'
        f'<div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:8px">{"".join(chips)}</div></div>',
        unsafe_allow_html=True,
    )
    with st.expander(f"Alle posities ({len(posities)}), gesorteerd op waarde"):
        periode = st.radio("Periode", [l for l, _ in WALLET_PERIODES], horizontal=True,
                           key="wallet_periode", label_visibility="collapsed")
        kolom = dict(WALLET_PERIODES)[periode]
        rijen = [wallet_rij_html(i + 1, p, pct.loc[p["ticker"]] if p["ticker"] in pct.index else None,
                                 kolom, totaal) for i, p in enumerate(posities)]
        if wallet["euro"]:
            rijen.append(wallet_rij_html(len(posities) + 1, {"munt": "EUR", "waarde": wallet["euro"]},
                                         None, kolom, totaal, euro=True))
        st.markdown("".join(rijen), unsafe_allow_html=True)
        st.caption("Rechts: waarde van de positie, en daaronder wat die positie in deze periode aan je "
                   "wallet toevoegde of kostte. Aantallen inclusief openstaande orders en vaste staking.")
    st.caption(
        "Verandering van de munten die je nu hebt: wat ze 24 uur, 7 en 30 dagen geleden waard waren "
        "tegenover nu. Aankopen en verkopen in die periode tellen niet mee. Waarde tegen Bitvavo-koersen."
        + (f" Niet in elke periode meegeteld (geen koersverloop bij Yahoo): {', '.join(sorted(ontbreekt))}. "
           "Ontbreekt een munt steeds, voeg dan de juiste Yahoo-ticker toe in BITVAVO_YAHOO."
           if ontbreekt else "")
        + (f" Geen euro-koers op Bitvavo, dus niet in de totale waarde: {', '.join(wallet['geen_koers'])}."
           if wallet.get("geen_koers") else "")
        + (f" ⚠ Vaste staking niet opgehaald, dus niet in het totaal: {wallet['staking_fout']}"
           if wallet.get("staking_fout") else "")
    )


# ---------------------------------------------------------------------------
# MIJN AANDELEN: aantallen (zelf ingevuld) en de waarde van de portefeuille
# ---------------------------------------------------------------------------

@st.cache_resource
def _aantallen_geheugen() -> dict:
    """Aantallen die je in de app aanpast. Blijven bewaard zolang de app draait
    (ook na herladen); na een herstart gelden weer de DEFAULT_AANTALLEN."""
    return {"lock": threading.Lock(), "aantallen": dict(DEFAULT_AANTALLEN)}


def mijn_aantallen() -> dict:
    geh = _aantallen_geheugen()
    with geh["lock"]:
        return dict(geh["aantallen"])


def _zet_aantal(ticker: str):
    geh = _aantallen_geheugen()
    with geh["lock"]:
        geh["aantallen"][ticker] = st.session_state[f"aantal_{ticker}"]


def render_aantallen_editor(tickers: list):
    """Uitklapper met per aandeel een getalveld (met − en +). Staat buiten het
    automatisch verversen, zodat de pagina niet ververst terwijl je typt."""
    aantallen = mijn_aantallen()
    with st.expander("✏️ Aantallen aanpassen"):
        st.caption("Aantal stukken per positie. Typ een getal of gebruik − en +.")
        kolommen = st.columns(2)
        for i, t in enumerate(tickers):
            with kolommen[i % 2]:
                st.number_input(
                    f"{fetch_meta(t)['naam']} ({t})", min_value=0, step=1,
                    value=int(aantallen.get(t, 0)), key=f"aantal_{t}",
                    on_change=_zet_aantal, args=(t,),
                )
        nu = mijn_aantallen()
        regel = ", ".join(f'"{t}": {int(nu.get(t, 0))}' for t in tickers if nu.get(t))
        st.caption("Wijzigingen blijven bewaard tot de app herstart. Blijvend opslaan: vervang "
                   "DEFAULT_AANTALLEN in app.py door deze regel.")
        st.code("DEFAULT_AANTALLEN = {" + regel + "}", language="python")
        if st.button("Terug naar de aantallen uit de code"):
            geh = _aantallen_geheugen()
            with geh["lock"]:
                geh["aantallen"] = dict(DEFAULT_AANTALLEN)
            for t in tickers:
                st.session_state.pop(f"aantal_{t}", None)
            st.rerun()


def aandelen_posities(ranking: pd.DataFrame) -> list:
    """Per positie met een aantal: waarde in euro op de reguliere koers, en (als de
    voor- of nabeurs loopt) de waarde op die koers. Gesorteerd op waarde."""
    aantallen = mijn_aantallen()
    uit = []
    for _, r in ranking.iterrows():
        n = aantallen.get(r["ticker"], 0)
        eur = r.get("prijs_eur")
        if not n or not _getal(eur):
            continue
        regulier = n * float(eur)
        live, sessie = regulier, None
        if isinstance(r.get("ext_sessie"), str) and _getal(r.get("ext_prijs")) and r["prijs"]:
            live = regulier * float(r["ext_prijs"]) / float(r["prijs"])
            sessie = r["ext_sessie"]
        uit.append({"ticker": r["ticker"], "munt": r["ticker"], "aantal": n, "rij": r,
                    "regulier": regulier, "waarde": live, "sessie": sessie})
    uit.sort(key=lambda p: p["waarde"], reverse=True)
    return uit


def _verandering(p: dict, kolom: str):
    """(verschil in euro, waarde aan het begin) voor één positie, of None.
    Dag: reguliere dagbeweging plus de voor-/nabeurs erbovenop. In de voorbeurs is er
    nog geen dagbeweging: dan telt alleen de voorbeurs t.o.v. de vorige slotkoers.
    Geen handel vandaag (beurs dicht): geen verandering."""
    r = p["rij"]
    v = r.get(kolom)
    if kolom == "%_24u" and not _getal(v):
        if r.get("dag_actueel") is False:
            return p["waarde"] - p["regulier"], p["regulier"]  # alleen voorbeurs (of 0)
        return None
    if not _getal(v):
        return None
    toen = p["regulier"] / (1 + v / 100)
    return p["waarde"] - toen, toen


def _bedrag_html(x: float) -> str:
    kleur = "#2e9e58" if x >= 0 else "#d64545"
    return (f'<span style="color:{kleur};font-weight:600">{"+" if x >= 0 else "−"}'
            f'{format_price(abs(x), "EUR")}</span>')


def _sessie_label(sessie: str) -> str:
    label, kleur, icoon = SESSIE_STIJL[sessie]
    return f'<span style="color:{kleur};font-weight:800;font-size:0.92em">{icoon} {label}</span>'


def aandeel_rij_html(rang: int, p: dict, kolom: str, totaal: float) -> str:
    """Eén positie: naam met lampje, aantal en aandeel klein eronder; rechts de waarde en
    wat de positie in de periode deed. Tijdens voor-/nabeurs een extra regel daarvoor."""
    r = p["rij"]
    deel = f"{p['waarde'] / totaal * 100:.1f}%".replace(".", ",") if totaal else ""
    naam_html = (f'<span style="display:inline-flex;align-items:center;gap:6px;min-width:0">{lampje_html(r)}'
                 f'<span style="font-weight:650;font-size:0.88rem;white-space:nowrap;overflow:hidden;'
                 f'text-overflow:ellipsis">{html.escape(str(r["naam"]))}</span></span>')
    # prijs per stuk in de handelsvaluta (zoals DEGIRO); tijdens voor-/nabeurs die koers met label
    if p["sessie"] and _getal(r.get("ext_prijs")):
        prijs = f'{hoofdprijs(r, "ext_prijs")} {_sessie_label(p["sessie"])}'
    elif r.get("markt") == "dicht":
        prijs = f'{hoofdprijs(r)} <span style="opacity:0.6">slot</span>'
    else:
        prijs = hoofdprijs(r)
    sub = " · ".join(x for x in (
        f'<span style="opacity:0.7">{html.escape(p["ticker"])}</span>',
        f'{_aantal_nl(p["aantal"])} × {prijs}',
        f'<span style="opacity:0.7">{deel}</span>' if deel else "") if x)
    regel = '<div style="font-size:0.74rem;white-space:nowrap;margin-top:2px;font-variant-numeric:tabular-nums">'
    onder = []
    if kolom == "%_24u":
        dag = r.get("%_24u")
        if _getal(dag):
            effect = p["regulier"] - p["regulier"] / (1 + dag / 100)
            onder.append(f"{regel}{_bedrag_html(effect)}&nbsp;&nbsp;"
                         f'<span style="color:{"#2e9e58" if dag >= 0 else "#d64545"}">{_procent(dag)}</span></div>')
        if p["sessie"]:
            e = r.get("%_ext")
            onder.append(f"{regel}{_sessie_label(p['sessie'])}&nbsp;{_bedrag_html(p['waarde'] - p['regulier'])}"
                         + (f'&nbsp;&nbsp;<span style="color:{"#2e9e58" if e >= 0 else "#d64545"}">{_procent(e)}</span>'
                            if _getal(e) else "") + "</div>")
        if not onder:
            onder.append(f'{regel}<span style="opacity:0.45">beurs dicht</span></div>')
    else:
        ver = _verandering(p, kolom)
        if ver:
            verschil, toen = ver
            pct = verschil / toen * 100 if toen else 0
            onder.append(f"{regel}{_bedrag_html(verschil)}&nbsp;&nbsp;"
                         f'<span style="color:{"#2e9e58" if pct >= 0 else "#d64545"}">{_procent(pct)}</span></div>')
        else:
            onder.append(f'{regel}<span style="opacity:0.4">–</span></div>')
    return (
        '<div style="border:1px solid rgba(128,128,128,0.18);border-radius:7px;margin-bottom:4px">'
        '<div style="display:flex;align-items:center;gap:8px;padding:5px 9px">'
        f'<span style="opacity:0.45;font-size:0.75rem;width:14px;flex-shrink:0">{rang}</span>'
        f'<div style="flex:1;min-width:0;display:flex;flex-direction:column;line-height:1.2">{naam_html}'
        f'<span style="font-size:0.74rem;color:inherit;white-space:nowrap;overflow:hidden;'
        f'text-overflow:ellipsis;font-variant-numeric:tabular-nums"><span style="opacity:0.85">{sub}</span></span></div>'
        '<div style="text-align:right;flex-shrink:0;line-height:1.15">'
        f'<div style="font-weight:750;font-size:0.98rem;font-variant-numeric:tabular-nums;white-space:nowrap">'
        f'{format_price(p["waarde"], "EUR")}</div>{"".join(onder)}</div></div></div>'
    )


AANDELEN_PERIODES = [("Dag", "%_24u"), ("7d", "%_7d"), ("30d", "%_30d")]


def render_aandelen_overzicht(ranking: pd.DataFrame):
    """Totale waarde van je aandelen en ETF's (aantal × koers), zoals het
    Bitvavo-blok bij crypto. Loopt de voor- of nabeurs, dan beweegt de waarde
    mee en staat er een oranje/blauw lampje met hoeveel posities dat betreft."""
    posities = aandelen_posities(ranking)
    if not posities:
        st.info("Nog geen aantallen ingevuld. Vul ze in onder '✏️ Aantallen aanpassen'.")
        return
    totaal = sum(p["waarde"] for p in posities)
    regulier = sum(p["regulier"] for p in posities)
    ext = [p for p in posities if p["sessie"]]

    chips = []
    for label, kolom in AANDELEN_PERIODES:
        delen = [v for v in (_verandering(p, kolom) for p in posities) if v]
        verschil = sum(v[0] for v in delen)
        basis = sum(v[1] for v in delen)
        if kolom == "%_24u" and not any(_getal(p["rij"].get("%_24u")) or p["sessie"] for p in posities):
            inhoud = '<div style="opacity:0.5;font-size:0.85rem">beurs dicht</div>'
        elif basis:
            kleur = "#2e9e58" if verschil >= 0 else "#d64545"
            inhoud = (f'<div style="color:{kleur};font-weight:700;font-variant-numeric:tabular-nums">'
                      f'{_procent(verschil / basis * 100)}</div>'
                      f'<div style="color:{kleur};font-size:0.8rem;font-variant-numeric:tabular-nums">'
                      f'{"+" if verschil >= 0 else "−"}{format_price(abs(verschil), "EUR")}</div>')
        else:
            inhoud = '<div style="opacity:0.5">–</div>'
        chips.append(f'<div style="flex:1;min-width:90px"><div style="font-size:0.72rem;opacity:0.6">'
                     f'{label}</div>{inhoud}</div>')

    ext_html = ""
    if ext:
        sessie = ext[0]["sessie"]
        naam = "voorbeurs" if sessie == "pre" else "nabeurs"
        lampje = lampje_html(pd.Series({"markt": sessie}))
        ext_html = (
            f'<div style="display:flex;align-items:center;gap:7px;font-size:0.8rem;margin-top:4px;'
            f'font-variant-numeric:tabular-nums">{lampje}<span>{_sessie_label(sessie)} '
            f'<span style="opacity:0.75">deels {naam}: {len(ext)} van {len(posities)} posities, '
            f'</span>{_bedrag_html(totaal - regulier)}<span style="opacity:0.75"> t.o.v. de slotkoers '
            f'({format_price(regulier, "EUR")})</span></span></div>'
        )
    st.markdown(
        '<div style="border:1px solid rgba(128,128,128,0.22);border-radius:10px;padding:10px 14px;margin:4px 0 10px">'
        '<div style="font-size:0.8rem;opacity:0.65">💼 Mijn aandelen &amp; ETF\'s</div>'
        f'<div style="font-size:1.6rem;font-weight:800;font-variant-numeric:tabular-nums">'
        f'{format_price(totaal, "EUR")}</div>'
        f'<div style="font-size:0.8rem;opacity:0.65">{len(posities)} posities</div>{ext_html}'
        f'<div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:8px">{"".join(chips)}</div></div>',
        unsafe_allow_html=True,
    )
    with st.expander(f"Alle posities ({len(posities)}), gesorteerd op waarde"):
        periode = st.radio("Periode", [l for l, _ in AANDELEN_PERIODES], horizontal=True,
                           key="aandelen_periode", label_visibility="collapsed")
        kolom = dict(AANDELEN_PERIODES)[periode]
        st.markdown("".join(aandeel_rij_html(i + 1, p, kolom, totaal) for i, p in enumerate(posities)),
                    unsafe_allow_html=True)
    st.caption(
        "Waarde = aantal × koers in euro (dollarkoersen omgerekend met de actuele wisselkoers). "
        "Dag = t.o.v. de vorige slotkoers; tijdens voor- of nabeurs (alleen VS) beweegt de waarde mee "
        "met die koers, ook al kun je er bij je broker meestal niet op handelen. 7d en 30d: wat je "
        "huidige posities toen waard waren tegenover nu. Vrij geld bij je broker telt niet mee."
    )


def render_live_boven(tickers: list, weights: dict, soort: str, modus: str):
    """Snel deel, bovenaan: meldingen en de twee graadmeters."""
    cfg = SOORTEN[soort]
    crypto = cfg["crypto"]
    if not tickers:
        waar = "je portefeuille" if modus == "portefeuille" else "je watchlist"
        st.info(f"Er staan geen {cfg['titel'].lower()} in {waar}. Voeg tickers toe in de zijbalk.")
        return

    ranking, etfs, errors, tijd = laad_ranking(tickers, weights, modus == "watchlist" and not crypto)
    st.caption(f"Koersen van {_klok(tijd)}")

    if RATE_LIMIT["geraakt"]:
        st.error(
            f"Yahoo Finance weigert tijdelijk verzoeken ('Too Many Requests', sinds "
            f"{RATE_LIMIT['tijd']:%H:%M}). Dit gaat meestal binnen 15–60 minuten vanzelf over. "
            "Zet zolang automatisch verversen uit en druk niet steeds op 'Nu verversen'."
        )
    if errors:
        st.warning("Niet verwerkt:\n\n" + "\n\n".join(errors))

    if ranking.empty:
        st.error(
            "Geen koersdata opgehaald. Controleer de tickers, of Yahoo Finance "
            "geblokkeerd wordt door je netwerk (bijv. een bedrijfsproxy)."
        )
        render_gauge(cfg["fetch"], cfg["gauge"], cfg["fout"])
        return

    if modus == "portefeuille" and crypto:
        wallet = bitvavo_wallet()
        if wallet and "posities" in wallet:
            render_wallet(ranking, wallet)
    if modus == "portefeuille" and not crypto:
        render_aandelen_overzicht(ranking)

    # Bovenaan: de twee graadmeters naast elkaar
    g1, g2 = st.columns(2, gap="large")
    with g1:
        render_gauge(cfg["fetch"], cfg["gauge"], cfg["fout"])
    with g2:
        render_thermometer(soort, ranking)


def render_live_onder(tickers: list, weights: dict, soort: str, modus: str, in_bezit: tuple):
    """Snel deel, onder de grafieken: de stijgers en dalers.
    De koersen komen uit hetzelfde gedeelde geheugen als render_live_boven."""
    crypto = SOORTEN[soort]["crypto"]
    if not tickers:
        return
    ranking, etfs, _, _ = laad_ranking(tickers, weights, modus == "watchlist" and not crypto)
    if ranking.empty:
        return

    st.divider()
    render_movers(ranking, crypto, etfs)



MOMENTUM_MAANDEN = 1


def momentum_rij(ticker: str) -> dict:
    """Rendement over de afgelopen MOMENTUM_MAANDEN maanden op dagslotkoersen.
    Gebruikt dezelfde (gecachete) dagdata als de ranglijst: geen extra verzoeken."""
    closes = fetch_daily_closes(ticker)
    laatste = closes.index[-1]
    ref = _at_or_before(closes, laatste - pd.DateOffset(months=MOMENTUM_MAANDEN))
    return {"Naam": fetch_meta(ticker)["naam"], "Ticker": ticker,
            "pct": _pct(float(closes.iloc[-1]), ref), "Slotkoers van": laatste}


# ---------------------------------------------------------------------------
# FUNDAMENTELE ANALYSE (alleen losse aandelen, geen ETF's)
# ---------------------------------------------------------------------------
# Aannames reverse DCF: pas hier aan
DCF_RENDEMENT = 0.09   # gewenst jaarrendement (disconteringsvoet)
DCF_JAREN = 10         # jaren met de ingeprijsde groei
DCF_EINDGROEI = 0.025  # groei daarna, voor altijd
# Waarde: elke maand een meetpunt over deze periode; 'normaal' = de mediaan
WAARDE_HISTORIE_JAREN = 3
# Jaarcijfers zijn pas een paar maanden na het boekjaar bekend: zolang wacht de code
RAPPORT_VERTRAGING_MND = 3
KWARTAAL_VERTRAGING_MND = 2  # kwartaalcijfers komen sneller
# Werkelijke groei: gemiddelde over (maximaal) zoveel recente kwartalen, elk t.o.v. een jaar eerder
KWARTALEN_GEMIDDELD = 4
# Minimaal aantal maanden met winst om 'normaal' te tonen
MIN_MAANDEN_VERGELIJKING = 12
# Verhoudingen die tegen de eigen historie worden gezet
VERHOUDINGEN = {"ev_ebit": ("EV/EBIT", "de bedrijfswinst"), "kw": ("P/E", "de winst"),
                "p_fcf": ("P/FCF", "de vrije kasstroom"), "p_b": ("P/B", "de boekwaarde")}
# Reverse DCF: zoveel procentpunt verwacht boven (onder) ingeprijsd geeft 100 (0); gelijk = 50
GROEI_BEREIK = 0.25

# --- Eindscore: gewicht per blok (wordt herschaald als een blok ontbreekt) ------------
SCORE_GEWICHTEN = {"waarde": 0.30, "kwaliteit": 0.20, "groei": 0.20, "stabiliteit": 0.20,
                   "veiligheid": 0.10}

# --- Waarde: gewicht per ratio binnen het blok ---------------------------------------
# P/B alleen bij banken en verzekeraars; vervangt dan P/E, EV/EBIT en P/FCF samen.
WAARDE_GEWICHTEN = {"peg": 0.35, "fpe": 0.1625, "kw": 0.1625, "ev_ebit": 0.1625,
                    "p_fcf": 0.1625, "p_b": 0.4875}
PEG_SCHAAL = (0.3, 2.0)  # Forward PEG: (100 punten, 0 punten), lineair ertussen
FPE_SCHAAL = (10, 50)    # Forward P/E: (100 punten, 0 punten), lineair ertussen

# --- Groei: gewicht per onderdeel binnen het blok ------------------------------------
GROEI_GEWICHTEN = {"omzet_verwacht": 0.25, "omzet_werkelijk": 0.25, "eps_verwacht": 0.15,
                   "eps_werkelijk": 0.15, "dcf": 0.20}
OMZETGROEI_TOP = 0.40  # omzetgroei: 0% = 0 punten, dit of hoger = 100
EPSGROEI_TOP = 0.50    # EPS-groei: 0% = 0 punten, dit of hoger = 100

# --- Kwaliteit: gewicht per onderdeel binnen het blok --------------------------------
KWALITEIT_GEWICHTEN = {"margeniveau": 0.30, "piotroski": 0.175, "mohanram": 0.175,
                       "roic": 0.175, "margetrend": 0.175}
# Margeniveau: per marge (0 punten, 100 punten), lineair ertussen; score = gemiddelde
MARGE_SCHAAL = {"bruto": (0.20, 0.75), "operationeel": (0.0, 0.65), "netto": (0.0, 0.55)}
ROIC_TOP = 0.20  # ROIC: 0% = 0 punten, dit of hoger = 100

# --- Stabiliteit -----------------------------------------------------------------------
# Winst nu ÷ gemiddelde winst. Tot STABIEL_TOT× = 100, vanaf PIEK_VANAF× = 0
STABIEL_TOT, PIEK_VANAF = 1.2, 2.5
# Verwachten analisten dat een hoge winst aanhoudt, dan wordt de piekmeting verzacht:
# winstgroei volgend jaar ≥ 0% geeft deze maximale verzachting, −20% of slechter geen.
MAX_VERZACHTING = 0.5
# Schommeling nettomarge (standaardafwijking): tot 2 procentpunt = 100, vanaf 15 = 0
MARGE_RUSTIG, MARGE_WILD = 0.02, 0.15
# Mohanram G-score: vaste drempels (het origineel vergelijkt met de bedrijfstak)
G_DREMPELS = {"roa": 0.06, "cfo_roa": 0.06, "roa_spreiding": 0.03,
              "groei_spreiding": 0.10, "rd": 0.02, "capex": 0.03}


def _maak_naief(index) -> pd.DatetimeIndex:
    idx = pd.to_datetime(index)
    return idx.tz_localize(None) if idx.tz is not None else idx


@st.cache_data(ttl=24 * 3600, max_entries=200, show_spinner=False)
def fetch_jaarcijfers(ticker: str) -> dict:
    """Jaarcijfers (resultaat, balans, kasstroom), wat basisinfo en slotkoersen
    zonder dividendcorrectie (zodat oude koersen echt de koers van toen zijn).
    24 uur bewaard: jaarcijfers veranderen maar een paar keer per jaar."""
    t = yf.Ticker(ticker)
    try:
        info = t.info or {}
        stukken = {"resultaat": t.income_stmt, "balans": t.balance_sheet, "kasstroom": t.cashflow}
        # vaste startdatum i.p.v. period="6y": oudere yfinance-versies kennen alleen 5y/10y
        start = (pd.Timestamp.now() - pd.DateOffset(years=6)).strftime("%Y-%m-%d")
        koers = t.history(start=start, interval="1d", auto_adjust=False)
    except YFRateLimitError:
        _markeer_rate_limit()
        raise  # niet cachen
    for k, df in stukken.items():
        if df is None or df.empty:
            raise ValueError("geen jaarcijfers bij Yahoo")
        df = df.copy()
        df.columns = _maak_naief(df.columns)
        stukken[k] = df[sorted(df.columns)]  # oud -> nieuw
    if koers.empty:
        raise ValueError("geen koersdata")
    # Kwartaalcijfers voor de winst over de laatste 12 maanden (TTM). Niet verplicht.
    kwartaal = {}
    for k, naam in (("resultaat", "quarterly_income_stmt"), ("balans", "quarterly_balance_sheet"),
                    ("kasstroom", "quarterly_cashflow")):
        try:
            df = getattr(t, naam)
            if isinstance(df, pd.DataFrame) and not df.empty:
                df = df.copy()
                df.columns = _maak_naief(df.columns)
                kwartaal[k] = df[sorted(df.columns)]
        except YFRateLimitError:
            _markeer_rate_limit()
            raise
        except Exception:  # noqa: BLE001
            pass
    analisten = {}
    for naam in ("revenue_estimate", "earnings_estimate", "earnings_history"):
        try:
            df = getattr(t, naam)
            if isinstance(df, pd.DataFrame) and not df.empty:
                analisten[naam] = df
        except YFRateLimitError:
            _markeer_rate_limit()
            raise
        except Exception:  # noqa: BLE001
            pass
    slot = koers["Close"].dropna()
    slot.index = _maak_naief(slot.index)
    return {
        **stukken, "slot": slot, "analisten": analisten, "kwartaal": kwartaal,
        "info": {k: info.get(k) for k in ("sector", "industry", "financialCurrency",
                                           "currency", "marketCap", "sharesOutstanding", "forwardPE",
                                           "trailingPE", "freeCashflow")},
    }


def _regel(df: pd.DataFrame, *namen) -> pd.Series:
    """De regel onder de eerste naam die bestaat; lege plekken worden aangevuld uit de
    volgende namen (Yahoo gebruikt niet altijd dezelfde naam, ook niet per kwartaal)."""
    uit = None
    for n in namen:
        if df is not None and n in df.index:
            r = pd.to_numeric(df.loc[n], errors="coerce")
            uit = r if uit is None else uit.combine_first(r)
    return uit if uit is not None else pd.Series(dtype=float)


def _vrije_kasstroom(kas: pd.DataFrame) -> pd.Series:
    """Free Cash Flow, of anders operationele kasstroom + investeringen (die zijn negatief)."""
    fcf = _regel(kas, "Free Cash Flow")
    berekend = _regel(kas, "Operating Cash Flow") + _regel(kas, "Capital Expenditure")
    return fcf.combine_first(berekend) if not berekend.empty else fcf


def _w(reeks: pd.Series, datum):
    """Waarde op een jaareinde, of None."""
    v = reeks.get(datum) if not reeks.empty else None
    return None if v is None or pd.isna(v) else float(v)


def _deel(a, b):
    return a / b if a is not None and b not in (None, 0) else None


def _fx_reeks(van: str, naar: str):
    """Dagelijkse wisselkoers (1 van = x naar) of None als die er niet is."""
    if van == naar:
        return pd.Series(dtype=float)  # leeg = koers 1
    for paar, omkeren in ((f"{van}{naar}=X", False), (f"{naar}{van}=X", True)):
        try:
            s = fetch_daily_closes(paar)
            return 1 / s if omkeren else s
        except Exception:  # noqa: BLE001
            continue
    return None


def _fx_op(reeks: pd.Series, datum) -> float:
    if reeks.empty:
        return 1.0
    v = _at_or_before(reeks, datum)
    return v if v is not None else float(reeks.iloc[0])  # ouder dan de reeks: eerste koers


def _cagr(reeks: pd.Series):
    """Gemiddelde jaarlijkse groei van eerste naar laatste jaar (alleen bij positieve waarden)."""
    r = reeks.dropna()
    if len(r) < 2 or r.iloc[0] <= 0 or r.iloc[-1] <= 0:
        return None
    jaren = (r.index[-1] - r.index[0]).days / 365.25
    return (r.iloc[-1] / r.iloc[0]) ** (1 / jaren) - 1 if jaren > 0.5 else None


def dcf_waarde(fcf: float, groei: float) -> float:
    r, gt = DCF_RENDEMENT, DCF_EINDGROEI
    waarde, kas = 0.0, fcf
    for jaar in range(1, DCF_JAREN + 1):
        kas *= 1 + groei
        waarde += kas / (1 + r) ** jaar
    return waarde + kas * (1 + gt) / (r - gt) / (1 + r) ** DCF_JAREN


def ingeprijsde_groei(fcf: float, marktwaarde: float):
    """Reverse DCF: welke jaarlijkse groei maakt de DCF-waarde gelijk aan de
    marktwaarde? Geeft (groei, teken): teken is '>' of '<' als het buiten -50..100% valt."""
    if fcf is None or marktwaarde is None or fcf <= 0 or marktwaarde <= 0:
        return None, ""
    lo, hi = -0.5, 1.0
    if dcf_waarde(fcf, hi) < marktwaarde:
        return hi, ">"
    if dcf_waarde(fcf, lo) > marktwaarde:
        return lo, "<"
    for _ in range(60):  # halveren: de waarde stijgt met de groei
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if dcf_waarde(fcf, mid) < marktwaarde else (lo, mid)
    return (lo + hi) / 2, ""


PIOTROSKI_TESTS = ["Winst", "Kasstroom", "Rendement stijgt", "Kas > winst", "Schuld lager",
                   "Liquiditeit beter", "Geen uitgifte", "Marge stijgt", "Efficiënter"]


def piotroski(res, bal, kas, nu, vorig) -> list:
    """Piotroski F-score: per test True/False, of None als de data ontbreekt."""
    ni, cfo = _regel(res, "Net Income", "Net Income Common Stockholders"), _regel(kas, "Operating Cash Flow")
    activa = _regel(bal, "Total Assets")
    lt_schuld = _regel(bal, "Long Term Debt", "Long Term Debt And Capital Lease Obligation")
    vlot_a, vlot_p = _regel(bal, "Current Assets"), _regel(bal, "Current Liabilities")
    aandelen = _regel(bal, "Ordinary Shares Number", "Share Issued")
    bruto, omzet = _regel(res, "Gross Profit"), _regel(res, "Total Revenue", "Operating Revenue")

    def twee(reeks_a, reeks_b=None):
        return [(_deel(_w(reeks_a, d), _w(reeks_b, d)) if reeks_b is not None else _w(reeks_a, d))
                for d in (nu, vorig)]

    def groter(paar, of_gelijk=False):
        if None in paar:
            return None
        return paar[0] >= paar[1] if of_gelijk else paar[0] > paar[1]

    roa = twee(ni, activa)
    st_ = twee(aandelen)
    verhouding = _deel(st_[0], st_[1])
    hef = twee(lt_schuld, activa)
    return [
        None if roa[0] is None else roa[0] > 0,
        None if _w(cfo, nu) is None else _w(cfo, nu) > 0,
        groter(roa),
        None if None in (_w(cfo, nu), _w(ni, nu)) else _w(cfo, nu) > _w(ni, nu),
        None if None in hef else hef[0] <= hef[1],
        groter(twee(vlot_a, vlot_p)),
        # > 1,5x is vrijwel altijd een aandelensplitsing, geen uitgifte: niet meetellen
        None if verhouding is None or verhouding > 1.5 else verhouding <= 1.0,
        groter(twee(bruto, omzet)),
        groter(twee(omzet, activa)),
    ]


def _is_financieel(info: dict) -> bool:
    branche = str(info.get("industry") or "")
    return info.get("sector") == "Financial Services" and any(
        w in branche for w in ("Bank", "Insurance", "Capital Markets"))


def _analisten(a: dict) -> dict:
    """Groeiverwachtingen van analisten (geen koersdoelen) en hoe vaak de winst
    hun verwachting versloeg."""
    uit = {}
    for bron, sleutel in (("revenue_estimate", "omzet"), ("earnings_estimate", "winst")):
        df = a.get(bron)
        if df is None or "growth" not in df.columns:
            continue
        groei = pd.to_numeric(df["growth"], errors="coerce")
        for periode, naam in (("+1q", "kw"), ("0y", "dit_jr"), ("+1y", "jr")):
            if periode in groei.index and pd.notna(groei[periode]):
                uit[f"{sleutel}_{naam}"] = float(groei[periode])
    hist = a.get("earnings_history")
    if hist is not None and {"epsActual", "epsEstimate"} <= set(hist.columns):
        h = hist[["epsActual", "epsEstimate"]].apply(pd.to_numeric, errors="coerce").dropna().tail(4)
        if not h.empty:
            uit["verslagen"], uit["kwartalen"] = int((h["epsActual"] > h["epsEstimate"]).sum()), len(h)
    return uit


def _trend(reeks: list):
    """Richting van een marge t.o.v. vorig jaar: 1 omhoog, -1 omlaag, 0 gelijk (±1 procentpunt)."""
    if len(reeks) < 2 or None in reeks[-2:]:
        return None
    verschil = reeks[-1] - reeks[-2]
    return 1 if verschil > 0.01 else -1 if verschil < -0.01 else 0


def _std(waarden: list):
    w = [v for v in waarden if v is not None]
    return float(pd.Series(w).std()) if len(w) >= 3 else None


def _jaar_op_jaar(reeks: pd.Series) -> list:
    """Per kwartaal de groei t.o.v. hetzelfde kwartaal een jaar eerder: [(kwartaal, groei)].
    Groei is None als het jaar ervoor 0 of negatief was (dan zegt een percentage niets);
    'omslag' = van verlies (of 0) naar winst."""
    uit = []
    r = reeks.dropna()
    for q, waarde in r.items():
        eerder = [(abs((q - p_).days - 365), v) for p_, v in r.items() if 330 <= (q - p_).days <= 400]
        if not eerder:
            continue
        vorig = min(eerder)[1]
        if vorig > 0:
            uit.append((q, waarde / vorig - 1))
        else:
            uit.append((q, "omslag" if waarde > 0 else None))
    return uit


def fundamentele_rij(ticker: str) -> dict:
    """Alle cijfers voor één aandeel. Bedragen worden omgerekend naar de valuta van
    de jaarcijfers (bv. Tencent: koers in HKD, cijfers in CNY)."""
    rij = {"ticker": ticker}
    d = fetch_jaarcijfers(ticker)
    res, bal, kas, slot, info = d["resultaat"], d["balans"], d["kasstroom"], d["slot"], d["info"]
    jaren = list(res.columns)
    nu_jaar = jaren[-1]
    rij["jaren"] = len(jaren)

    # --- valuta en marktwaarde ---------------------------------------------------
    koers_val = info.get("currency") or fetch_meta(ticker)["valuta"]
    deler = 100 if koers_val == "GBp" else 1  # Londen noteert in pence
    koers_val = "GBP" if koers_val == "GBp" else koers_val
    cijfer_val = info.get("financialCurrency") or koers_val
    fx = _fx_reeks(koers_val, cijfer_val)
    if fx is None:
        raise ValueError(f"geen wisselkoers {koers_val}->{cijfer_val}")
    aandelen = _regel(bal, "Ordinary Shares Number", "Share Issued")
    laatste_aandelen = (_w(aandelen, aandelen.last_valid_index())
                        if not aandelen.dropna().empty else None)
    # Aantal volgens de koersnotering (bij ADR's al omgerekend), anders uit de balans
    aandelen_nu = info.get("sharesOutstanding") or laatste_aandelen
    if not aandelen_nu:
        raise ValueError("aantal aandelen onbekend")
    koers_nu = float(slot.iloc[-1]) / deler
    mcap_nu = koers_nu * aandelen_nu * _fx_op(fx, slot.index[-1])  # in de valuta van de cijfers

    schuld = _regel(bal, "Total Debt")
    kasgeld = _regel(bal, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents")
    ebit = _regel(res, "EBIT", "Operating Income")
    fcf = _vrije_kasstroom(kas)
    cfo = _regel(kas, "Operating Cash Flow")
    eigen_vermogen = _regel(bal, "Stockholders Equity", "Common Stock Equity")
    netto_winst = _regel(res, "Net Income", "Net Income Common Stockholders")
    omzet = _regel(res, "Total Revenue", "Operating Revenue")
    activa = _regel(bal, "Total Assets")

    financieel = _is_financieel(info) or fcf.dropna().empty
    rij["financieel"] = financieel

    # --- waarde ---------------------------------------------------------------------
    # Periodes met cijfers: elk boekjaar, plus 'laatste 12 maanden' (TTM) uit de
    # kwartaalcijfers. Per periode: vanaf wanneer bekend, en de bedragen.
    periodes = [{"datum": j, "vanaf": j + pd.DateOffset(months=RAPPORT_VERTRAGING_MND), "bron": "jaar",
                 "ebit": _w(ebit, j), "ni": _w(netto_winst, j), "fcf": _w(fcf, j),
                 "eq": _w(eigen_vermogen, j), "schuld": _w(schuld, j), "kas": _w(kasgeld, j),
                 "aandelen": _w(aandelen, j)} for j in jaren]
    kw = d.get("kwartaal", {})
    if {"resultaat", "kasstroom"} <= set(kw):
        k_res, k_kas, k_bal = kw["resultaat"], kw["kasstroom"], kw.get("balans", pd.DataFrame())
        k_ebit, k_ni = _regel(k_res, "EBIT", "Operating Income"), _regel(k_res, "Net Income",
                                                                          "Net Income Common Stockholders")
        k_fcf = _vrije_kasstroom(k_kas)
        k_eq = _regel(k_bal, "Stockholders Equity", "Common Stock Equity") if not k_bal.empty else pd.Series(dtype=float)
        k_schuld = _regel(k_bal, "Total Debt") if not k_bal.empty else pd.Series(dtype=float)
        k_kasg = (_regel(k_bal, "Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents")
                  if not k_bal.empty else pd.Series(dtype=float))
        k_aand = _regel(k_bal, "Ordinary Shares Number", "Share Issued") if not k_bal.empty else pd.Series(dtype=float)
        kols = list(k_res.columns)

        def som4(reeks, venster):
            w = [_w(reeks, c) for c in venster]
            return None if None in w else sum(w)

        for i in range(3, len(kols)):
            venster = kols[i - 3:i + 1]
            if not 240 <= (venster[-1] - venster[0]).days <= 300:  # 4 opeenvolgende kwartalen
                continue
            q = venster[-1]
            periodes.append({"datum": q, "vanaf": q + pd.DateOffset(months=KWARTAAL_VERTRAGING_MND),
                             "bron": "ttm", "ebit": som4(k_ebit, venster), "ni": som4(k_ni, venster),
                             "fcf": som4(k_fcf, venster), "eq": _w(k_eq, q), "schuld": _w(k_schuld, q),
                             "kas": _w(k_kasg, q), "aandelen": _w(k_aand, q)})
    # bij dezelfde datum wint TTM (vollediger), daarna gewoon de nieuwste
    periodes.sort(key=lambda p: (p["datum"], p["bron"] == "ttm"))

    def samengesteld(kandidaten):
        """Per cijfer de nieuwste periode die dat cijfer heeft (laatste 12 maanden,
        anders het laatste boekjaar). Zo maakt één leeg kwartaal niet alles leeg."""
        if not kandidaten:
            return None
        uit = {"bronnen": {}}
        for veld in ("ebit", "ni", "fcf", "eq", "schuld", "kas", "aandelen"):
            for p in reversed(kandidaten):
                if p[veld] is not None:
                    uit[veld] = p[veld]
                    uit["bronnen"][veld] = p
                    break
            else:
                uit[veld] = None
        return uit

    nu_p = samengesteld(periodes)
    bron = nu_p["bronnen"].get("ni") or nu_p["bronnen"].get("ebit") or periodes[-1]
    rij["bron_nu"] = (f"laatste 12 maanden t/m {_maand(bron['datum'])}" if bron["bron"] == "ttm"
                      else f"boekjaar t/m {_maand(bron['datum'])}")
    ref_aandelen = nu_p["aandelen"] or laatste_aandelen

    def marktwaarde_op(datum, periode):
        """Marktwaarde op een datum, afgeleid van de huidige (zo kloppen ook ADR's):
        koersverhouding × wisselkoersverhouding × verhouding aantal aandelen."""
        k = _at_or_before(slot, datum)
        if k is None:
            return None
        m = mcap_nu * (k / deler) / koers_nu * _fx_op(fx, datum) / _fx_op(fx, slot.index[-1])
        verh = _deel(periode["aandelen"], ref_aandelen)
        if verh is not None and 0.67 <= verh <= 1.5:  # anders waarschijnlijk een splitsing
            m *= verh
        return m

    def verhoudingen(mcap, p):
        """Per verhouding de waarde, of 'verlies' (noemer ≤ 0) of None (geen data)."""
        if mcap is None or p is None:
            return {}

        def maal(teller, noemer):
            if noemer is None or teller is None:
                return None
            return teller / noemer if noemer > 0 and teller > 0 else "verlies"

        if financieel:
            return {"p_b": maal(mcap, p["eq"])}
        ev = mcap + (p["schuld"] or 0.0) - (p["kas"] or 0.0)
        return {"ev_ebit": maal(ev, p["ebit"]), "kw": maal(mcap, p["ni"]), "p_fcf": maal(mcap, p["fcf"])}

    nu = verhoudingen(mcap_nu, nu_p)
    rij["reserve"] = []
    if not financieel:
        tpe, yfcf = info.get("trailingPE"), info.get("freeCashflow")
        if nu.get("kw") is None and isinstance(tpe, (int, float)) and 0 < tpe < 2000:
            nu["kw"] = float(tpe)
            rij["reserve"].append("winst")
        if nu.get("p_fcf") is None and isinstance(yfcf, (int, float)):
            nu["p_fcf"] = mcap_nu / yfcf if yfcf > 0 else "verlies"
            rij["reserve"].append("kasstroom")
    laatste_dag = slot.index[-1]
    n_maanden = WAARDE_HISTORIE_JAREN * 12
    punten = []
    for i in range(1, n_maanden + 1):
        maand = laatste_dag - pd.DateOffset(months=i)
        # de cijfers die op dat moment het laatst bekend waren
        p = samengesteld([p for p in periodes if p["vanaf"] <= maand])
        punten.append(verhoudingen(marktwaarde_op(maand, p) if p else None, p))
    rij["maanden"] = n_maanden
    for k, v_nu in nu.items():
        waarden = [pt.get(k) for pt in punten]
        historie = [v for v in waarden if isinstance(v, float)]
        info_k = {"nu": v_nu if isinstance(v_nu, float) else None,
                  "nu_verlies": v_nu == "verlies", "totaal": n_maanden, "n": len(historie),
                  "verlies": sum(v == "verlies" for v in waarden),
                  "ontbreekt": sum(v is None for v in waarden)}
        if info_k["nu"] is not None and len(historie) >= MIN_MAANDEN_VERGELIJKING:
            info_k.update(normaal=float(pd.Series(historie).median()),
                          min=min(historie + [v_nu]), max=max(historie + [v_nu]),
                          goedkoper=sum(h > v_nu for h in historie) / len(historie))
        rij[k] = info_k
    if rij.get("ev_ebit", {}).get("nu"):
        rij["ey_nu"] = 1 / rij["ev_ebit"]["nu"]  # voor de Magic Formula
    waarschuwingen = []
    for reeks in (ebit, netto_winst):
        nu_w, vorig_w = (_w(reeks, nu_jaar), _w(reeks, jaren[-2])) if len(jaren) >= 2 else (None, None)
        if nu_w is not None and vorig_w is not None and nu_w > 0:
            if vorig_w <= 0:
                waarschuwingen.append("net_winstgevend")
                break
            if nu_w > 2 * vorig_w:
                waarschuwingen.append("verdubbeld")
                break
    rij["waarschuwingen"] = waarschuwingen

    # --- stabiliteit: is de winst van nu normaal, of een piek of dal? -------------------
    winsten = [v for v in (_w(netto_winst, j) for j in jaren) if v is not None]
    if len(winsten) >= 3:
        gem = sum(winsten) / len(winsten)
        rij["winst_gem_jaren"] = len(winsten)
        if gem > 0:
            rij["kw_gem"] = mcap_nu / gem  # 'je betaalt × gemiddelde winst'
            if nu_p["ni"] is not None:
                rij["piekfactor"] = nu_p["ni"] / gem
        else:
            rij["gem_negatief"] = True
    netto_marges = [_deel(_w(netto_winst, j), _w(omzet, j)) for j in jaren]
    rij["marge_spreiding"] = _std(netto_marges)
    verlies = [rij[k]["verlies"] for k in ("kw", "ev_ebit", "p_b") if isinstance(rij.get(k), dict)]
    if verlies:
        rij["verlies_maanden"] = max(verlies)

    # forward K/W (koers ÷ verwachte winst volgend jaar) en PEG
    fpe = info.get("forwardPE")
    rij["forward_kw"] = float(fpe) if isinstance(fpe, (int, float)) and 0 < fpe < 1000 else None

    # --- groei: ingeprijsd, verwacht, werkelijk ------------------------------------------
    # Werkelijke omzetgroei: per kwartaal t.o.v. hetzelfde kwartaal een jaar eerder,
    # gemiddeld over de recente kwartalen. Zo is het direct vergelijkbaar met de
    # verwachtingen (die ook 'jaar op jaar' zijn). Zonder kwartaalcijfers: per jaar.
    k_omzet = (_regel(kw["resultaat"], "Total Revenue", "Operating Revenue")
               if "resultaat" in kw else pd.Series(dtype=float)).dropna()
    groeien = []
    for q, waarde in k_omzet.items():
        jaar_eerder = [(abs((q - p_).days - 365), v) for p_, v in k_omzet.items() if 330 <= (q - p_).days <= 400]
        if jaar_eerder and min(jaar_eerder)[1] > 0:
            groeien.append(waarde / min(jaar_eerder)[1] - 1)
    if groeien:
        groeien = groeien[-KWARTALEN_GEMIDDELD:]
        rij["omzetgroei"] = sum(groeien) / len(groeien)
        rij["omzetgroei_bron"] = (f"gem. laatste {len(groeien)} kwartalen" if len(groeien) > 1
                                  else "laatste kwartaal")
    else:
        rij["omzetgroei"] = _cagr(omzet)
        r = omzet.dropna()
        rij["omzetgroei_bron"] = (f"per jaar {r.index[0].year}–{r.index[-1].year}"
                                  if len(r) >= 2 else "")

    # Winst per aandeel (EPS), jaar op jaar: zelfde aanpak als de omzet hierboven
    k_eps = (_regel(kw["resultaat"], "Diluted EPS", "Basic EPS")
             if "resultaat" in kw else pd.Series(dtype=float))
    eps = [g for _, g in _jaar_op_jaar(k_eps)][-KWARTALEN_GEMIDDELD:]
    if eps:
        if eps[-1] == "omslag":
            rij["eps_omslag"] = True  # laatste kwartaal: van verlies naar winst
        cijfers = [g for g in eps if isinstance(g, float)]
        if cijfers:
            rij["eps_groei"] = sum(cijfers) / len(cijfers)
            rij["eps_groei_bron"] = (f"gem. laatste {len(cijfers)} kwartalen" if len(cijfers) > 1
                                     else "laatste kwartaal")
    else:  # geen kwartaalcijfers: laatste boekjaar t.o.v. het jaar ervoor
        j_eps = _regel(res, "Diluted EPS", "Basic EPS").dropna()
        if len(j_eps) >= 2:
            nu_e, vorig_e = float(j_eps.iloc[-1]), float(j_eps.iloc[-2])
            if vorig_e > 0:
                rij["eps_groei"] = nu_e / vorig_e - 1
                rij["eps_groei_bron"] = f"boekjaar {j_eps.index[-1].year}"
            elif nu_e > 0:
                rij["eps_omslag"] = True

    # Rule of 40 (alleen software): omzetgroei + vrije-kasstroommarge over 12 maanden
    rij["software"] = "software" in str(info.get("industry") or "").lower()
    if rij["software"] and not financieel and rij.get("omzetgroei") is not None:
        kols = list(k_omzet.index)
        omzet_12m = (float(k_omzet.iloc[-4:].sum())
                     if len(kols) >= 4 and 240 <= (kols[-1] - kols[-4]).days <= 300
                     else _w(omzet, omzet.last_valid_index()) if not omzet.dropna().empty else None)
        if omzet_12m and omzet_12m > 0 and nu_p["fcf"] is not None:
            rij["r40_groei"], rij["r40_marge"] = rij["omzetgroei"], nu_p["fcf"] / omzet_12m
            rij["r40"] = rij["r40_groei"] + rij["r40_marge"]
    if not financieel:
        # Reverse DCF vanaf de vrije kasstroom. Is die negatief of nul (bv. door zware
        # investeringen, zoals bij Amazon), dan als reserve vanaf de winst: die smeert
        # investeringen uit over de jaren in plaats van ze in één keer af te trekken.
        basis_fcf, basis_ni = nu_p["fcf"], nu_p["ni"]
        if basis_fcf is not None and basis_fcf > 0:
            rij["ingeprijsd"], rij["ingeprijsd_teken"] = ingeprijsde_groei(basis_fcf, mcap_nu)
            rij["ingeprijsd_basis"] = "kasstroom"
        elif basis_ni is not None and basis_ni > 0:
            rij["ingeprijsd"], rij["ingeprijsd_teken"] = ingeprijsde_groei(basis_ni, mcap_nu)
            rij["ingeprijsd_basis"] = "winst"
            rij["ingeprijsd_reden"] = ("vrije kasstroom negatief door investeringen"
                                       if basis_fcf is not None else "geen kasstroomcijfers")
        else:
            rij["ingeprijsd"], rij["ingeprijsd_teken"] = None, ""
    rij.update(_analisten(d.get("analisten", {})))
    if rij["forward_kw"] and rij.get("winst_jr") and rij["winst_jr"] > 0:
        rij["peg"] = rij["forward_kw"] / (rij["winst_jr"] * 100)

    # --- kwaliteit: marges, ROIC/ROE, Piotroski, Mohanram -----------------------------------
    for naam, teller in (("bruto", _regel(res, "Gross Profit")), ("operationeel", ebit),
                         ("netto", netto_winst)):
        reeks = [_deel(_w(teller, j), _w(omzet, j)) for j in jaren]
        rij[f"marge_{naam}"], rij[f"marge_{naam}_trend"] = reeks[-1], _trend(reeks)

    if financieel:
        rendementen = [_deel(_w(netto_winst, j), _w(eigen_vermogen, j)) for j in jaren]
    else:
        winst_vb, belasting = _regel(res, "Pretax Income"), _regel(res, "Tax Provision")
        rendementen = []
        for j in jaren:
            e = _w(ebit, j)
            # Geïnvesteerd kapitaal = schuld + eigen vermogen. Kas trekken we níet af: bij bedrijven
            # met veel kas blijft er anders bijna niets over en krijg je onzin als 2000%.
            kapitaal = (_w(schuld, j) or 0.0) + (_w(eigen_vermogen, j) or 0.0)
            ta = _w(activa, j)
            if e is None or kapitaal <= 0 or (ta and kapitaal < 0.1 * ta):  # te klein om iets te zeggen
                rendementen.append(None)
                continue
            tarief = _deel(_w(belasting, j), _w(winst_vb, j))
            tarief = 0.21 if tarief is None else min(max(tarief, 0.0), 0.35)
            rendementen.append(e * (1 - tarief) / kapitaal)
    reeks = [r for r in rendementen if r is not None]
    if reeks:
        rij["rendement_nu"], rij["rendement_min"], rij["rendement_max"] = reeks[-1], min(reeks), max(reeks)

    if not financieel and len(jaren) >= 2:
        rij["piotroski"] = piotroski(res, bal, kas, nu_jaar, jaren[-2])

        roa = [_deel(_w(netto_winst, j), _w(activa, j)) for j in jaren]
        groeien = [_deel(_w(omzet, b), _w(omzet, a)) for a, b in zip(jaren, jaren[1:])]
        groeien = [g - 1 if g is not None else None for g in groeien]
        rd = _deel(_w(_regel(res, "Research And Development"), nu_jaar), _w(activa, nu_jaar))
        capex = _w(_regel(kas, "Capital Expenditure"), nu_jaar)
        capex = _deel(abs(capex), _w(activa, nu_jaar)) if capex is not None else None
        cfo_roa = _deel(_w(cfo, nu_jaar), _w(activa, nu_jaar))
        roa_sd, groei_sd = _std(roa), _std(groeien)
        gd = G_DREMPELS
        rij["mohanram"] = [
            None if roa[-1] is None else roa[-1] >= gd["roa"],
            None if cfo_roa is None else cfo_roa >= gd["cfo_roa"],
            None if None in (_w(cfo, nu_jaar), _w(netto_winst, nu_jaar))
            else _w(cfo, nu_jaar) > _w(netto_winst, nu_jaar),
            None if roa_sd is None else roa_sd <= gd["roa_spreiding"],
            None if groei_sd is None else groei_sd <= gd["groei_spreiding"],
            None if rd is None else rd >= gd["rd"],
            None if capex is None else capex >= gd["capex"],
        ]

        # --- veiligheid: Altman Z ---------------------------------------------------------
        ta = _w(activa, nu_jaar)
        delen = [
            _deel((_w(_regel(bal, "Current Assets"), nu_jaar) or 0.0)
                  - (_w(_regel(bal, "Current Liabilities"), nu_jaar) or 0.0), ta),
            _deel(_w(_regel(bal, "Retained Earnings"), nu_jaar), ta),
            _deel(_w(ebit, nu_jaar), ta),
            _deel(mcap_nu, _w(_regel(bal, "Total Liabilities Net Minority Interest",
                                     "Total Liabilities"), nu_jaar)),
            _deel(_w(omzet, nu_jaar), ta),
        ]
        if None not in delen:
            rij["altman"] = sum(f * x for f, x in zip((1.2, 1.4, 3.3, 0.6, 1.0), delen))
    return rij


def _fund_veilig(ticker: str):
    try:
        return fundamentele_rij(ticker)
    except Exception as e:  # noqa: BLE001
        return {"ticker": ticker, "fout": str(e)}


# --- scores ------------------------------------------------------------------------
# --- scores ------------------------------------------------------------------------

def _lin(x, laag, hoog):
    """x lineair naar 0–100: laag -> 0, hoog -> 100. Mag ook omgekeerd (laag > hoog),
    zoals bij de PEG: hoe lager, hoe beter."""
    return None if x is None else max(0.0, min(100.0, (x - laag) / (hoog - laag) * 100))


def _telling(tests):
    gedaan = [t for t in (tests or []) if t is not None]
    return sum(gedaan), len(gedaan)


def _gewogen(delen: dict, gewichten: dict):
    """Gewogen gemiddelde van de onderdelen die er zijn. Ontbrekende (None) tellen niet
    mee; de rest weegt dan naar verhouding zwaarder."""
    er = {k: v for k, v in delen.items() if v is not None}
    totaal = sum(gewichten[k] for k in er)
    return sum(v * gewichten[k] for k, v in er.items()) / totaal if totaal else None


def _komma(x: float, dec: int = 2) -> str:
    return f"{x:.{dec}f}".replace(".", ",")


def _pct_cfg(x: float) -> str:
    """0.175 -> '17,5%' (voor de uitleg)."""
    return f"{x * 100:g}".replace(".", ",") + "%"


def verwachte_groei(f: dict):
    """Omzetgroei volgend jaar volgens analisten, anders de werkelijke groei."""
    for k, bron in (("omzet_jr", "analisten"), ("omzet_dit_jr", "analisten"), ("omzetgroei", "historie")):
        if f.get(k) is not None:
            return f[k], bron
    return None, None


def verwachte_omzetgroei(f: dict):
    """Alleen de verwachting van analisten, zonder terugval op de historie."""
    for k in ("omzet_jr", "omzet_dit_jr"):
        if f.get(k) is not None:
            return f[k]
    return None


def forward_peg(f: dict):
    """(PEG, krimp). PEG = Forward P/E ÷ verwachte winstgroei volgend jaar (in procenten).
    Verwachten analisten krimp, dan bestaat de PEG niet: krimp = True (telt als 0 punten)."""
    fpe, groei = f.get("forward_kw"), f.get("winst_jr")
    if not fpe or groei is None:
        return None, False
    if groei <= 0:
        return None, True
    return fpe / (groei * 100), False


def margeniveau(f: dict):
    """Gemiddelde van de bruto-, operationele en nettomarge, elk lineair op MARGE_SCHAAL."""
    delen = [_lin(f.get(f"marge_{m}"), lo, hi) for m, (lo, hi) in MARGE_SCHAAL.items()]
    delen = [d for d in delen if d is not None]
    return sum(delen) / len(delen) if delen else None


def scores(f: dict) -> dict:
    """Deelscores 0–100, oordelen en de eindscore volgens SCORE_GEWICHTEN."""
    s = {}
    # --- waarde ---
    peg, krimp = forward_peg(f)
    w = {"peg": 0.0 if krimp else _lin(peg, PEG_SCHAAL[1], PEG_SCHAAL[0]),
         "fpe": _lin(f.get("forward_kw"), FPE_SCHAAL[1], FPE_SCHAAL[0])}
    for k in ("kw", "ev_ebit", "p_fcf", "p_b"):
        v = f.get(k)
        # historisch: in hoeveel procent van de maanden het aandeel duurder was dan nu
        w[k] = v["goedkoper"] * 100 if isinstance(v, dict) and "goedkoper" in v else None
    s["waarde"] = _gewogen(w, WAARDE_GEWICHTEN)
    s["waarde_label"] = (None if s["waarde"] is None else "goedkoop" if s["waarde"] >= 65
                         else "duur" if s["waarde"] <= 35 else "normaal")
    # --- groei ---
    verwacht, _ = verwachte_groei(f)
    ing = f.get("ingeprijsd")
    dcf = None
    if ing is not None and verwacht is not None:
        verschil = verwacht - ing
        dcf = _lin(verschil, -GROEI_BEREIK, GROEI_BEREIK)
        s["dcf_label"] = "beter" if verschil >= 0.02 else "minder" if verschil <= -0.02 else "gelijk"
    eps_werkelijk = _lin(f.get("eps_groei"), 0.0, EPSGROEI_TOP)
    if eps_werkelijk is None and f.get("eps_omslag"):
        eps_werkelijk = 100.0  # van verlies naar winst
    g = {"omzet_verwacht": _lin(verwachte_omzetgroei(f), 0.0, OMZETGROEI_TOP),
         "omzet_werkelijk": _lin(f.get("omzetgroei"), 0.0, OMZETGROEI_TOP),
         "eps_verwacht": _lin(f.get("winst_jr"), 0.0, EPSGROEI_TOP),
         "eps_werkelijk": eps_werkelijk, "dcf": dcf}
    s["groei"] = _gewogen(g, GROEI_GEWICHTEN)
    s["groei_label"] = (None if s["groei"] is None else "sterk" if s["groei"] >= 65
                        else "zwak" if s["groei"] < 40 else "gemiddeld")
    # --- kwaliteit ---
    pg, pn = _telling(f.get("piotroski"))
    if f.get("r40") is not None:
        groeikwaliteit = _lin(f["r40"], 0.0, 0.40)  # software: Rule of 40 i.p.v. Mohanram
    else:
        gm, gn = _telling(f.get("mohanram"))
        groeikwaliteit = gm / gn * 100 if gn >= 4 else None
    trends = [t for t in (f.get(f"marge_{m}_trend") for m in MARGE_SCHAAL) if t is not None]
    kw_delen = {"margeniveau": margeniveau(f),
                "piotroski": pg / pn * 100 if pn >= 5 else None,
                "mohanram": groeikwaliteit,
                "roic": _lin(f.get("rendement_nu"), 0.0, ROIC_TOP),
                "margetrend": 50 + 50 * sum(trends) / len(trends) if trends else None}
    s["kwaliteit"] = _gewogen(kw_delen, KWALITEIT_GEWICHTEN)
    s["kwaliteit_label"] = (None if s["kwaliteit"] is None else "sterk" if s["kwaliteit"] >= 65
                            else "zwak" if s["kwaliteit"] < 40 else "gemiddeld")
    # --- veiligheid (hoog risico is een label, geen straf: het telt gewoon mee met 10%) ---
    z = f.get("altman")
    s["veiligheid"] = _lin(z, 1.0, 4.0)
    s["veiligheid_label"] = (None if z is None else "veilig" if z > 2.99
                             else "grijs gebied" if z >= 1.81 else "risico hoog")
    # --- stabiliteit: winst t.o.v. eigen gemiddelde, schommeling marge, verliesmaanden ---
    delen = []
    p = f.get("piekfactor")
    if f.get("gem_negatief") or (p is not None and p <= 0):
        delen.append(0.0)  # gemiddeld verlies of nu verlies: niet stabiel
    elif p is not None:
        afwijking = max(p, 1 / p)  # piek (2× het gemiddelde) en dal (½×) tellen even zwaar
        piekscore = _lin(afwijking, PIEK_VANAF, STABIEL_TOT)
        # Hoge winst die volgens de verwachtingen aanhoudt is (deels) geen piek
        if p > STABIEL_TOT and f.get("winst_jr") is not None:
            s["verzachting"] = _lin(f["winst_jr"], -0.20, 0.0) / 100 * MAX_VERZACHTING
            piekscore += (100 - piekscore) * s["verzachting"]
        delen.append(piekscore)
    if f.get("marge_spreiding") is not None:
        delen.append(_lin(f["marge_spreiding"], MARGE_WILD, MARGE_RUSTIG))
    if f.get("verlies_maanden") is not None:
        delen.append(_lin(f["verlies_maanden"] / f.get("maanden", 36), 0.5, 0.0))
    s["stabiliteit"] = sum(delen) / len(delen) if delen else None
    st_ = s["stabiliteit"]
    s["stabiliteit_label"] = (None if st_ is None else "stabiel" if st_ >= 65 else "wisselend" if st_ >= 40
                              else "piekend" if (p or 0) >= 1.5 else "onrustig")
    # --- eindscore, herschaald over de blokken die er zijn ---
    s["eind"] = _gewogen({b: s.get(b) for b in SCORE_GEWICHTEN}, SCORE_GEWICHTEN)
    return s


def magic_formula(rijen: list) -> dict:
    """Greenblatt: rang op earnings yield + rang op ROIC, binnen de eigen lijst."""
    kandidaten = [r for r in rijen if not r.get("financieel")
                  and r.get("ey_nu") is not None and r.get("rendement_nu") is not None]
    if len(kandidaten) < 2:
        return {}
    df = pd.DataFrame([{"t": r["ticker"], "ey": r["ey_nu"], "roic": r["rendement_nu"]} for r in kandidaten])
    df["som"] = df["ey"].rank(ascending=False) + df["roic"].rank(ascending=False)
    df["rang"] = df["som"].rank(method="min").astype(int)
    return {r.t: (r.rang, len(df)) for r in df.itertuples()}


# --- weergave: kaartjes met sterke punten, aandachtspunten en een cijfertabel ----------

KLEUR = {  # (tekst, achtergrond): leesbaar in licht en donker thema
    "groen": ("#2e9e58", "rgba(46,158,88,0.15)"),
    "geel": ("#b08a0c", "rgba(233,196,64,0.20)"),
    "rood": ("#d64545", "rgba(214,69,69,0.14)"),
    "grijs": ("inherit", "rgba(128,128,128,0.15)"),
}
LABEL_KLEUR = {"goedkoop": "groen", "normaal": "geel", "duur": "rood",
               "beter": "groen", "gelijk": "geel", "minder": "rood",
               "sterk": "groen", "gemiddeld": "geel", "zwak": "rood",
               "veilig": "groen", "grijs gebied": "geel", "risico hoog": "rood",
               "stabiel": "groen", "wisselend": "geel", "piekend": "rood", "onrustig": "rood"}
GROEI_TEKST = {"beter": "beter dan ingeprijsd", "gelijk": "zoals ingeprijsd", "minder": "minder dan ingeprijsd"}
# Namen in de cijfertabel: (naam, korte uitleg erachter)
NAAM = {"kw": ("P/E", "× winst"), "ev_ebit": ("Overnameprijs ÷ bedrijfswinst", ""),
        "p_fcf": ("Koers ÷ vrije kasstroom", ""), "p_b": ("P/B", "× boekwaarde")}
DEELSCORES = (("waarde", "Waarde"), ("kwaliteit", "Kwaliteit"), ("groei", "Groei"),
              ("stabiliteit", "Stabiliteit"), ("veiligheid", "Veiligheid"))
PIOTROSKI_NAMEN = ["Winst positief", "Kasstroom positief", "Rendement gestegen", "Kasstroom hoger dan winst",
                   "Schuld gedaald", "Liquiditeit verbeterd", "Geen nieuwe aandelen", "Brutomarge gestegen",
                   "Efficiënter (omzet per bezitting)"]
MOHANRAM_NAMEN = [f"Rendement ≥ {G_DREMPELS['roa']:.0%}", f"Kasstroom ≥ {G_DREMPELS['cfo_roa']:.0%} van bezittingen",
                  "Kasstroom hoger dan winst", "Stabiele winst", "Stabiele omzetgroei",
                  f"Investeert in R&D (≥ {G_DREMPELS['rd']:.0%})",
                  f"Investeert in bezittingen (≥ {G_DREMPELS['capex']:.0%})"]
MAX_PUNTEN = 4

FUND_CSS = """<style>
.fk details > summary { list-style: none; cursor: pointer; }
.fk details > summary::-webkit-details-marker { display: none; }
.fk details.fk-test > summary { list-style: none; }
.fk details[open] > summary .fk-pijl { transform: rotate(180deg); }
.fk details[open] > summary .fk-toon { display: none; }
.fk details:not([open]) > summary .fk-verberg { display: none; }
.fk-pt { display: flex; gap: 7px; font-size: 0.85rem; line-height: 1.45; padding: 2px 0; }
.fk-sub { opacity: 0.6; font-size: 0.8rem; }
.fk-kop { font-size: 0.75rem; font-weight: 600; padding: 7px 0 2px; }
.fk-sec { font-size: 0.75rem; opacity: 0.65; font-weight: 600; padding: 7px 0 2px;
          border-top: 1px solid rgba(128,128,128,0.22); margin-top: 4px; }
.fk table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 0.82rem;
            font-variant-numeric: tabular-nums; margin: 0; }
.fk td { padding: 2px 0; border: none; vertical-align: top; background: none; }
.fk td.l { opacity: 0.85; width: 48%; }
.fk td.n { text-align: right; font-weight: 600; width: 20%; }
.fk td.v { text-align: right; opacity: 0.55; font-size: 0.75rem; width: 32%; }
.fk tr { background: none !important; border: none; }
.fk-h { font-size: 0.7rem; opacity: 0.6; margin-left: 4px; }
.fk-voet { font-size: 0.7rem; opacity: 0.5; padding-top: 2px; line-height: 1.35; }
.fk-ds { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 4px; margin-top: 7px; }
.fk-ds div { background: rgba(128,128,128,0.12); border-radius: 6px; padding: 3px 2px;
             text-align: center; line-height: 1.2; }
.fk-ds span { display: block; font-size: 0.62rem; opacity: 0.65; white-space: nowrap;
              overflow: hidden; text-overflow: ellipsis; }
.fk-ds b { font-size: 0.9rem; font-weight: 700; font-variant-numeric: tabular-nums; }
</style>"""


def _p(v, dec=0, teken=False):
    """Fractie -> '12%' (of '+12%')."""
    if v is None or pd.isna(v):
        return "–"
    return f"{v * 100:{'+' if teken else ''}.{dec}f}%".replace(".", ",")


def _maal(v):
    """9.46 -> '9,5×', 42.3 -> '42×' (onder 30× één decimaal)."""
    return "–" if v is None else (f"{v:.1f}×" if v < 30 else f"{v:.0f}×").replace(".", ",")


def _chip(tekst, kleur):
    fg, bg = KLEUR[kleur]
    return (f'<span style="font-size:0.72rem;padding:1px 7px;border-radius:6px;white-space:nowrap;'
            f'color:{fg};background:{bg}">{html.escape(tekst)}</span>')


def _kleur_score(v):
    return "grijs" if v is None else "groen" if v >= 65 else "geel" if v >= 40 else "rood"


def _hoofd_verhouding(f: dict):
    """De historische verhouding om in zinnen te gebruiken: P/E, anders overnameprijs,
    vrije kasstroom of boekwaarde."""
    for k in ("kw", "ev_ebit", "p_fcf", "p_b"):
        v = f.get(k)
        if isinstance(v, dict) and "goedkoper" in v:
            return k, v
    return None, None


def _verlies_maanden(f: dict) -> int:
    return max((f[k]["verlies"] for k in ("kw", "ev_ebit") if isinstance(f.get(k), dict)), default=0)


def punten(f: dict, s: dict) -> tuple:
    """Sterke punten en aandachtspunten in gewone taal, belangrijkste eerst.
    Elk punt is (tekst, toelichting)."""
    sterk, let_op = [], []
    peg, krimp = forward_peg(f)
    verwacht, _ = verwachte_groei(f)
    ing = f.get("ingeprijsd")
    pio, moh = f.get("piotroski") or [], f.get("mohanram") or []
    trends = [f.get(f"marge_{m}_trend") for m in MARGE_SCHAAL]
    z = f.get("altman")
    mn = margeniveau(f)
    op_winst = ", op winst" if f.get("ingeprijsd_basis") == "winst" else ""

    # prijs voor groei
    if krimp:
        let_op.append(("Analisten verwachten minder winst",
                       f"volgend jaar {_p(f['winst_jr'], 0, True)}, Forward PEG telt als 0"))
    elif peg is not None:
        if peg <= PEG_SCHAAL[0]:
            sterk.append((f"Forward PEG {_komma(peg)}", "zeer lage prijs voor de groei"))
        elif peg <= 1:
            sterk.append((f"Forward PEG {_komma(peg)}", "redelijke prijs voor de groei"))
        elif peg >= PEG_SCHAAL[1]:
            let_op.append((f"Forward PEG {_komma(peg)}", "hoge prijs voor de groei"))
    # groei t.o.v. wat de markt inprijst
    lab = s.get("dcf_label")
    if lab == "beter":
        sterk.append((f"Verwacht {_p(verwacht, 0, True)} groei, markt rekent op {_p(ing, 0, True)}",
                      "per jaar" + op_winst))
    elif lab == "minder":
        let_op.append((f"Markt rekent op {_p(ing, 0, True)}, verwacht maar {_p(verwacht, 0, True)}",
                       "per jaar" + op_winst))
    if s.get("groei_label") == "zwak":
        let_op.append(("Weinig groei", "omzet en winst per aandeel groeien traag"))
    # marges
    if mn is not None and mn >= 80:
        sterk.append(("Topmarges", f"bruto {_p(f.get('marge_bruto'))}, operationeel "
                                   f"{_p(f.get('marge_operationeel'))}, netto {_p(f.get('marge_netto'))}"))
    elif mn is not None and mn < 30:
        let_op.append(("Lage marges", f"operationeel {_p(f.get('marge_operationeel'))}, "
                                      f"netto {_p(f.get('marge_netto'))}"))
    r40 = f.get("r40")
    if r40 is not None:
        som = f"{r40 * 100:.0f} ({_p(f['r40_groei'])} groei + {_p(f['r40_marge'])} marge)"
        if r40 >= 0.40:
            sterk.append(("Haalt de Rule of 40", som))
        elif r40 < 0.20:
            let_op.append(("Haalt de Rule of 40 niet", som))
    # veiligheid
    if z is not None:
        if z > 2.99:
            sterk.append(("Financieel zeer gezond", "laag faillissementsrisico"))
        elif z < 1.81:
            let_op.append(("Verhoogd faillissementsrisico", f"Altman Z {z:.1f}".replace(".", ",")))
        else:
            let_op.append(("Faillissementsrisico niet helemaal laag", f"Altman Z {z:.1f}".replace(".", ",")))
    # waarde t.o.v. de eigen historie
    k, v = _hoofd_verhouding(f)
    if v and v["goedkoper"] >= 0.65:
        sterk.append((f"{NAAM[k][0]} {_maal(v['nu'])}", f"normaal {_maal(v['normaal'])}"))
    elif v and v["goedkoper"] <= 0.35:
        let_op.append((f"{NAAM[k][0]} {_maal(v['nu'])}", f"normaal {_maal(v['normaal'])}: duurder dan normaal"))
    elif v is None and any(isinstance(f.get(x), dict) and f[x]["nu"] is not None and "goedkoper" not in f[x]
                           for x in NAAM):
        let_op.append(("Geen vergelijking met vroeger mogelijk", "te veel maanden met verlies"))
    fpe = f.get("forward_kw")
    if fpe and fpe >= FPE_SCHAAL[1]:
        let_op.append((f"Forward P/E {_maal(fpe)}", "hoge waardering op de verwachte winst"))
    if isinstance(f.get("kw"), dict) and f["kw"]["nu_verlies"]:
        let_op.append(("Het bedrijf maakt nu verlies", "de laatste 12 maanden"))
    # winst die schommelt of net gesprongen is
    n_verlies = _verlies_maanden(f)
    if n_verlies >= 6 or (len(moh) > 3 and moh[3] is False):
        let_op.append(("Winst schommelt sterk",
                       f"{n_verlies} van {f.get('maanden', 36)} maanden verlies" if n_verlies else "wisselende jaren"))
    p = f.get("piekfactor")
    if p is not None and p >= 1.5:
        verw = f.get("winst_jr")
        if s.get("verzachting"):
            let_op.append(("Winst ver boven eigen gemiddelde",
                           f"{p:.1f}× het gemiddelde, analisten verwachten ".replace(".", ",")
                           + f"{_p(verw, 0, True)} volgend jaar"))
        else:
            let_op.append(("Winst ver boven eigen gemiddelde: piek?",
                           f"{p:.1f}× het gemiddelde".replace(".", ",")
                           + (f", verwacht volgend jaar {_p(verw, 0, True)}" if verw is not None
                              else f", Normalized P/E {_maal(f['kw_gem'])}" if f.get("kw_gem") else "")))
    elif "verdubbeld" in f.get("waarschuwingen", []):
        let_op.append(("Winst net verdubbeld: piek of blijvend?", ""))
    if s.get("stabiliteit_label") == "stabiel" and not (p is not None and p >= 1.5):
        sterk.append(("Stabiele winst", "rond het eigen gemiddelde, weinig schommeling"))
    if "net_winstgevend" in f.get("waarschuwingen", []):
        let_op.append(("Pas net winstgevend", "vorig jaar nog verlies"))
    # kwaliteit
    if sum(t == 1 for t in trends) >= 2:
        sterk.append(("Marges stijgen", f"netto {_p(f.get('marge_netto'))}"))
    elif sum(t == -1 for t in trends) >= 2:
        let_op.append(("Marges dalen", f"netto {_p(f.get('marge_netto'))}"))
    r = f.get("rendement_nu")
    if r is not None and r >= 0.15:
        sterk.append(("Hoog rendement op kapitaal", _p(r)))
    pg, pn = _telling(pio)
    if pn >= 5 and pg >= 7:
        sterk.append(("Bedrijf wordt beter", f"Piotroski {pg} van {pn}"))
    elif pn >= 5 and pg <= 3:
        let_op.append(("Bedrijf verslechtert", f"Piotroski maar {pg} van {pn}"))
    if f.get("kwartalen") and f.get("verslagen") == f["kwartalen"]:
        sterk.append(("Versloeg steeds de verwachtingen", f"{f['verslagen']} van {f['kwartalen']} kwartalen"))
    eg, og = f.get("eps_groei"), f.get("omzetgroei")
    if eg is not None and og is not None:
        if og > 0 and eg >= 0.10 and og - 0.05 <= eg <= og + 0.30:
            sterk.append(("Winst per aandeel groeit mee", f"{_p(eg, 0, True)} (omzet {_p(og, 0, True)})"))
        elif og > 0.05 and eg < 0:
            let_op.append(("Omzet groeit, winst per aandeel daalt",
                           f"winst {_p(eg, 0, True)}, omzet {_p(og, 0, True)}: marges of verwatering?"))
        elif eg > 0.30 and eg > og + 0.30:
            let_op.append(("Winst per aandeel groeit veel harder dan omzet",
                           f"{_p(eg, 0, True)} tegen {_p(og, 0, True)}: besparing, inkoop of eenmalig?"))
    elif f.get("eps_omslag"):
        sterk.append(("Van verlies naar winst", "winst per aandeel nu positief"))
    # losse tests die er echt toe doen, in gewone taal
    if len(pio) > 6 and pio[6] is False:
        let_op.append(("Nieuwe aandelen uitgegeven", "jouw belang verwatert"))
    if len(pio) > 4 and pio[4] is False:
        let_op.append(("Schuld gestegen", "t.o.v. vorig jaar"))
    if len(pio) > 1 and pio[1] is False:
        let_op.append(("Negatieve kasstroom", "laatste boekjaar"))
    if moh and moh[0] is False:
        let_op.append(("Rendement onder 6%", "op alle bezittingen"))
    return sterk[:MAX_PUNTEN], let_op[:MAX_PUNTEN]


def _punten_html(titel, lijst, kleur, icoon):
    if not lijst:
        return ""
    fg = KLEUR[kleur][0]
    rijen = "".join(
        f'<div class="fk-pt"><span style="color:{fg}">{icoon}</span><span>{html.escape(t)}'
        + (f' <span class="fk-sub">· {html.escape(sub)}</span>' if sub else "") + "</span></div>"
        for t, sub in lijst)
    return f'<div class="fk-kop" style="color:{fg}">{titel}</div>{rijen}'


def _tabel(rijen) -> str:
    return "<table>" + "".join(
        f'<tr><td class="l">{l}</td><td class="n">{n}</td><td class="v">{v}</td></tr>'
        for l, n, v in rijen) + "</table>"


def _r(naam: str, hint: str = "") -> str:
    """Naam in de cijfertabel, met een korte uitleg erachter."""
    return naam + (f'<span class="fk-h">{hint}</span>' if hint else "")


def _tests_html(titel, namen, tests) -> str:
    """Regel 'Piotroski F-score 4/9 · 5 gemist ▾' die openklapt tot de lijst met ✓ en ✗."""
    if not tests:
        return ""
    goed, n = _telling(tests)
    gemist = sum(t is False for t in tests)
    rechts = "alles gehaald ▾" if not gemist else f"{gemist} gemist ▾"
    lijst = "".join(
        f'<div style="display:flex;gap:6px;font-size:0.78rem;line-height:1.5">'
        f'<span style="width:12px;color:{KLEUR["groen"][0] if t else KLEUR["rood"][0] if t is False else "inherit"}">'
        f'{"✓" if t else "✗" if t is False else "–"}</span>'
        f'<span style="{"" if t is not None else "opacity:0.5"}">{html.escape(naam)}'
        f'{"" if t is not None else " (geen data)"}</span></div>'
        for naam, t in zip(namen, tests))
    return (f'<details class="fk-test"><summary style="display:flex;font-size:0.82rem;padding:2px 0;'
            f'font-variant-numeric:tabular-nums"><span style="width:48%;opacity:0.85">{titel}</span>'
            f'<span style="width:20%;text-align:right;font-weight:600">{goed}/{n}</span>'
            f'<span style="width:32%;text-align:right;opacity:0.55;font-size:0.75rem">{rechts}</span></summary>'
            f'<div style="padding:2px 0 6px 4px">{lijst}</div></details>')


def cijfers_html(f: dict, mf) -> str:
    """De compacte cijfertabel achter 'Toon alle cijfers'."""
    fin = f.get("financieel")
    gw = SCORE_GEWICHTEN
    delen = []
    # --- waarde ---
    rijen = []
    peg, krimp = forward_peg(f)
    if peg is not None:
        rijen.append((_r("Forward PEG", "prijs voor groei"), _komma(peg),
                      f"{_komma(PEG_SCHAAL[0], 1)} of lager = top"))
    elif krimp:
        rijen.append((_r("Forward PEG", "prijs voor groei"), "–", "winst krimpt: telt als 0"))
    if f.get("forward_kw"):
        rijen.append((_r("Forward P/E", "× verwachte winst"), _maal(f["forward_kw"]),
                      f"{FPE_SCHAAL[0]} of lager = top"))
    for k in ("kw", "ev_ebit", "p_fcf", "p_b"):
        v = f.get(k)
        if not isinstance(v, dict):
            continue
        label = _r(*NAAM[k])
        if v["nu"] is None:
            rijen.append((label, "–", "verlies" if v["nu_verlies"] else "geen cijfers"))
        else:
            rijen.append((label, _maal(v["nu"]),
                          f"normaal {_maal(v['normaal'])}" if "goedkoper" in v else "geen vergelijking"))
    if f.get("kw_gem"):
        rijen.append((_r("Normalized P/E", "× gem. winst"), _maal(f["kw_gem"]),
                      f"gem. {f['winst_gem_jaren']} jaar, telt niet mee"))
    if mf:
        rijen.append((_r("Magic Formula", "goedkoop + rendabel"), f"#{mf[0]}", f"van {mf[1]}, telt niet mee"))
    if rijen:
        voet = (f"Normaal = mediaan van de maanden met winst in de afgelopen {WAARDE_HISTORIE_JAREN} jaar."
                + (f" Cijfers: {f['bron_nu']}." if f.get("bron_nu") else "")
                + (f" Deels uit Yahoo's eigen samenvatting ({' en '.join(f['reserve'])}), jaarcijfers ontbraken."
                   if f.get("reserve") else ""))
        delen.append(f'<div class="fk-sec">Waarde · {gw["waarde"]:.0%}</div>{_tabel(rijen)}'
                     f'<div class="fk-voet">{voet}</div>')
    # --- groei ---
    rijen = []
    vo = verwachte_omzetgroei(f)
    if vo is not None:
        rijen.append(("Omzetgroei verwacht", _p(vo, 0, True), "analisten"))
    if f.get("omzetgroei") is not None:
        rijen.append(("Omzetgroei werkelijk", _p(f["omzetgroei"], 0, True),
                      f.get("omzetgroei_bron") or "afgelopen periode"))
    if f.get("winst_jr") is not None:
        rijen.append(("EPS-groei verwacht", _p(f["winst_jr"], 0, True), "analisten"))
    if f.get("eps_groei") is not None:
        rijen.append(("EPS-groei werkelijk", _p(f["eps_groei"], 0, True),
                      f.get("eps_groei_bron") or "afgelopen periode"))
    elif f.get("eps_omslag"):
        rijen.append(("EPS-groei werkelijk", "omslag", "van verlies naar winst"))
    if f.get("ingeprijsd") is not None:
        rijen.append((_r("Ingeprijsd door markt", "reverse DCF"),
                      f.get("ingeprijsd_teken", "") + _p(f["ingeprijsd"], 0, True),
                      f"op winst: {f.get('ingeprijsd_reden', '')}" if f.get("ingeprijsd_basis") == "winst"
                      else "op vrije kasstroom"))
    if f.get("kwartalen"):
        rijen.append(("Verwachting verslagen", f"{f['verslagen']}/{f['kwartalen']}", "kwartalen, telt niet mee"))
    if rijen:
        delen.append(f'<div class="fk-sec">Groei · {gw["groei"]:.0%}</div>{_tabel(rijen)}')
    # --- kwaliteit ---
    rijen = []
    marges = [f.get(f"marge_{m}") for m in MARGE_SCHAAL]
    if any(m is not None for m in marges):
        top = "/".join(f"{hi * 100:.0f}" for _, hi in MARGE_SCHAAL.values())
        rijen.append(("Marges bruto / oper. / netto",
                      "/".join("–" if m is None else f"{m * 100:.0f}" for m in marges) + "%", f"top = {top}%"))
    trends = [t for t in (f.get(f"marge_{m}_trend") for m in MARGE_SCHAAL) if t is not None]
    if trends:
        rijen.append(("Margetrend", f"{sum(t == 1 for t in trends)}/{len(trends)}", "stijgend t.o.v. vorig jaar"))
    if f.get("rendement_nu") is not None:
        rijen.append((_r("ROE", "rendement op eigen vermogen") if fin else _r("ROIC", "rendement op kapitaal"),
                      _p(f["rendement_nu"]), f"{ROIC_TOP:.0%} of hoger = top"))
    if f.get("r40") is not None:
        rijen.append((_r("Rule of 40", "software"), f"{f['r40'] * 100:.0f}",
                      f"groei {_p(f['r40_groei'])} + marge {_p(f['r40_marge'])}"))
    tests = "".join(_tests_html(titel, namen, f.get(sleutel)) for titel, namen, sleutel in (
        ("Piotroski F-score", PIOTROSKI_NAMEN, "piotroski"),
        *([] if f.get("r40") is not None else [("Mohanram G-score", MOHANRAM_NAMEN, "mohanram")])))
    if rijen or tests:
        delen.append(f'<div class="fk-sec">Kwaliteit · {gw["kwaliteit"]:.0%}</div>'
                     f'{_tabel(rijen) if rijen else ""}{tests}')
    # --- stabiliteit ---
    rijen = []
    p = f.get("piekfactor")
    if p is not None:
        rijen.append(("Winst nu t.o.v. gemiddelde", _maal(p), "stabiel rond 1×"))
        if p > STABIEL_TOT and f.get("winst_jr") is not None:
            verz = _lin(f["winst_jr"], -0.20, 0.0) / 100 * MAX_VERZACHTING
            rijen.append(("Verwachte winstgroei volgend jaar", _p(f["winst_jr"], 0, True),
                          f"piek {verz * 100:.0f}% verzacht" if verz else "geen verzachting"))
    elif f.get("gem_negatief"):
        rijen.append(("Winst nu t.o.v. gemiddelde", "–", "gemiddeld verlies"))
    if f.get("marge_spreiding") is not None:
        rijen.append(("Schommeling nettomarge", f"±{f['marge_spreiding'] * 100:.0f} pt",
                      f"rustig onder {MARGE_RUSTIG * 100:.0f} pt"))
    if f.get("verlies_maanden") is not None:
        rijen.append(("Maanden met verlies", f"{f['verlies_maanden']}/{f.get('maanden', 36)}", "afgelopen 3 jaar"))
    if rijen:
        delen.append(f'<div class="fk-sec">Stabiliteit · {gw["stabiliteit"]:.0%}</div>{_tabel(rijen)}')
    # --- veiligheid ---
    z = f.get("altman")
    if z is not None:
        oordeel = "veilig boven 3" if z > 2.99 else "grijs gebied 1,8–3" if z >= 1.81 else "verhoogd onder 1,8"
        delen.append(f'<div class="fk-sec">Veiligheid · {gw["veiligheid"]:.0%}</div>'
                     + _tabel([(_r("Altman Z-score", "faillissementsrisico"),
                                f"{z:.1f}".replace(".", ","), oordeel)]))
    elif fin:
        delen.append(f'<div class="fk-sec">Veiligheid · {gw["veiligheid"]:.0%}</div><div class="fk-voet">'
                     "Niet te meten bij banken en verzekeraars.</div>")
    return "".join(delen) or '<div class="fk-voet">Geen cijfers beschikbaar.</div>'


def _koers_tekst(ranking: pd.DataFrame, ticker: str) -> str:
    """Actuele koers uit de ranglijst: euro-aandelen in euro, al het andere in dollars
    (yen, Hongkongse dollars, ponden enz. omgerekend, met ≈ ervoor)."""
    if ranking is None or ranking.empty or "ticker" not in ranking:
        return ""
    r = ranking.loc[ranking["ticker"] == ticker]
    if r.empty:
        return ""
    valuta = fetch_meta(ticker)["valuta"]
    cur = "EUR" if valuta == "EUR" else "USD"
    v = r.iloc[0].get(f"prijs_{cur.lower()}")
    if v is None or pd.isna(v):
        return ""
    return ("" if valuta in ("EUR", "USD") else "≈ ") + format_price(float(v), cur)


def fund_kaart_html(rang: int, naam: str, f: dict, s: dict, mom, mf, koers: str = "") -> str:
    verwacht, _ = verwachte_groei(f)
    ing, teken = f.get("ingeprijsd"), f.get("ingeprijsd_teken", "")

    # ---- kop (altijd zichtbaar) ----
    eind = s.get("eind")
    fg, bg = KLEUR[_kleur_score(eind)]
    cirkel = (f'<div style="width:42px;height:42px;border-radius:50%;flex-shrink:0;display:flex;'
              f'align-items:center;justify-content:center;font-weight:700;color:{fg};background:{bg}">'
              f'{"–" if eind is None else f"{eind:.0f}"}</div>')
    mom_tekst = "" if mom is None else f" · 1 mnd {_pct_nl(mom, 1)}{' ↗' if mom > 0 else ' ↘'}"
    groeiregel = ""
    op_winst = " (op winst)" if f.get("ingeprijsd_basis") == "winst" else ""
    lab = s.get("dcf_label")
    if ing is not None and verwacht is not None and lab in LABEL_KLEUR:
        groeiregel = (f'<div style="font-size:0.8rem;margin-top:5px;opacity:0.85">Markt rekent op '
                      f'<b>{teken}{_p(ing, 0, True)}</b>{op_winst} · verwacht <b style="color:'
                      f'{KLEUR[LABEL_KLEUR[lab]][0]}">{_p(verwacht, 0, True)}</b> per jaar</div>')
    chips = []
    for deel, titel in (("waarde", "Waarde"), ("groei", "Groei"), ("kwaliteit", "Kwaliteit")):
        lab_ = s.get(f"{deel}_label")
        if lab_:
            chips.append(_chip(f"{titel}: {lab_}", LABEL_KLEUR[lab_]))
    if s.get("stabiliteit_label"):
        chips.append(_chip(f"Winst: {s['stabiliteit_label']}", LABEL_KLEUR[s["stabiliteit_label"]]))
    if s.get("veiligheid_label"):
        chips.append(_chip(s["veiligheid_label"].capitalize(), LABEL_KLEUR[s["veiligheid_label"]]))
    deelscores = "".join(
        f'<div><span>{titel}</span><b style="color:{KLEUR[_kleur_score(s.get(k))][0]}">'
        f'{"–" if s.get(k) is None else f"{s[k]:.0f}"}</b></div>' for k, titel in DEELSCORES)
    kop = (f'<div style="display:flex;align-items:center;gap:8px">'
           f'<span style="opacity:0.45;font-size:0.75rem;width:14px;flex-shrink:0">{rang}</span>'
           f'<div style="flex:1;min-width:0"><div style="display:flex;gap:6px;align-items:baseline">'
           f'<span style="font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">'
           f'{html.escape(naam)}</span>'
           + (f'<span style="font-size:0.85rem;white-space:nowrap;flex-shrink:0;opacity:0.8;'
              f'font-variant-numeric:tabular-nums">{html.escape(koers)}</span>' if koers else "")
           + f'</div><div style="font-size:0.78rem;opacity:0.6">'
           f'{html.escape(f["ticker"])}{mom_tekst}</div></div>{cirkel}'
           f'<span class="fk-pijl" style="opacity:0.45;font-size:0.8rem">▾</span></div>'
           f'{groeiregel}<div style="display:flex;flex-wrap:wrap;gap:4px;margin-top:6px">{"".join(chips)}</div>'
           f'<div class="fk-ds">{deelscores}</div>')

    # ---- uitgeklapt: sterke punten, aandachtspunten, en daaronder de cijfers ----
    if f.get("fout") and len(f) <= 2:
        inhoud = f'<div class="fk-voet" style="margin-top:8px">Niet berekend: {html.escape(f["fout"])}</div>'
    else:
        sterk, let_op = punten(f, s)
        inhoud = (_punten_html("Sterke punten", sterk, "groen", "✓")
                  + _punten_html("Aandachtspunten", let_op, "geel", "⚠")
                  or '<div class="fk-voet">Geen opvallende punten.</div>')
        inhoud += (f'<details style="margin-top:6px"><summary style="font-size:0.78rem;opacity:0.6;'
                   f'text-align:center;padding:4px 0"><span class="fk-toon">Toon alle cijfers ▾</span>'
                   f'<span class="fk-verberg">Verberg cijfers ▴</span></summary>{cijfers_html(f, mf)}</details>')
    return (f'<div class="fk" style="border:1px solid rgba(128,128,128,0.22);border-radius:8px;'
            f'padding:8px 10px;margin-bottom:6px"><details><summary>{kop}</summary>'
            f'<div style="margin-top:6px;border-top:1px solid rgba(128,128,128,0.22)">{inhoud}</div>'
            f'</details></div>')


HOE_LEES_IK_DIT = f"""
**Eindscore (0–100)**: waarde {{w}}, kwaliteit {{k}}, groei {{g}}, stabiliteit {{s}}, veiligheid {{v}}. Op elk kaartje staan de vijf deelscores. Ontbreekt een onderdeel, dan tellen de andere naar verhouding zwaarder.

**Waarde**
- **Forward PEG** ({_pct_cfg(WAARDE_GEWICHTEN['peg'])} van waarde): Forward P/E gedeeld door de verwachte winstgroei volgend jaar (in procenten). Hoeveel je betaalt voor elke procent groei. {str(PEG_SCHAAL[0]).replace('.', ',')} of lager = 100 punten, {str(PEG_SCHAAL[1]).replace('.', ',')} of hoger = 0, lineair ertussen. Verwachten analisten minder winst, dan telt hij als 0
- **Forward P/E** ({_pct_cfg(WAARDE_GEWICHTEN['fpe'])}): koers ÷ verwachte winst volgend jaar. {FPE_SCHAAL[0]} of lager = 100, {FPE_SCHAAL[1]} of hoger = 0. Yahoo geeft hier geen historie van, daarom een vaste schaal
- **P/E** ({_pct_cfg(WAARDE_GEWICHTEN['kw'])}): koers ÷ winst van de laatste 12 maanden
- **Overnameprijs ÷ bedrijfswinst** ({_pct_cfg(WAARDE_GEWICHTEN['ev_ebit'])}, EV/EBIT): wat je betaalt om het hele bedrijf over te nemen (beurswaarde + schulden − kas), gedeeld door de winst uit de bedrijfsvoering
- **Koers ÷ vrije kasstroom** ({_pct_cfg(WAARDE_GEWICHTEN['p_fcf'])}, P/FCF): het geld dat overblijft na investeringen. Bij bedrijven die zwaar investeren tijdelijk vertekend
- **P/B**: koers ÷ boekwaarde, alleen bij banken en verzekeraars (vervangt dan de drie hierboven)

P/E, overnameprijs en vrije kasstroom worden vergeleken met elke maand van de afgelopen {WAARDE_HISTORIE_JAREN} jaar ('normaal' = de mediaan). De score is het percentage van die maanden waarin het aandeel duurder was dan nu.

Ter info, telt niet mee: **Normalized P/E** = koers ÷ de gemiddelde winst van de afgelopen jaren (Graham). Veel hoger dan de P/E betekent dat de winst nu tijdelijk hoog kan zijn. **Magic Formula** (Greenblatt) = rang binnen jouw lijst op goedkoop + rendabel.

**Groei**
- **Omzetgroei verwacht** ({_pct_cfg(GROEI_GEWICHTEN['omzet_verwacht'])}, analisten, volgend jaar) en **werkelijk** ({_pct_cfg(GROEI_GEWICHTEN['omzet_werkelijk'])}, per kwartaal t.o.v. een jaar eerder, gemiddeld over de laatste kwartalen): 0% of lager = 0 punten, {_pct_cfg(OMZETGROEI_TOP)} of hoger = 100
- **EPS-groei** (winst per aandeel) **verwacht** ({_pct_cfg(GROEI_GEWICHTEN['eps_verwacht'])}) en **werkelijk** ({_pct_cfg(GROEI_GEWICHTEN['eps_werkelijk'])}): 0% = 0 punten, {_pct_cfg(EPSGROEI_TOP)} of hoger = 100. Officiële GAAP-cijfers; van verlies naar winst telt als 100
- **Verwacht vs. ingeprijsd** ({_pct_cfg(GROEI_GEWICHTEN['dcf'])}): *ingeprijsd* = de jaarlijkse groei van de vrije kasstroom die de koers rechtvaardigt (reverse DCF: {DCF_RENDEMENT:.0%} rendement, {DCF_JAREN} jaar, daarna {_pct_cfg(DCF_EINDGROEI)}). Is de vrije kasstroom negatief, dan vanaf de winst (*op winst*). Verwacht hoger dan ingeprijsd = ruimte in de koers

**Kwaliteit**
- **Margeniveau** ({_pct_cfg(KWALITEIT_GEWICHTEN['margeniveau'])}): bruto 20% → 0 tot 75% → 100, operationeel 0% → 0 tot 65% → 100, netto 0% → 0 tot 55% → 100. De score is het gemiddelde van de drie
- **Margetrend** ({_pct_cfg(KWALITEIT_GEWICHTEN['margetrend'])}): stijgen de marges t.o.v. vorig jaar
- **ROIC** ({_pct_cfg(KWALITEIT_GEWICHTEN['roic'])}): bedrijfswinst na belasting ÷ (schuld + eigen vermogen); bij banken ROE. 0% = 0 punten, {ROIC_TOP:.0%} of hoger = 100
- **Piotroski F-score** ({_pct_cfg(KWALITEIT_GEWICHTEN['piotroski'])}): 9 tests of het bedrijf beter wordt dan vorig jaar. Tik erop voor de tests
- **Mohanram G-score** ({_pct_cfg(KWALITEIT_GEWICHTEN['mohanram'])}): rendabel, stabiel en investeert, met vaste drempels. Bij software vervangen door de **Rule of 40**: omzetgroei + vrije-kasstroommarge, 40 of meer is sterk

**Stabiliteit**: is de winst van nu normaal, of een piek of dal? Drie metingen: de winst nu gedeeld door de gemiddelde winst van de afgelopen jaren (rond 1× = stabiel, 2,5× of meer = piek), hoe sterk de nettomarge schommelt, en het aantal maanden met verlies. Verwachten analisten volgend jaar evenveel of meer winst, dan wordt de piekmeting tot de helft verzacht.

**Veiligheid: Altman Z-score** (faillissementsrisico). Boven 3 veilig, 1,8–3 grijs gebied, daaronder verhoogd.

Cyclische bedrijven (bv. chips, grondstoffen) lijken op het hoogtepunt van hun cyclus vaak goedkoop, omdat de winst dan tijdelijk hoog is. Let daar op bij het aandachtspunt "winst schommelt sterk".
"""


def _score_delen(f: dict) -> dict:
    """Per blok de losse onderdelen: [(naam, score 0-100 of None, gewicht binnen het blok)].
    Zelfde berekening als in scores(), maar met alle tussenstappen zichtbaar."""
    peg, krimp = forward_peg(f)
    hist = {k: (f[k]["goedkoper"] * 100 if isinstance(f.get(k), dict) and "goedkoper" in f[k] else None)
            for k in ("kw", "ev_ebit", "p_fcf", "p_b")}
    wg, gg, kg = WAARDE_GEWICHTEN, GROEI_GEWICHTEN, KWALITEIT_GEWICHTEN
    waarde = [("Forward PEG", 0.0 if krimp else _lin(peg, PEG_SCHAAL[1], PEG_SCHAAL[0]), wg["peg"]),
              ("Forward P/E", _lin(f.get("forward_kw"), FPE_SCHAAL[1], FPE_SCHAAL[0]), wg["fpe"]),
              ("P/E (historie)", hist["kw"], wg["kw"]),
              ("EV/EBIT (historie)", hist["ev_ebit"], wg["ev_ebit"]),
              ("P/FCF (historie)", hist["p_fcf"], wg["p_fcf"]),
              ("P/B (historie)", hist["p_b"], wg["p_b"])]
    verwacht, _ = verwachte_groei(f)
    ing = f.get("ingeprijsd")
    eps_w = _lin(f.get("eps_groei"), 0.0, EPSGROEI_TOP)
    if eps_w is None and f.get("eps_omslag"):
        eps_w = 100.0
    dcf = (_lin(verwacht - ing, -GROEI_BEREIK, GROEI_BEREIK)
           if ing is not None and verwacht is not None else None)
    groei = [("Omzetgroei verwacht", _lin(verwachte_omzetgroei(f), 0.0, OMZETGROEI_TOP), gg["omzet_verwacht"]),
             ("Omzetgroei werkelijk", _lin(f.get("omzetgroei"), 0.0, OMZETGROEI_TOP), gg["omzet_werkelijk"]),
             ("EPS-groei verwacht", _lin(f.get("winst_jr"), 0.0, EPSGROEI_TOP), gg["eps_verwacht"]),
             ("EPS-groei werkelijk", eps_w, gg["eps_werkelijk"]),
             ("Verwacht vs. ingeprijsd", dcf, gg["dcf"])]
    pg, pn = _telling(f.get("piotroski"))
    if f.get("r40") is not None:
        gk_naam, gk = "Rule of 40", _lin(f["r40"], 0.0, 0.40)
    else:
        gm, gn = _telling(f.get("mohanram"))
        gk_naam, gk = "Mohanram", (gm / gn * 100 if gn >= 4 else None)
    trends = [t for t in (f.get(f"marge_{m}_trend") for m in MARGE_SCHAAL) if t is not None]
    kwaliteit = [("Margeniveau", margeniveau(f), kg["margeniveau"]),
                 ("Piotroski", pg / pn * 100 if pn >= 5 else None, kg["piotroski"]),
                 (gk_naam, gk, kg["mohanram"]),
                 ("ROE" if f.get("financieel") else "ROIC", _lin(f.get("rendement_nu"), 0.0, ROIC_TOP), kg["roic"]),
                 ("Margetrend", 50 + 50 * sum(trends) / len(trends) if trends else None, kg["margetrend"])]
    return {"Waarde": waarde, "Groei": groei, "Kwaliteit": kwaliteit}


def _vinkjes(namen, tests) -> str:
    return ", ".join(f"{'✓' if t else '✗' if t is False else '?'} {n}" for n, t in zip(namen, tests or []))


def export_tekst(lijst: list, mf: dict, ranking, modus: str) -> str:
    """Portefeuille met posities, plus alle cijfers en tussenstappen van de aandelenanalyse."""
    nu = pd.Timestamp.now(tz="Europe/Amsterdam")
    korte_naam = {"kw": "P/E", "ev_ebit": "EV/EBIT", "p_fcf": "P/FCF", "p_b": "P/B"}
    regels = [
        f"AANDELENANALYSE - export {nu:%d-%m-%Y %H:%M}",
        f"Geanalyseerde lijst: {modus} ({len(lijst)} aandelen, gesorteerd op eindscore)",
        "Weging eindscore: " + ", ".join(f"{k} {v:.0%}" for k, v in SCORE_GEWICHTEN.items()),
        f"Forward PEG: {PEG_SCHAAL[0]} of lager = 100, {PEG_SCHAAL[1]} of hoger = 0. "
        f"Forward P/E: {FPE_SCHAAL[0]} of lager = 100, {FPE_SCHAAL[1]} of hoger = 0.",
        f"P/E, EV/EBIT, P/FCF (historie): score = % van de maanden in de afgelopen "
        f"{WAARDE_HISTORIE_JAREN} jaar waarin het aandeel duurder was dan nu.",
        f"Omzetgroei: 0% = 0, {OMZETGROEI_TOP:.0%} = 100. EPS-groei: 0% = 0, {EPSGROEI_TOP:.0%} = 100. "
        f"Marges top: bruto/oper./netto " + "/".join(f"{hi:.0%}" for _, hi in MARGE_SCHAAL.values()) + ".",
        "",
    ]

    # --- portefeuille ---------------------------------------------------------------
    posities = aandelen_posities(ranking) if ranking is not None and not ranking.empty else []
    regels.append("#" * 72)
    if posities:
        totaal = sum(p["waarde"] for p in posities)
        regels.append(f"MIJN PORTEFEUILLE (aandelen & ETF's) - totaal {format_price(totaal, 'EUR')}, "
                      f"{len(posities)} posities")
        regels.append("#" * 72)
        for p in posities:
            r = p["rij"]
            beweging = " | ".join(f"{lab} {_pct_nl(r[k], 1) if _getal(r.get(k)) else '–'}"
                                  for lab, k in AANDELEN_PERIODES)
            regels.append(f"- {r['naam']} ({p['ticker']}): {_aantal_nl(p['aantal'])} stuks x {hoofdprijs(r)} = "
                          f"{format_price(p['waarde'], 'EUR')} ({p['waarde'] / totaal * 100:.1f}%) | {beweging}")
        met_aantal = {p["ticker"] for p in posities}
        zonder = [t for t in in_bezit if t not in met_aantal and not is_crypto(t)]
        if zonder:
            regels.append("In portefeuille zonder ingevuld aantal: " + ", ".join(zonder))
    else:
        regels.append("MIJN PORTEFEUILLE: geen posities met aantallen gevonden.")
    regels.append("")

    # --- analyse per aandeel --------------------------------------------------------
    regels.append("#" * 72)
    regels.append("ANALYSE PER AANDEEL")
    regels.append("#" * 72)
    for i, (f, s, mom) in enumerate(lijst, 1):
        t = f["ticker"]
        eind = s.get("eind")
        bezit = "  [IN PORTEFEUILLE]" if t in in_bezit else ""
        regels.append("=" * 72)
        regels.append(f"#{i} {fetch_meta(t)['naam']} ({t}) - eindscore "
                      f"{'–' if eind is None else f'{eind:.0f}'}{bezit}")
        if f.get("fout") and len(f) <= 2:
            regels += [f"Niet berekend: {f['fout']}", ""]
            continue
        try:
            info = fetch_jaarcijfers(t)["info"]
            regels.append(f"Sector: {info.get('sector') or '–'} / {info.get('industry') or '–'}")
        except Exception:  # noqa: BLE001
            pass
        koers = _koers_tekst(ranking, t)
        regels.append(f"Koers: {koers or '–'}" + ("" if mom is None else f" | 1 mnd {_pct_nl(mom, 1)}")
                      + (f" | cijfers: {f['bron_nu']}" if f.get("bron_nu") else ""))
        regels.append("Deelscores: " + " | ".join(
            f"{titel} {'–' if s.get(k) is None else f'{s[k]:.0f}'}" for k, titel in DEELSCORES))
        labels = [f"{d} {s[f'{d}_label']}" for d in ("waarde", "groei", "kwaliteit", "stabiliteit",
                                                      "veiligheid") if s.get(f"{d}_label")]
        if labels:
            regels.append("Labels: " + ", ".join(labels))

        # scores per onderdeel, met het gewicht binnen het blok (na herschalen)
        regels.append("Scores per onderdeel (gewicht binnen blok):")
        for blok, onderdelen in _score_delen(f).items():
            tot = sum(gw for _, sc, gw in onderdelen if sc is not None)
            stukken = [f"{naam} {'–' if sc is None else f'{sc:.0f}'}"
                       + ("" if sc is None or not tot else f" ({gw / tot:.0%})")
                       for naam, sc, gw in onderdelen if not (sc is None and naam.startswith("P/B"))]
            regels.append(f"  {blok}: " + " | ".join(stukken))

        # waarde
        peg, krimp = forward_peg(f)
        w = [f"Forward PEG {'0 punten (winst krimpt)' if krimp else _komma(peg) if peg is not None else '–'}",
             f"Forward P/E {_maal(f.get('forward_kw'))}"]
        for k in ("kw", "ev_ebit", "p_fcf", "p_b"):
            v = f.get(k)
            if not isinstance(v, dict):
                continue
            if v["nu"] is None:
                w.append(f"{korte_naam[k]} {'verlies' if v['nu_verlies'] else '–'}")
            elif "goedkoper" in v:
                w.append(f"{korte_naam[k]} {_maal(v['nu'])} (normaal {_maal(v['normaal'])}, "
                         f"bereik {_maal(v['min'])}-{_maal(v['max'])}, "
                         f"{v['goedkoper'] * 100:.0f}% v.d. maanden duurder, {v['verlies']} mnd verlies)")
            else:
                w.append(f"{korte_naam[k]} {_maal(v['nu'])} (geen vergelijking, {v['verlies']} mnd verlies)")
        if f.get("kw_gem"):
            w.append(f"Normalized P/E {_maal(f['kw_gem'])} (gem. {f.get('winst_gem_jaren')} jaar)")
        if mf.get(t):
            w.append(f"Magic Formula #{mf[t][0]} van {mf[t][1]}")
        if f.get("reserve"):
            w.append("deels uit Yahoo-samenvatting: " + ", ".join(f["reserve"]))
        regels.append("Waarde: " + " | ".join(w))

        # groei
        g = [f"omzet verwacht volgend jaar {_p(f.get('omzet_jr'), 0, True)}",
             f"omzet dit jaar {_p(f.get('omzet_dit_jr'), 0, True)}",
             f"omzet volgend kwartaal {_p(f.get('omzet_kw'), 0, True)}",
             f"omzet werkelijk {_p(f.get('omzetgroei'), 0, True)} ({f.get('omzetgroei_bron') or '–'})",
             f"EPS verwacht volgend jaar {_p(f.get('winst_jr'), 0, True)}",
             f"EPS dit jaar {_p(f.get('winst_dit_jr'), 0, True)}",
             f"EPS volgend kwartaal {_p(f.get('winst_kw'), 0, True)}"]
        if f.get("eps_groei") is not None:
            g.append(f"EPS werkelijk {_p(f['eps_groei'], 0, True)} ({f.get('eps_groei_bron') or '–'})")
        elif f.get("eps_omslag"):
            g.append("EPS werkelijk: omslag van verlies naar winst")
        if f.get("ingeprijsd") is not None:
            g.append(f"ingeprijsd {f.get('ingeprijsd_teken', '')}{_p(f['ingeprijsd'], 0, True)} "
                     f"(op {f.get('ingeprijsd_basis', '–')}"
                     + (f", {f['ingeprijsd_reden']}" if f.get("ingeprijsd_reden") else "")
                     + f"; verwachting {s.get('dcf_label', '–')} dan ingeprijsd)")
        if f.get("kwartalen"):
            g.append(f"verwachting verslagen {f['verslagen']}/{f['kwartalen']} kwartalen")
        regels.append("Groei: " + " | ".join(g))

        # kwaliteit
        mn = margeniveau(f)
        marge_delen = []
        for m, (lo, hi) in MARGE_SCHAAL.items():
            sc = _lin(f.get(f"marge_{m}"), lo, hi)
            trend = {1: "stijgend", 0: "gelijk", -1: "dalend"}.get(f.get(f"marge_{m}_trend"), "–")
            marge_delen.append(f"{m} {_p(f.get(f'marge_{m}'))} (score {'–' if sc is None else f'{sc:.0f}'}, {trend})")
        kw = ["marges: " + ", ".join(marge_delen) + f" -> margeniveau {'–' if mn is None else f'{mn:.0f}'}"]
        if f.get("rendement_nu") is not None:
            kw.append(f"{'ROE' if f.get('financieel') else 'ROIC'} {_p(f['rendement_nu'])} "
                      f"(bereik {_p(f.get('rendement_min'))} tot {_p(f.get('rendement_max'))})")
        if f.get("r40") is not None:
            kw.append(f"Rule of 40: {f['r40'] * 100:.0f} (groei {_p(f['r40_groei'])} + "
                      f"FCF-marge {_p(f['r40_marge'])})")
        regels.append("Kwaliteit: " + " | ".join(kw))
        if f.get("piotroski"):
            pg, pn = _telling(f["piotroski"])
            regels.append(f"  Piotroski {pg}/{pn}: " + _vinkjes(PIOTROSKI_NAMEN, f["piotroski"]))
        if f.get("mohanram"):
            gm, gn = _telling(f["mohanram"])
            regels.append(f"  Mohanram {gm}/{gn}: " + _vinkjes(MOHANRAM_NAMEN, f["mohanram"]))

        # stabiliteit en veiligheid
        sb = []
        if f.get("piekfactor") is not None:
            sb.append(f"winst nu {_maal(f['piekfactor'])} het gemiddelde")
            if s.get("verzachting"):
                sb.append(f"piek {s['verzachting'] * 100:.0f}% verzacht")
        elif f.get("gem_negatief"):
            sb.append("gemiddeld verlies")
        if f.get("marge_spreiding") is not None:
            sb.append(f"schommeling nettomarge ±{f['marge_spreiding'] * 100:.0f} pt")
        if f.get("verlies_maanden") is not None:
            sb.append(f"{f['verlies_maanden']}/{f.get('maanden', 36)} maanden verlies")
        if f.get("waarschuwingen"):
            sb.append("signalen: " + ", ".join(f["waarschuwingen"]))
        if sb:
            regels.append("Stabiliteit: " + " | ".join(sb))
        if f.get("altman") is not None:
            regels.append(f"Veiligheid: Altman Z {f['altman']:.1f}")
        elif f.get("financieel"):
            regels.append("Veiligheid: niet te meten (bank/verzekeraar)")

        sterk, let_op = punten(f, s)
        if sterk:
            regels.append("Sterke punten: " + "; ".join(t_ + (f" ({sub})" if sub else "") for t_, sub in sterk))
        if let_op:
            regels.append("Aandachtspunten: " + "; ".join(t_ + (f" ({sub})" if sub else "") for t_, sub in let_op))
        regels.append("")
    return "\n".join(regels)

def render_fundamenteel(tickers: list, weights: dict, modus: str):
    """Ranglijst van losse aandelen op de eindscore, met per aandeel uitklapbare details."""
    aandelen = [t for t in tickers if str(fetch_meta(t).get("soort") or "").upper() != "ETF"]
    if not aandelen:
        st.info("Geen losse aandelen in deze lijst (ETF's worden overgeslagen).")
        return
    if not st.toggle("Berekenen", key="fund_aan",
                     help="Haalt jaarcijfers en groeiverwachtingen op bij Yahoo (de eerste keer even "
                          "wachten, daarna 24 uur bewaard). Staat uit zodat de pagina snel blijft."):
        st.caption("Zet 'Berekenen' aan om de analyse te laden.")
        return

    with st.spinner("Jaarcijfers ophalen en doorrekenen…"):
        fund = [f or {"ticker": t, "fout": "onbekende fout"}
                for t, f in zip(aandelen, parallel(_fund_veilig, aandelen))]
        mom = [(m or {}).get("pct") for m in parallel(momentum_rij, aandelen)]

    mf = magic_formula([f for f in fund if "fout" not in f])
    try:  # actuele koersen uit hetzelfde gedeelde geheugen als de ranglijst (geen extra verzoeken)
        ranking, _, _, _ = laad_ranking(tickers, weights, modus == "watchlist")
    except Exception:  # noqa: BLE001
        ranking = None
    lijst = [(f, scores(f), m) for f, m in zip(fund, mom)]
    lijst.sort(key=lambda x: -1 if x[1]["eind"] is None else x[1]["eind"], reverse=True)

    st.caption("Tik op een aandeel voor de sterke punten en aandachtspunten. ETF's tellen niet mee.")
    st.markdown(FUND_CSS, unsafe_allow_html=True)
    st.markdown(RASTER.format("".join(
        fund_kaart_html(i + 1, fetch_meta(f["ticker"])["naam"], f, s, m, mf.get(f["ticker"]),
                        _koers_tekst(ranking, f["ticker"]))
        for i, (f, s, m) in enumerate(lijst))), unsafe_allow_html=True)
        st.download_button(
        "⬇️ Exporteer alle cijfers (.txt)", data=export_tekst(lijst, mf, ranking, modus),
        file_name=f"aandelenanalyse_{modus}_{pd.Timestamp.now(tz='Europe/Amsterdam'):%Y%m%d_%H%M}.txt",
        mime="text/plain", key="fund_export",
    )
    g = SCORE_GEWICHTEN
    if st.toggle("Hoe lees ik dit?", key="fund_uitleg"):
        st.markdown(HOE_LEES_IK_DIT.format(w=f"{g['waarde']:.0%}", k=f"{g['kwaliteit']:.0%}",
                                           g=f"{g['groei']:.0%}", s=f"{g['stabiliteit']:.0%}",
                                           v=f"{g['veiligheid']:.0%}"))


# Twee fragmenten die elk in hun eigen tempo verversen. Alleen de tickers van
# het gekozen tabblad worden opgehaald.
st.fragment(run_every=interval if auto else None)(render_live_boven)(
    lijst, weights, soort, modus
)
if weergave == "port_aandelen" and lijst:
    render_aantallen_editor(lijst)
if soort == "aandelen" and lijst:
    # Buiten de fragmenten: ververst niet elke paar seconden (slotkoersen volstaan)
    with st.expander("📊 Aandelenanalyse: waarde, groei, kwaliteit en veiligheid"):
        render_fundamenteel(lijst, weights, modus)
    with st.expander("📈 Fear & Greed naast S&P 500, VWRL en CNDX"):
        st.fragment(render_markt_fng_grafiek)(lijst)  # klikken ververst alleen de grafiek
if soort == "crypto":
    # Buiten de fragmenten: cycluskaart en grafiek verversen niet elke paar
    # seconden mee, zodat inzoomen blijft staan. De data wordt 6 uur bewaard.
    render_cyclus_kaart()
    with st.expander("📈 BTC-prijs, Fear & Greed en RSI (dagbasis)"):
        st.fragment(render_fng_grafiek)()  # klikken in de grafiek ververst alleen de grafiek
st.fragment(run_every=interval if auto else None)(render_live_onder)(
    lijst, weights, soort, modus, in_bezit
)


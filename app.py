#!/usr/bin/env python3
"""
Pairs Makas Bot (Tam Sürüm - 17 Parite, Giriş %3.5 / Çıkış %1.5 / Net +%1.0 Notional TP)
Strateji: Makas (oran sapması) %3.5'i geçince pozisyon aç.
          Net PNL +%1.0 notional'a ulaşırsa VEYA makas %1.5 altına inerse kapat.
"""

from datetime import datetime
import os
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

# --- 🔑 GÜVENLİK VE API AYARLARI ---
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
PROXY_URL = os.environ.get("PROXY_URL")

proxy_formatted = None
if PROXY_URL:
    proxy_formatted = (
        PROXY_URL
        if PROXY_URL.startswith("socks5://")
        else PROXY_URL.replace("socks5://", "socks5h://")
    )

PROXIES = (
    {"http": proxy_formatted, "https": proxy_formatted}
    if proxy_formatted
    else None
)


class PairsBotConfig:
    def __init__(self):
        self.TIMEFRAME = "1h"
        self.KALDIRAC = 5                    # Pair için muhafazakar kaldıraç
        self.BOT_CALISIYOR = True
        self.POLLING_PERIYODU = 20.0         # 19 coin için esnetilmiş saniye
        self.TARAMA_PERIYODU = 10.0

        # Komisyon ve risk limitleri
        self.TAKER_FEE_RATE = 0.0005         # Binance Futures taker komisyonu (%0.05)
        self.MAX_OPEN_PER_COIN = 1           # Aynı coini içeren max eşzamanlı açık pair
        self.MAX_TOPLAM_ACIK_PAIR = 4        # Aynı anda açık olabilecek toplam pair sınırı

        # Kelly ayarları
        self.KELLY_FRAKSIYON = 0.5           # Half-Kelly (daha güvenli)
        self.MIN_MARJIN = 40.0
        self.MAX_MARJIN_ORANI = 0.25         # Tek pair için max %25
        self.DINAMIK_MIN_ISLEM = 8
        self.DINAMIK_PENCERE = 40
        self.DINAMIK_BASLANGIC_MARJIN = 150.0

        # Makas ve TP strateji varsayılanları
        self.DEFAULT_WINDOW = 168            # 7 gün (saatlik)
        self.ENTRY_THRESH = 3.5              # % makas üstü giriş
        self.EXIT_THRESH = 1.5               # % makas altı çıkış
        self.DEFAULT_TP_NOTIONAL = 1.0       # +%1.0 notional net kâr (5x'te +%5.0 marjin)
        self.MAX_HOLD_BARS = 500             # Maksimum açık kalma süresi (saat)

        # İzlenen 17 pair
        # stop_loss ve take_profit değerleri NOTIONAL (marjin * kaldıraç) bazındadır.
        self.PAIRS = {
            "TRX/AVAX": {
                "name": "TRX/AVAX",
                "a": "TRXUSDT",
                "b": "AVAXUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 83.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "TRX/INJ": {
                "name": "TRX/INJ",
                "a": "TRXUSDT",
                "b": "INJUSDT",
                "window": 336,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 84.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "BTC/INJ": {
                "name": "BTC/INJ",
                "a": "BTCUSDT",
                "b": "INJUSDT",
                "window": 336,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 85.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "BNB/INJ": {
                "name": "BNB/INJ",
                "a": "BNBUSDT",
                "b": "INJUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 79.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "AVAX/INJ": {
                "name": "AVAX/INJ",
                "a": "AVAXUSDT",
                "b": "INJUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 80.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "XRP/ETH": {
                "name": "XRP/ETH",
                "a": "XRPUSDT",
                "b": "ETHUSDT",
                "window": 336,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "sabit_tam_kelly",
                "win_rate_pct": 74.0,
                "stop_loss": 7.0,
                "take_profit": 1.0,
            },
            "XRP/BTC": {
                "name": "XRP/BTC",
                "a": "XRPUSDT",
                "b": "BTCUSDT",
                "window": 336,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "sabit_tam_kelly",
                "win_rate_pct": 81.0,
                "stop_loss": 7.0,
                "take_profit": 1.0,
            },
            "LINK/BTC": {
                "name": "LINK/BTC",
                "a": "LINKUSDT",
                "b": "BTCUSDT",
                "window": 336,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "sabit_tam_kelly",
                "win_rate_pct": 85.0,
                "stop_loss": 7.0,
                "take_profit": 1.0,
            },
            "BNB/ETH": {
                "name": "BNB/ETH",
                "a": "BNBUSDT",
                "b": "ETHUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 70.0,
                "stop_loss": 7.0,
                "take_profit": 1.0,
            },
            "SOL/BTC": {
                "name": "SOL/BTC",
                "a": "SOLUSDT",
                "b": "BTCUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 72.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            # --- Yeni Eklenen Pariteler ---
            "FIL/FLOW": {
                "name": "FIL/FLOW",
                "a": "FILUSDT",
                "b": "FLOWUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 75.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "AXS/FLOW": {
                "name": "AXS/FLOW",
                "a": "AXSUSDT",
                "b": "FLOWUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 75.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "ETH/DOT": {
                "name": "ETH/DOT",
                "a": "ETHUSDT",
                "b": "DOTUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 75.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "NEAR/LTC": {
                "name": "NEAR/LTC",
                "a": "NEARUSDT",
                "b": "LTCUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 75.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "WIF/MKR": {
                "name": "WIF/MKR",
                "a": "WIFUSDT",
                "b": "MKRUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 75.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "ALGO/MKR": {
                "name": "ALGO/MKR",
                "a": "ALGOUSDT",
                "b": "MKRUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 75.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
            "MKR/LDO": {
                "name": "MKR/LDO",
                "a": "MKRUSDT",
                "b": "LDOUSDT",
                "window": 168,
                "entry_thresh": 3.5,
                "exit_thresh": 1.5,
                "kelly_modu": "dinamik_tam_kelly",
                "win_rate_pct": 75.0,
                "stop_loss": 8.0,
                "take_profit": 1.0,
            },
        }


config = PairsBotConfig()

# Tüm unique coinleri çıkar
ALL_SYMBOLS = sorted(
    list(
        {p["a"].lower() for p in config.PAIRS.values()}
        | {p["b"].lower() for p in config.PAIRS.values()}
    )
)

# 💰 SANAL CÜZDAN
sanal_cuzdan = {"nakit_usdt": 1000.0, "baslangic_sermaye": 1000.0}

# Her coin için piyasa verisi
piyasa_verileri: Dict[str, dict] = {
    sym: {"klines": [], "anlik_fiyat": 0.0, "hassasiyet": 4}
    for sym in ALL_SYMBOLS
}

# Her pair için pozisyon durumu
aktif_pozisyonlar: Dict[str, dict] = {
    pair_id: {
        "aktif": False,
        "yon": None,              # "LONG_RATIO" veya "SHORT_RATIO"
        "giris_makas": 0.0,
        "giris_ratio": 0.0,
        "giris_fiyat_a": 0.0,
        "giris_fiyat_b": 0.0,
        "marjin": 0.0,
        "giris_komisyon": 0.0,
        "kelly_oran": 0.0,
        "resmi_pnl": 0.0,
        "adet_a": 0.0,            # A coin adedi (işaretli)
        "adet_b": 0.0,            # B coin adedi (işaretli)
        "son_kapanis_mum_ts": None,
        "kapanmis_pnl_gecmisi": [],
        "giris_zamani": None,
    }
    for pair_id in config.PAIRS.keys()
}

data_lock = threading.Lock()


# ------------------------------------------------------------------
# Kelly hesaplama ve risk kontrolleri
# ------------------------------------------------------------------
def sabit_tam_kelly_marjin_hesapla(nakit_usdt: float, profile: dict) -> Tuple[float, float]:
    sl_pct = float(profile.get("stop_loss", 8.0))
    tp_pct = float(profile.get("take_profit", config.DEFAULT_TP_NOTIONAL))
    wr_pct = float(profile.get("win_rate_pct", 70.0))

    if sl_pct <= 0.0 or tp_pct <= 0.0 or nakit_usdt <= 0.0:
        return 0.0, 0.0

    p = max(0.0, min(1.0, wr_pct / 100.0))
    q = 1.0 - p
    b = tp_pct / sl_pct
    f_star = p - (q / b)

    if f_star <= 0.0:
        return 0.0, 0.0

    uygulanan_oran = min(f_star * config.KELLY_FRAKSIYON, config.MAX_MARJIN_ORANI)
    marjin = round(nakit_usdt * uygulanan_oran, 2)
    if marjin < config.MIN_MARJIN or marjin > nakit_usdt:
        return uygulanan_oran, 0.0
    return uygulanan_oran, marjin


def dinamik_tam_kelly_marjin_hesapla(
    nakit_usdt: float, kapanmis_pnl_gecmisi: List[float]
) -> Tuple[float, float]:
    if nakit_usdt <= 0.0:
        return 0.0, 0.0

    pencere = (
        kapanmis_pnl_gecmisi[-config.DINAMIK_PENCERE :]
        if config.DINAMIK_PENCERE
        else kapanmis_pnl_gecmisi
    )

    if len(pencere) < config.DINAMIK_MIN_ISLEM:
        marjin = min(config.DINAMIK_BASLANGIC_MARJIN, nakit_usdt * config.MAX_MARJIN_ORANI)
        marjin = round(marjin, 2) if marjin >= config.MIN_MARJIN else 0.0
        oran = round(marjin / nakit_usdt, 4) if marjin > 0.0 else 0.0
        return oran, marjin

    kazanclar = [float(p) for p in pencere if float(p) > 0.0]
    kayiplar = [abs(float(p)) for p in pencere if float(p) < 0.0]

    p = len(kazanclar) / len(pencere)
    q = 1.0 - p

    if not kazanclar or not kayiplar:
        marjin = min(config.DINAMIK_BASLANGIC_MARJIN, nakit_usdt * 0.10)
        marjin = round(marjin, 2) if marjin >= config.MIN_MARJIN else 0.0
        oran = round(marjin / nakit_usdt, 4) if marjin > 0.0 else 0.0
        return oran, marjin

    ort_kazanc = sum(kazanclar) / len(kazanclar)
    ort_kayip = sum(kayiplar) / len(kayiplar)
    b = ort_kazanc / ort_kayip if ort_kayip > 0.0 else 0.0

    if b <= 0.0:
        return 0.0, 0.0

    f_star = p - (q / b)
    if f_star <= 0.0:
        return 0.0, 0.0

    uygulanan_oran = min(f_star * config.KELLY_FRAKSIYON, config.MAX_MARJIN_ORANI)
    marjin = round(nakit_usdt * uygulanan_oran, 2)
    if marjin < config.MIN_MARJIN or marjin > nakit_usdt:
        return uygulanan_oran, 0.0
    return uygulanan_oran, marjin


def kelly_marjin_hesapla(
    nakit_usdt: float,
    profile: dict,
    kapanmis_pnl_gecmisi: Optional[List[float]] = None,
) -> Tuple[float, float]:
    if profile.get("kelly_modu") == "dinamik_tam_kelly":
        return dinamik_tam_kelly_marjin_hesapla(nakit_usdt, kapanmis_pnl_gecmisi or [])
    return sabit_tam_kelly_marjin_hesapla(nakit_usdt, profile)


def bot_aktif_mi() -> bool:
    with data_lock:
        return config.BOT_CALISIYOR


def bot_durumu_ayarla(durum: bool):
    with data_lock:
        config.BOT_CALISIYOR = durum


def toplam_varlik_hesapla() -> float:
    """data_lock altındayken çağrılmalıdır."""
    toplam = sanal_cuzdan["nakit_usdt"]
    for pos in aktif_pozisyonlar.values():
        if pos["aktif"]:
            toplam += pos["marjin"] + pos["resmi_pnl"]
    return toplam


def coin_maruziyet_uygun_mu(sym_a: str, sym_b: str) -> bool:
    """data_lock altındayken çağrılmalıdır. Toplam açık pair ve tek coin limitini kontrol eder."""
    toplam_acik = 0
    sayac_a = 0
    sayac_b = 0

    for pid, pos in aktif_pozisyonlar.items():
        if not pos["aktif"]:
            continue
        toplam_acik += 1
        p_cfg = config.PAIRS[pid]
        if p_cfg["a"] == sym_a or p_cfg["b"] == sym_a:
            sayac_a += 1
        if p_cfg["a"] == sym_b or p_cfg["b"] == sym_b:
            sayac_b += 1

    if toplam_acik >= config.MAX_TOPLAM_ACIK_PAIR:
        return False
    if sayac_a >= config.MAX_OPEN_PER_COIN or sayac_b >= config.MAX_OPEN_PER_COIN:
        return False
    return True


def net_pnl_hesapla(pos: dict, fiyat_a: float, fiyat_b: float) -> float:
    """Giriş ve tahmini çıkış komisyonları düşülmüş net PNL."""
    pnl_a = pos["adet_a"] * (fiyat_a - pos["giris_fiyat_a"])
    pnl_b = pos["adet_b"] * (fiyat_b - pos["giris_fiyat_b"])
    brut_pnl = pnl_a + pnl_b

    cikis_notional = (abs(pos["adet_a"]) * fiyat_a) + (abs(pos["adet_b"]) * fiyat_b)
    cikis_komisyon = cikis_notional * config.TAKER_FEE_RATE
    giris_komisyon = pos.get("giris_komisyon", 0.0)

    return brut_pnl - giris_komisyon - cikis_komisyon


# ------------------------------------------------------------------
# Veri çekme (Futures öncelikli)
# ------------------------------------------------------------------
def veri_guncelle_ve_klines_al():
    headers = {"User-Agent": "Mozilla/5.0"}
    api_endpoints = [
        "https://fapi.binance.com/fapi/v1/klines",
        "https://api.binance.com/api/v3/klines",
        "https://data-api.binance.vision/api/v3/klines",
    ]

    for symbol in ALL_SYMBOLS:
        symbol_upper = symbol.upper()
        k_res = None
        for base_url in api_endpoints:
            try:
                full_url = (
                    f"{base_url}?symbol={symbol_upper}"
                    f"&interval={config.TIMEFRAME}&limit=400"
                )
                response = requests.get(
                    full_url, headers=headers, proxies=PROXIES, timeout=12
                )
                if response.status_code == 200:
                    data = response.json()
                    if data and len(data) > 50:
                        k_res = data
                        break
            except Exception:
                continue

        if k_res:
            with data_lock:
                piyasa_verileri[symbol]["klines"] = k_res
                piyasa_verileri[symbol]["anlik_fiyat"] = float(k_res[-1][4])


def polling_veri_akis_dongusu():
    print("🔄 Pairs Polling Veri Akış Döngüsü Başlatıldı.")
    while True:
        try:
            veri_guncelle_ve_klines_al()
        except Exception as e:
            print(f"⚠️ Polling hata: {e}")
        time.sleep(config.POLLING_PERIYODU)


# ------------------------------------------------------------------
# Makas (spread) hesaplama - Timestamp eşleştirmeli
# ------------------------------------------------------------------
def makas_hesapla(pair_id: str) -> Optional[dict]:
    """
    Pair için zaman damgası hizalanmış güncel makas bilgisini döndürür.
    makas_pct = (ratio / rolling_mean - 1) * 100
    """
    profile = config.PAIRS[pair_id]
    sym_a = profile["a"].lower()
    sym_b = profile["b"].lower()
    window = int(profile.get("window", config.DEFAULT_WINDOW))

    with data_lock:
        klines_a = list(piyasa_verileri[sym_a]["klines"])
        klines_b = list(piyasa_verileri[sym_b]["klines"])
        fiyat_a = piyasa_verileri[sym_a]["anlik_fiyat"]
        fiyat_b = piyasa_verileri[sym_b]["anlik_fiyat"]

    if not klines_a or not klines_b or fiyat_a <= 0 or fiyat_b <= 0:
        return None

    map_a = {int(k[0]): float(k[4]) for k in klines_a}
    map_b = {int(k[0]): float(k[4]) for k in klines_b}
    ortak_ts = sorted(set(map_a.keys()) & set(map_b.keys()))

    if len(ortak_ts) < window + 2:
        return None

    son_ts_list = ortak_ts[-(window + 10) :]
    closes_a = np.array([map_a[ts] for ts in son_ts_list], dtype=float)
    closes_b = np.array([map_b[ts] for ts in son_ts_list], dtype=float)

    ratio = closes_a / (closes_b + 1e-12)
    roll_mean = pd.Series(ratio).rolling(window, min_periods=window).mean().values
    pct_dev = (ratio / (roll_mean + 1e-12) - 1.0) * 100.0

    if np.isnan(pct_dev[-1]):
        return None

    current_makas = float(pct_dev[-1])
    current_ratio = float(ratio[-1])
    abs_makas = abs(current_makas)
    current_mum_ts = son_ts_list[-1]

    return {
        "makas_pct": current_makas,
        "abs_makas": abs_makas,
        "ratio": current_ratio,
        "fiyat_a": fiyat_a,
        "fiyat_b": fiyat_b,
        "window": window,
        "mum_ts": current_mum_ts,
    }


# ------------------------------------------------------------------
# Telegram Bildirimleri ve Kontrol Paneli (HTML Fallback + Retry)
# ------------------------------------------------------------------
def _html_etiketleri_temizle(metin: str) -> str:
    return (
        metin.replace("<b>", "")
        .replace("</b>", "")
        .replace("<code>", "")
        .replace("</code>", "")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )


def telegram_bildir(mesaj: str, reply_markup=None):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    for deneme in range(2):
        try:
            data = {
                "chat_id": TELEGRAM_CHAT_ID,
                "text": mesaj,
                "parse_mode": "HTML",
            }
            if reply_markup:
                data["reply_markup"] = reply_markup

            resp = requests.post(url, json=data, proxies=PROXIES, timeout=10)
            if resp.status_code == 200:
                return

            # HTML parse hatası (400) alınırsa etiketsiz düz metin olarak gönder
            if resp.status_code == 400:
                fallback_data = {
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": _html_etiketleri_temizle(mesaj),
                }
                if reply_markup:
                    fallback_data["reply_markup"] = reply_markup
                requests.post(
                    url, json=fallback_data, proxies=PROXIES, timeout=10
                )
                return

            print(f"⚠️ Telegram API yanıt kodu ({resp.status_code}): {resp.text}")
        except Exception as e:
            print(f"❌ Telegram gönderim hatası (deneme {deneme + 1}): {e}")
            time.sleep(1.0)


def callback_yanitla(query_id, text=None):
    if not TELEGRAM_TOKEN or not query_id:
        return
    try:
        payload = {"callback_query_id": query_id}
        if text:
            payload["text"] = text
        requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/answerCallbackQuery",
            json=payload,
            proxies=PROXIES,
            timeout=5,
        )
    except Exception:
        pass


def konsol_ve_telegram_bildir(mesaj: str):
    temiz = _html_etiketleri_temizle(mesaj)
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {temiz}")
    telegram_bildir(mesaj)


def inline_menu_olustur():
    return {
        "inline_keyboard": [
            [
                {"text": "📊 Bot Durumu", "callback_data": "cmd_durum"},
                {"text": "💰 Cüzdan Bakiyesi", "callback_data": "cmd_bakiye"},
            ],
            [
                {"text": "▶️ Botu Başlat", "callback_data": "cmd_baslat"},
                {"text": "⏸️ Botu Durdur", "callback_data": "cmd_durdur"},
            ],
            [
                {"text": "📈 Makas Raporu", "callback_data": "cmd_makas"},
            ],
        ]
    }


def durum_raporu_metni() -> str:
    guncel_makas_bilgileri = {}
    for pair_id in config.PAIRS:
        guncel_makas_bilgileri[pair_id] = makas_hesapla(pair_id)

    with data_lock:
        durum_str = (
            "🟢 Pairs Makas Bot Aktif"
            if config.BOT_CALISIYOR
            else "🔴 Sistem Durduruldu"
        )
        nakit_bakiye = round(sanal_cuzdan["nakit_usdt"], 2)
        toplam_portfoy = round(toplam_varlik_hesapla(), 2)

        rapor = (
            f"⚙️ <b>Pairs Makas Bot Raporu</b>\n"
            f"• Sistem: {durum_str}\n"
            f"• Nakit Bakiye: <b>{nakit_bakiye}$</b>\n"
            f"• Toplam Varlık: <b>{toplam_portfoy}$</b>\n\n"
            f"⚡ <b>Açık İşlemler:</b>\n"
        )

        acik_var = False
        for pair_id, pos in aktif_pozisyonlar.items():
            if not pos["aktif"]:
                continue

            acik_var = True
            cfg = config.PAIRS[pair_id]
            name = cfg["name"]
            sym_a = cfg["a"].lower()
            sym_b = cfg["b"].lower()
            coin_a = cfg["a"].replace("USDT", "")
            coin_b = cfg["b"].replace("USDT", "")

            info = guncel_makas_bilgileri.get(pair_id)
            if info:
                anlik_a = info["fiyat_a"]
                anlik_b = info["fiyat_b"]
                su_anki_makas = info["makas_pct"]
                su_anki_ratio = info["ratio"]
            else:
                anlik_a = piyasa_verileri[sym_a]["anlik_fiyat"]
                anlik_b = piyasa_verileri[sym_b]["anlik_fiyat"]
                su_anki_ratio = (anlik_a / anlik_b) if anlik_b > 0 else 0.0
                su_anki_makas = pos["giris_makas"]

            giris_a = pos["giris_fiyat_a"]
            giris_b = pos["giris_fiyat_b"]
            giris_makas = pos["giris_makas"]
            giris_ratio = pos["giris_ratio"]

            pnl_a = pos["adet_a"] * (anlik_a - giris_a)
            pnl_b = pos["adet_b"] * (anlik_b - giris_b)
            net_pnl = net_pnl_hesapla(pos, anlik_a, anlik_b)
            pos["resmi_pnl"] = net_pnl

            marjin = pos["marjin"]
            poz_buyuklugu = round(marjin * config.KALDIRAC, 2)
            pnl_yuzde = (net_pnl / poz_buyuklugu * 100.0) if poz_buyuklugu > 0 else 0.0
            tp_hedef_pct = cfg.get("take_profit", config.DEFAULT_TP_NOTIONAL)
            tp_hedef_dolar = round(poz_buyuklugu * (tp_hedef_pct / 100.0), 2)

            makas_farki = su_anki_makas - giris_makas
            kapanan_makas = abs(giris_makas) - abs(su_anki_makas)
            hedef_makas = cfg.get("exit_thresh", config.EXIT_THRESH)
            cikisa_kalan = max(0.0, abs(su_anki_makas) - hedef_makas)
            ratio_fark_pct = (
                ((su_anki_ratio - giris_ratio) / giris_ratio) * 100.0
                if giris_ratio > 0
                else 0.0
            )

            yon_a = "LONG" if pos["adet_a"] > 0 else "SHORT"
            yon_b = "LONG" if pos["adet_b"] > 0 else "SHORT"
            pnl_isaret = "+" if net_pnl >= 0 else ""

            rapor += (
                f"• <b>{name}</b> | {pos['yon']} | Poz: <b>{poz_buyuklugu}$</b> | Marjin: {marjin}$\n"
                f"  ├─ <b>{coin_a} ({yon_a}):</b> Giriş <code>{giris_a}</code> → Şu an <code>{anlik_a}</code> ({pnl_a:+.2f}$)\n"
                f"  ├─ <b>{coin_b} ({yon_b}):</b> Giriş <code>{giris_b}</code> → Şu an <code>{anlik_b}</code> ({pnl_b:+.2f}$)\n"
                f"  ├─ <b>Makas Farkı:</b> Giriş <code>%{giris_makas:+.2f}</code> → Şu an <code>%{su_anki_makas:+.2f}</code> "
                f"(Değişim: <b>{makas_farki:+.2f}%</b> | Kapanan: <b>{kapanan_makas:+.2f}%</b> | Çıkışa kalan: %{cikisa_kalan:.2f})\n"
                f"  ├─ <b>Ratio Farkı:</b> <code>{giris_ratio:.6f}</code> → <code>{su_anki_ratio:.6f}</code> ({ratio_fark_pct:+.2f}%)\n"
                f"  ├─ <b>TP Hedefi:</b> <b>+%{tp_hedef_pct:.1f}</b> notional (<b>+{tp_hedef_dolar}$</b>)\n"
                f"  └─ <b>Şu Anki Net PNL:</b> <b>{pnl_isaret}{round(net_pnl, 3)}$</b> ({pnl_yuzde:+.2f}% notional)\n\n"
            )

        if not acik_var:
            rapor += "Açık pozisyon bulunmuyor."

        return rapor.strip()


def makas_raporu_metni() -> str:
    satirlar = ["📊 <b>Güncel Makas Durumu</b>\n"]
    for pair_id, cfg in config.PAIRS.items():
        info = makas_hesapla(pair_id)
        name = cfg["name"]
        if info is None:
            satirlar.append(f"• {name}: veri yok")
            continue
        m = info["makas_pct"]
        abs_m = info["abs_makas"]
        entry_t = cfg.get("entry_thresh", config.ENTRY_THRESH)
        exit_t = cfg.get("exit_thresh", config.EXIT_THRESH)
        emoji = "🔴" if abs_m >= entry_t else ("🟡" if abs_m >= exit_t else "🟢")
        satirlar.append(
            f"{emoji} {name}: <b>%{m:+.2f}</b> (abs %{abs_m:.2f})"
        )
    return "\n".join(satirlar)


def telegram_gelen_mesaj_dinleyici():
    offset = None
    while True:
        try:
            if not TELEGRAM_TOKEN:
                time.sleep(30)
                continue
            url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates"
            params = {"timeout": 10, "offset": offset}
            response = requests.get(
                url, params=params, proxies=PROXIES, timeout=15
            ).json()
            if response.get("ok") and response.get("result"):
                for update in response["result"]:
                    offset = update["update_id"] + 1
                    message = update.get("message")
                    if message and str(message.get("chat", {}).get("id")) == str(
                        TELEGRAM_CHAT_ID
                    ):
                        text = message.get("text", "")
                        if text == "/start":
                            telegram_bildir(
                                "🤖 <b>Pairs Makas Bot Kontrol Paneli Aktif!</b>\n"
                                f"Makas &gt; %{config.ENTRY_THRESH} giriş → "
                                f"TP +%{config.DEFAULT_TP_NOTIONAL} notional veya &lt; %{config.EXIT_THRESH} çıkış",
                                reply_markup=inline_menu_olustur(),
                            )

                    callback_query = update.get("callback_query")
                    if callback_query and str(
                        callback_query.get("message", {})
                        .get("chat", {})
                        .get("id")
                    ) == str(TELEGRAM_CHAT_ID):
                        query_id = callback_query.get("id")
                        data = callback_query.get("data", "")
                        callback_yanitla(query_id)

                        if data == "cmd_durum":
                            telegram_bildir(
                                durum_raporu_metni(),
                                reply_markup=inline_menu_olustur(),
                            )
                        elif data == "cmd_bakiye":
                            with data_lock:
                                nakit = round(sanal_cuzdan["nakit_usdt"], 2)
                                toplam = round(toplam_varlik_hesapla(), 2)
                                kz = toplam - sanal_cuzdan["baslangic_sermaye"]
                            p_str = f"+{round(kz, 2)}$" if kz >= 0 else f"{round(kz, 2)}$"
                            telegram_bildir(
                                f"💰 <b>Sanal Cüzdan Durumu</b>\n\n"
                                f"• Ana Para: <b>{sanal_cuzdan['baslangic_sermaye']}$</b>\n"
                                f"• Nakit Bakiye: <b>{nakit}$</b>\n"
                                f"• Toplam Varlık: <b>{toplam}$</b>\n"
                                f"• Net K/Z: <b>{p_str}</b>",
                                reply_markup=inline_menu_olustur(),
                            )
                        elif data == "cmd_baslat":
                            bot_durumu_ayarla(True)
                            telegram_bildir(
                                "🚀 Bot tarama döngüsü <b>aktif.</b>",
                                reply_markup=inline_menu_olustur(),
                            )
                        elif data == "cmd_durdur":
                            bot_durumu_ayarla(False)
                            telegram_bildir(
                                "⏸️ Bot tarama döngüsü <b>durduruldu.</b>",
                                reply_markup=inline_menu_olustur(),
                            )
                        elif data == "cmd_makas":
                            telegram_bildir(
                                makas_raporu_metni(),
                                reply_markup=inline_menu_olustur(),
                            )
        except Exception:
            time.sleep(5)


# ------------------------------------------------------------------
# Pozisyon aç / kapat
# ------------------------------------------------------------------
def pair_pozisyon_ac(
    pair_id: str,
    yon: str,
    makas_pct: float,
    ratio: float,
    fiyat_a: float,
    fiyat_b: float,
    marjin: float,
    kelly_oran: float,
) -> bool:
    """
    yon: "LONG_RATIO"  → Long A / Short B
         "SHORT_RATIO" → Short A / Long B
    """
    profile = config.PAIRS[pair_id]
    notional = marjin * config.KALDIRAC
    half = notional / 2.0
    giris_komisyon = notional * config.TAKER_FEE_RATE

    if yon == "LONG_RATIO":
        adet_a = +(half / fiyat_a)
        adet_b = -(half / fiyat_b)
    else:
        adet_a = -(half / fiyat_a)
        adet_b = +(half / fiyat_b)

    with data_lock:
        if aktif_pozisyonlar[pair_id]["aktif"]:
            return False
        if not coin_maruziyet_uygun_mu(profile["a"], profile["b"]):
            return False
        if sanal_cuzdan["nakit_usdt"] < marjin:
            return False

        sanal_cuzdan["nakit_usdt"] -= marjin
        aktif_pozisyonlar[pair_id].update(
            {
                "aktif": True,
                "yon": yon,
                "giris_makas": makas_pct,
                "giris_ratio": ratio,
                "giris_fiyat_a": fiyat_a,
                "giris_fiyat_b": fiyat_b,
                "marjin": marjin,
                "giris_komisyon": giris_komisyon,
                "kelly_oran": kelly_oran,
                "resmi_pnl": -(giris_komisyon * 2.0),
                "adet_a": adet_a,
                "adet_b": adet_b,
                "giris_zamani": datetime.now(),
            }
        )

    name = profile["name"]
    tp_pct = profile.get("take_profit", config.DEFAULT_TP_NOTIONAL)
    tp_dolar = round(notional * (tp_pct / 100.0), 2)
    konsol_ve_telegram_bildir(
        f"🚀 <b>{name} {yon} Açıldı!</b>\n"
        f"• Giriş Makas: <b>%{makas_pct:+.2f}</b>\n"
        f"• Ratio: {ratio:.6f}\n"
        f"• A: {fiyat_a} | B: {fiyat_b}\n"
        f"• Marjin: {marjin}$ | Poz: {round(notional, 2)}$ ({config.KALDIRAC}x)\n"
        f"• TP Hedefi: +%{tp_pct:.1f} notional (+{tp_dolar}$)\n"
        f"• Kelly: %{kelly_oran*100:.1f}"
    )
    return True


def pair_pozisyon_kapat(
    pair_id: str, neden: str, fiyat_a: float, fiyat_b: float, mum_ts: int
):
    with data_lock:
        pos = aktif_pozisyonlar[pair_id]
        if not pos["aktif"]:
            return

        resmi_pnl = net_pnl_hesapla(pos, fiyat_a, fiyat_b)
        marjin = pos["marjin"]

        sanal_cuzdan["nakit_usdt"] = max(
            0.0, sanal_cuzdan["nakit_usdt"] + marjin + resmi_pnl
        )

        pos["kapanmis_pnl_gecmisi"].append(round(resmi_pnl, 4))
        pos.update(
            {
                "aktif": False,
                "yon": None,
                "marjin": 0.0,
                "giris_komisyon": 0.0,
                "kelly_oran": 0.0,
                "resmi_pnl": 0.0,
                "adet_a": 0.0,
                "adet_b": 0.0,
                "son_kapanis_mum_ts": mum_ts,
                "giris_zamani": None,
            }
        )
        yeni_nakit = round(sanal_cuzdan["nakit_usdt"], 2)

    name = config.PAIRS[pair_id]["name"]
    konsol_ve_telegram_bildir(
        f"🔴 <b>{name} Kapatıldı!</b>\n"
        f"• Neden: <b>{neden}</b>\n"
        f"• Net PNL (Komisyon Dahil): <b>{round(resmi_pnl, 3)}$</b>\n"
        f"• İade Marjin: {marjin}$ | Yeni Nakit: {yeni_nakit}$"
    )


# ------------------------------------------------------------------
# Ana tarama döngüsü
# ------------------------------------------------------------------
def pairs_tarama_dongusu():
    print("🎯 Pairs Makas Tarama Döngüsü Başlatıldı.")
    while True:
        try:
            if not bot_aktif_mi():
                time.sleep(3.0)
                continue

            for pair_id, profile in config.PAIRS.items():
                info = makas_hesapla(pair_id)
                if info is None:
                    continue

                makas_pct = info["makas_pct"]
                abs_makas = info["abs_makas"]
                ratio = info["ratio"]
                fiyat_a = info["fiyat_a"]
                fiyat_b = info["fiyat_b"]
                mum_ts = info["mum_ts"]

                with data_lock:
                    pos = dict(aktif_pozisyonlar[pair_id])
                    nakit = sanal_cuzdan["nakit_usdt"]
                    kapanmis = list(
                        aktif_pozisyonlar[pair_id].get("kapanmis_pnl_gecmisi") or []
                    )

                # --- Açık pozisyon varsa çıkış kontrolü ---
                if pos["aktif"]:
                    resmi_pnl = net_pnl_hesapla(pos, fiyat_a, fiyat_b)
                    with data_lock:
                        aktif_pozisyonlar[pair_id]["resmi_pnl"] = resmi_pnl

                    # Notional bazlı net PNL yüzdesi
                    notional = pos["marjin"] * config.KALDIRAC
                    pnl_pct = (resmi_pnl / notional) * 100.0 if notional > 0 else 0.0

                    # 1) ÖNCELİK: Net +%1.0 Notional Take-Profit
                    tp_hedef = profile.get("take_profit", config.DEFAULT_TP_NOTIONAL)
                    if pnl_pct >= tp_hedef:
                        pair_pozisyon_kapat(
                            pair_id,
                            f"Take-Profit (Notional +{pnl_pct:.2f}%)",
                            fiyat_a,
                            fiyat_b,
                            mum_ts,
                        )
                        continue

                    # 2) Notional bazlı Stop-Loss
                    if pnl_pct <= -profile.get("stop_loss", 8.0):
                        pair_pozisyon_kapat(
                            pair_id,
                            f"Stop-Loss (Notional {pnl_pct:.2f}%)",
                            fiyat_a,
                            fiyat_b,
                            mum_ts,
                        )
                        continue

                    # 3) Makas çıkış eşiği (HTML güvenli '&lt;')
                    exit_thresh = profile.get("exit_thresh", config.EXIT_THRESH)
                    if abs_makas < exit_thresh:
                        pair_pozisyon_kapat(
                            pair_id,
                            f"Makas &lt; %{exit_thresh:.1f}",
                            fiyat_a,
                            fiyat_b,
                            mum_ts,
                        )
                        continue

                    # 4) MAX_HOLD_BARS zaman aşımı kontrolü
                    if pos.get("giris_zamani") is not None:
                        gecen_saat = (
                            datetime.now() - pos["giris_zamani"]
                        ).total_seconds() / 3600.0
                        if gecen_saat >= config.MAX_HOLD_BARS:
                            pair_pozisyon_kapat(
                                pair_id,
                                f"Zaman Aşımı ({int(gecen_saat)} saat)",
                                fiyat_a,
                                fiyat_b,
                                mum_ts,
                            )
                            continue

                    continue  # açıkken yeni giriş yok

                # --- Aynı mumda tekrar giriş engeli ---
                if (
                    pos.get("son_kapanis_mum_ts") is not None
                    and pos["son_kapanis_mum_ts"] == mum_ts
                ):
                    continue

                # --- Yeni giriş kontrolü ---
                entry_thresh = profile.get("entry_thresh", config.ENTRY_THRESH)
                if abs_makas >= entry_thresh:
                    with data_lock:
                        if not coin_maruziyet_uygun_mu(profile["a"], profile["b"]):
                            continue

                    yon = "SHORT_RATIO" if makas_pct > 0 else "LONG_RATIO"

                    kelly_oran, marjin = kelly_marjin_hesapla(
                        nakit, profile, kapanmis
                    )
                    if marjin <= 0 or nakit < marjin:
                        continue

                    pair_pozisyon_ac(
                        pair_id=pair_id,
                        yon=yon,
                        makas_pct=makas_pct,
                        ratio=ratio,
                        fiyat_a=fiyat_a,
                        fiyat_b=fiyat_b,
                        marjin=marjin,
                        kelly_oran=kelly_oran,
                    )

            time.sleep(config.TARAMA_PERIYODU)
        except Exception as e:
            print(f"⚠️ Tarama hatası: {e}")
            time.sleep(5.0)


# ------------------------------------------------------------------
# Periyodik konsol raporu (Thread-safe)
# ------------------------------------------------------------------
def periyodik_konsol_rapor_dongusu():
    while True:
        time.sleep(300)
        if not bot_aktif_mi():
            continue
        with data_lock:
            toplam = toplam_varlik_hesapla()
            nakit = round(sanal_cuzdan["nakit_usdt"], 2)
            acik_satirlar = []
            for pair_id, pos in aktif_pozisyonlar.items():
                if pos["aktif"]:
                    name = config.PAIRS[pair_id]["name"]
                    acik_satirlar.append(
                        f"  • {name} {pos['yon']} | Makas giriş: %{pos['giris_makas']:.2f} "
                        f"| Net PNL: {round(pos['resmi_pnl'], 3)}$"
                    )

        print(
            f"\n⏱️ [5dk Rapor] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )
        print(f"• Nakit: {nakit}$ | Toplam: {round(toplam, 2)}$")
        for satir in acik_satirlar:
            print(satir)
        print("-" * 45)


# ------------------------------------------------------------------
# Ana
# ------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("🎬 Pairs Makas Bot Başlatılıyor")
    print(
        f"   Strateji: Makas > %{config.ENTRY_THRESH} giriş → "
        f"TP +%{config.DEFAULT_TP_NOTIONAL} notional veya < %{config.EXIT_THRESH} çıkış"
    )
    print(f"   Pair sayısı: {len(config.PAIRS)}")
    print(f"   Ana para: {sanal_cuzdan['baslangic_sermaye']}$")
    print(f"   Kaldıraç: {config.KALDIRAC}x | Kelly fraksiyon: {config.KELLY_FRAKSIYON}")
    print(f"   Max coin başı pair: {config.MAX_OPEN_PER_COIN} | Max toplam pair: {config.MAX_TOPLAM_ACIK_PAIR}")
    print("=" * 60)

    for pid, p in config.PAIRS.items():
        print(
            f"  • {p['name']} | window={p['window']} | TP=+%{p['take_profit']} | WR≈%{p['win_rate_pct']}"
        )

    veri_guncelle_ve_klines_al()

    telegram_bildir(
        "🚀 <b>Pairs Makas Bot Başlatıldı!</b>\n"
        f"• Strateji: Makas &gt; %{config.ENTRY_THRESH} giriş → "
        f"TP +%{config.DEFAULT_TP_NOTIONAL} notional veya &lt; %{config.EXIT_THRESH} çıkış\n"
        f"• Pair sayısı: {len(config.PAIRS)}\n"
        f"• Ana Para: {sanal_cuzdan['baslangic_sermaye']}$\n"
        f"• Kaldıraç: {config.KALDIRAC}x",
        reply_markup=inline_menu_olustur(),
    )

    threading.Thread(target=polling_veri_akis_dongusu, daemon=True).start()

    if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
        threading.Thread(
            target=telegram_gelen_mesaj_dinleyici, daemon=True
        ).start()

    threading.Thread(target=periyodik_konsol_rapor_dongusu, daemon=True).start()
    pairs_tarama_dongusu()

from datetime import datetime
import os
import re
import threading
import time
import pandas as pd
import requests

# --- 🔑 GÜVENLİK VE API AYARLARI ---
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
PROXY_URL = os.environ.get("PROXY_URL")


def proxy_sozlugu_olustur(proxy_url: str | None):
  if not proxy_url:
    return None
  url = proxy_url.strip()
  if url.startswith("socks5://"):
    url = "socks5h://" + url[len("socks5://") :]
  return {"http": url, "https": url}


PROXIES = proxy_sozlugu_olustur(PROXY_URL)


class MultiBotConfig:

  def __init__(self):
    self.TIMEFRAME = "1h"
    self.KALDIRAC = 10
    self.BOT_CALISIYOR = True
    self.POLLING_PERIYODU = 20.0  # 50 coin için rate limit koruması

    # Sabit marjin ayarları (Kelly yok)
    self.MIN_MARJIN = 5.0
    self.MAX_MARJIN_ORANI = 0.15
    self.BASLANGIC_MARJIN = 15.0  # İlk pozisyon marjini

    # Reverse Scaling (Hedge)
    self.MAX_SCALE_LEVEL = 4  # 1x → 2x → 3x → 4x

    # Sadece Bollinger Band parametreleri (SMA)
    self.BB_LEN = 12
    self.BB_MULT = 1.2
    self.BB_OFFSET = 4
    self.TAKE_PROFIT = 1.0
    self.TOPLAM_TP_USDT = 1.5  # İki leg'in toplam PNL'si +1.5$ olunca hepsini kapat

    # En yüksek hacimli 50 coin (USDT pariteleri)
    self.PROFILES = {
        "btcusdt": {"name": "BTC", "qty_decimals": 3},
        "ethusdt": {"name": "ETH", "qty_decimals": 3},
        "solusdt": {"name": "SOL", "qty_decimals": 2},
        "xrpusdt": {"name": "XRP", "qty_decimals": 1},
        "dogeusdt": {"name": "DOGE", "qty_decimals": 0},
        "bnbusdt": {"name": "BNB", "qty_decimals": 2},
        "suiusdt": {"name": "SUI", "qty_decimals": 1},
        "adausdt": {"name": "ADA", "qty_decimals": 1},
        "trxusdt": {"name": "TRX", "qty_decimals": 0},
        "avaxusdt": {"name": "AVAX", "qty_decimals": 2},
        "linkusdt": {"name": "LINK", "qty_decimals": 2},
        "shibusdt": {"name": "SHIB", "qty_decimals": 0},
        "pepeusdt": {"name": "PEPE", "qty_decimals": 0},
        "ltcusdt": {"name": "LTC", "qty_decimals": 3},
        "bchusdt": {"name": "BCH", "qty_decimals": 3},
        "dotusdt": {"name": "DOT", "qty_decimals": 1},
        "nearusdt": {"name": "NEAR", "qty_decimals": 2},
        "uniusdt": {"name": "UNI", "qty_decimals": 2},
        "aptusdt": {"name": "APT", "qty_decimals": 1},
        "aaveusdt": {"name": "AAVE", "qty_decimals": 3},
        "wldusdt": {"name": "WLD", "qty_decimals": 1},
        "arbusdt": {"name": "ARB", "qty_decimals": 1},
        "opusdt": {"name": "OP", "qty_decimals": 1},
        "filusdt": {"name": "FIL", "qty_decimals": 1},
        "etcusdt": {"name": "ETC", "qty_decimals": 2},
        "atomusdt": {"name": "ATOM", "qty_decimals": 2},
        "xlmusdt": {"name": "XLM", "qty_decimals": 0},
        "hbarusdt": {"name": "HBAR", "qty_decimals": 0},
        "icpusdt": {"name": "ICP", "qty_decimals": 2},
        "injusdt": {"name": "INJ", "qty_decimals": 1},
        "rndrusdt": {"name": "RNDR", "qty_decimals": 1},
        "fetusdt": {"name": "FET", "qty_decimals": 0},
        "tiausdt": {"name": "TIA", "qty_decimals": 1},
        "seiusdt": {"name": "SEI", "qty_decimals": 0},
        "wifusdt": {"name": "WIF", "qty_decimals": 1},
        "bonkusdt": {"name": "BONK", "qty_decimals": 0},
        "flokiusdt": {"name": "FLOKI", "qty_decimals": 0},
        "algousdt": {"name": "ALGO", "qty_decimals": 1},
        "vetusdt": {"name": "VET", "qty_decimals": 0},
        "sandusdt": {"name": "SAND", "qty_decimals": 0},
        "manausdt": {"name": "MANA", "qty_decimals": 0},
        "ftmusdt": {"name": "FTM", "qty_decimals": 0},
        "galausdt": {"name": "GALA", "qty_decimals": 0},
        "runeusdt": {"name": "RUNE", "qty_decimals": 1},
        "stxusdt": {"name": "STX", "qty_decimals": 1},
        "imxusdt": {"name": "IMX", "qty_decimals": 1},
        "grtusdt": {"name": "GRT", "qty_decimals": 0},
        "ldousdt": {"name": "LDO", "qty_decimals": 1},
        "mkrusdt": {"name": "MKR", "qty_decimals": 3},
        "pendleusdt": {"name": "PENDLE", "qty_decimals": 0},
    }


config = MultiBotConfig()

# 💰 SANAL CÜZDAN
sanal_cuzdan = {"nakit_usdt": 1000.0, "baslangic_sermaye": 1000.0}

piyasa_verileri = {}
# Her coin için birden fazla leg tutabilir (Hedge)
aktif_pozisyonlar = {}
son_islem_mum_ts = {}

for sym in config.PROFILES.keys():
  piyasa_verileri[sym] = {"klines": [], "anlik_fiyat": 0.0}
  aktif_pozisyonlar[sym] = []
  son_islem_mum_ts[sym] = None

data_lock = threading.Lock()
_last_error_log = {}
_last_skip_log = {}


def throttled_error_log(key: str, msg: str, interval_sec: float = 30.0):
  now = time.monotonic()
  last = _last_error_log.get(key, 0.0)
  if now - last >= interval_sec:
    _last_error_log[key] = now
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}")


def throttled_skip_bildir(key: str, msg: str, interval_sec: float = 900.0):
  """Atlanan işlemleri sadece konsola yazar (spam önlemeli)."""
  now = time.monotonic()
  last = _last_skip_log.get(key, 0.0)
  if now - last >= interval_sec:
    _last_skip_log[key] = now
    temiz_mesaj = re.sub(r"<[^>]+>", "", msg)
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {temiz_mesaj}")


def bot_aktif_mi():
  with data_lock:
    return config.BOT_CALISIYOR


def bot_durumu_ayarla(durum: bool):
  with data_lock:
    config.BOT_CALISIYOR = durum


def toplam_marjin(symbol: str) -> float:
  return sum(p["marjin"] for p in aktif_pozisyonlar.get(symbol, []))


def toplam_varlik_hesapla():
  toplam = sanal_cuzdan["nakit_usdt"]
  for legs in aktif_pozisyonlar.values():
    for p in legs:
      toplam += p["marjin"] + p.get("resmi_pnl", 0.0)
  return toplam


# --- 📊 VERİ ÇEKME ---
def veri_guncelle_ve_klines_al():
  headers = {"User-Agent": "Mozilla/5.0"}
  api_endpoints = [
      "https://api.binance.com/api/v3/klines",
      "https://data-api.binance.vision/api/v3/klines",
      "https://fapi.binance.com/fapi/v1/klines",
  ]

  for symbol in config.PROFILES.keys():
    symbol_upper = symbol.upper()
    k_res = None
    for base_url in api_endpoints:
      try:
        full_url = f"{base_url}?symbol={symbol_upper}&interval={config.TIMEFRAME}&limit=250"
        response = requests.get(
            full_url, headers=headers, proxies=PROXIES, timeout=10
        )
        if response.status_code == 200:
          data = response.json()
          if data and len(data) > 0:
            k_res = data
            break
      except Exception:
        continue

    if k_res:
      with data_lock:
        piyasa_verileri[symbol]["klines"] = k_res
        piyasa_verileri[symbol]["anlik_fiyat"] = float(k_res[-1][4])

    time.sleep(0.1)  # 50 coin için API rate-limit koruması


def polling_veri_akis_dongusu():
  print("🔄 Hedge Reverse Scaling (Sadece BB - 50 Coin) Polling Başlatıldı.")
  while True:
    try:
      veri_guncelle_ve_klines_al()
    except Exception as e:
      throttled_error_log("polling", f"⚠️ Polling hata: {e}")
    time.sleep(config.POLLING_PERIYODU)


# --- 🛠️ STRATEJİ ANALİZİ (Sadece Bollinger Band) ---
def strateji_analiz(symbol, v):
  candles = list(v["klines"])
  if not candles or len(candles) < 50:
    return "HOLD"

  df = pd.DataFrame(candles)
  df = df.iloc[:, :6]
  df.columns = ["open_time", "open", "high", "low", "close", "volume"]

  for col in ["open", "high", "low", "close"]:
    df[col] = df[col].astype(float)

  basis = df["close"].rolling(window=config.BB_LEN).mean()
  dev = config.BB_MULT * df["close"].rolling(window=config.BB_LEN).std(ddof=0)
  upper_band = (basis + dev).shift(config.BB_OFFSET)
  lower_band = (basis - dev).shift(config.BB_OFFSET)

  prev_close = df["close"].iloc[-3]
  curr_close = df["close"].iloc[-2]
  curr_upper = upper_band.iloc[-2]
  curr_lower = lower_band.iloc[-2]

  if pd.isna(curr_upper) or pd.isna(curr_lower):
    return "HOLD"

  long_condition = (prev_close <= curr_upper) and (curr_close > curr_upper)
  short_condition = (prev_close >= curr_lower) and (curr_close < curr_lower)

  if long_condition:
    return "BUY"
  elif short_condition:
    return "SELL"
  return "HOLD"


# --- 🎛️ BİLDİRİM ---
def telegram_bildir(mesaj, reply_markup=None):
  if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
    return
  try:
    data = {"chat_id": TELEGRAM_CHAT_ID, "text": mesaj, "parse_mode": "HTML"}
    if reply_markup:
      data["reply_markup"] = reply_markup
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        json=data,
        proxies=PROXIES,
        timeout=5,
    )
  except Exception as e:
    throttled_error_log("tg_send", f"❌ Telegram gönderim hatası: {e}")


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


def konsol_ve_telegram_bildir(mesaj):
  temiz_mesaj = re.sub(r"<[^>]+>", "", mesaj)
  print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {temiz_mesaj}")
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
      ]
  }


def durum_raporu_metni():
  with data_lock:
    durum_str = (
        "🟢 Hedge BB Bot Aktif" if config.BOT_CALISIYOR else "🔴 Sistem Durduruldu"
    )
    toplam_portfoy = toplam_varlik_hesapla()

    rapor = (
        f"⚙️ <b>Hedge Reverse Scaling (50 Coin - BB)</b>\n"
        f"• Sistem: {durum_str}\n"
        f"• Nakit: <b>{round(sanal_cuzdan['nakit_usdt'], 2)}$</b>\n"
        f"• Toplam Varlık: <b>{round(toplam_portfoy, 2)}$</b>\n\n"
        f"⚡ <b>Açık Leg'ler:</b>\n"
    )
    acik_var = False
    for sym, legs in aktif_pozisyonlar.items():
      if legs:
        acik_var = True
        coin_adi = config.PROFILES[sym]["name"]
        for p in legs:
          poz_usdt = round(p["adet"] * p["giris_fiyati"], 2)
          rapor += (
              f"• {coin_adi} | {p['yon']} | Scale:{p['scale_level']}x | "
              f"Poz:{poz_usdt}$ | Giriş:{p['giris_fiyati']} | "
              f"Marjin:{p['marjin']}$ | PNL:<b>{round(p.get('resmi_pnl',0),3)}$</b>\n"
          )
    if not acik_var:
      rapor += "Açık pozisyon yok."
    return rapor


def telegram_gelen_mesaj_dinleyici():
  offset = None
  session = requests.Session()
  while True:
    try:
      url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates"
      params = {"timeout": 20, "offset": offset}
      response = session.get(
          url, params=params, proxies=PROXIES, timeout=(10, 30)
      ).json()
      if response.get("ok") and response.get("result"):
        for update in response["result"]:
          offset = update["update_id"] + 1
          message = update.get("message")
          if message and str(message.get("chat", {}).get("id")) == str(
              TELEGRAM_CHAT_ID
          ):
            if message.get("text") == "/start":
              telegram_bildir(
                  "🤖 <b>Hedge BB Bot Paneli Aktif! (50 Coin)</b>",
                  reply_markup=inline_menu_olustur(),
              )

          callback_query = update.get("callback_query")
          if callback_query and str(
              callback_query.get("message", {}).get("chat", {}).get("id")
          ) == str(TELEGRAM_CHAT_ID):
            query_id = callback_query.get("id")
            data = callback_query.get("data", "")
            callback_yanitla(query_id)

            if data == "cmd_durum":
              telegram_bildir(
                  durum_raporu_metni(), reply_markup=inline_menu_olustur()
              )
            elif data == "cmd_bakiye":
              with data_lock:
                nakit = round(sanal_cuzdan["nakit_usdt"], 2)
                toplam = round(toplam_varlik_hesapla(), 2)
                kz = toplam - sanal_cuzdan["baslangic_sermaye"]
              p_str = f"+{round(kz,2)}$" if kz >= 0 else f"{round(kz,2)}$"
              telegram_bildir(
                  f"💰 <b>Sanal Cüzdan</b>\n"
                  f"• Ana Para: <b>{sanal_cuzdan['baslangic_sermaye']}$</b>\n"
                  f"• Nakit: <b>{nakit}$</b>\n"
                  f"• Toplam: <b>{toplam}$</b>\n"
                  f"• K/Z: <b>{p_str}</b>",
                  reply_markup=inline_menu_olustur(),
              )
            elif data == "cmd_baslat":
              bot_durumu_ayarla(True)
              telegram_bildir(
                  "🚀 Bot <b>aktif.</b>", reply_markup=inline_menu_olustur()
              )
            elif data == "cmd_durdur":
              bot_durumu_ayarla(False)
              telegram_bildir(
                  "⏸️ Bot <b>durduruldu.</b>", reply_markup=inline_menu_olustur()
              )
    except requests.exceptions.ConnectionError:
      session.close()
      session = requests.Session()
      time.sleep(3)
    except Exception as e:
      throttled_error_log("tg_poll", f"⚠️ Telegram hata: {e}")
      time.sleep(5)


# --- ⏰ 5 DAKİKALIK RAPOR ---
def periyodik_konsol_rapor_dongusu():
  while True:
    time.sleep(300)
    if bot_aktif_mi():
      with data_lock:
        nakit = round(sanal_cuzdan["nakit_usdt"], 2)
        toplam = round(toplam_varlik_hesapla(), 2)
        print(
            f"\n⏱️ [5dk Rapor] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )
        print(f"• Nakit: {nakit}$ | Toplam Varlık: {toplam}$")
        for sym, legs in aktif_pozisyonlar.items():
          if legs:
            coin = config.PROFILES[sym]["name"]
            for p in legs:
              print(
                  f" • {coin} {p['yon']} Scale:{p['scale_level']}x | "
                  f"Giriş:{p['giris_fiyati']} | Marjin:{p['marjin']}$ | PNL:{round(p.get('resmi_pnl',0),3)}$"
              )
        print("-" * 40)


# --- 🚀 TP & TOPLAM HEDGE TP TAKİP ---
def hizli_pozisyon_takip_dongusu():
  while True:
    try:
      if not bot_aktif_mi():
        time.sleep(1.0)
        continue

      with data_lock:
        semboller = list(aktif_pozisyonlar.keys())

      for symbol in semboller:
        with data_lock:
          legs_snapshot = [dict(p) for p in aktif_pozisyonlar[symbol]]
          v = dict(piyasa_verileri[symbol])
          profile = config.PROFILES[symbol]

        if not legs_snapshot:
          continue

        klines = v.get("klines") or []
        anlik = v.get("anlik_fiyat", 0.0)
        if not klines or anlik <= 0:
          continue

        son_mum = klines[-1]
        mum_high = float(son_mum[2])
        mum_low = float(son_mum[3])
        coin_adi = profile["name"]

        pnl_guncellemeleri = {}
        kapatilacaklar = []

        # 1) Tekil leg TP kontrolü
        for p in legs_snapshot:
          yon = p["yon"]
          giris = p["giris_fiyati"]
          adet = p["adet"]
          marjin = p["marjin"]

          if yon == "LONG":
            pnl = (anlik - giris) * adet
            en_iyi = ((mum_high - giris) / giris) * 100
          else:
            pnl = (giris - anlik) * adet
            en_iyi = ((giris - mum_low) / giris) * 100

          kapat = None
          if en_iyi >= config.TAKE_PROFIT:
            kapat = f"TP (+%{config.TAKE_PROFIT})"
            if yon == "LONG":
              cikis = max(anlik, giris * (1 + config.TAKE_PROFIT / 100))
              pnl = (cikis - giris) * adet
            else:
              cikis = min(anlik, giris * (1 - config.TAKE_PROFIT / 100))
              pnl = (giris - cikis) * adet

          if kapat:
            kapatilacaklar.append(
                (p["id"], yon, p["scale_level"], marjin, pnl, kapat)
            )
          else:
            pnl_guncellemeleri[p["id"]] = pnl

        # 2) İki leg (LONG ve SHORT) açıkken Toplam PNL >= +1.5$ ise hepsini kapat
        if len(legs_snapshot) >= 2:
          toplam_leg_pnl = 0.0
          gecici_pnller = {}
          for p in legs_snapshot:
            if p["yon"] == "LONG":
              p_pnl = (anlik - p["giris_fiyati"]) * p["adet"]
            else:
              p_pnl = (p["giris_fiyati"] - anlik) * p["adet"]
            toplam_leg_pnl += p_pnl
            gecici_pnller[p["id"]] = p_pnl

          if toplam_leg_pnl >= config.TOPLAM_TP_USDT:
            kapatilacaklar = [
                (
                    p["id"],
                    p["yon"],
                    p["scale_level"],
                    p["marjin"],
                    gecici_pnller[p["id"]],
                    f"TOPLAM HEDGE TP (+{round(toplam_leg_pnl, 2)}$)",
                )
                for p in legs_snapshot
            ]
            pnl_guncellemeleri = {}

        kapatilan_idler = {item[0] for item in kapatilacaklar}

        with data_lock:
          guncel_legs = []
          for leg in aktif_pozisyonlar[symbol]:
            if leg["id"] in kapatilan_idler:
              continue
            if leg["id"] in pnl_guncellemeleri:
              leg["resmi_pnl"] = pnl_guncellemeleri[leg["id"]]
            guncel_legs.append(leg)
          aktif_pozisyonlar[symbol] = guncel_legs

          for _, _, _, marjin, pnl, _ in kapatilacaklar:
            sanal_cuzdan["nakit_usdt"] += marjin + pnl

        for _, yon, scale_lvl, marjin, pnl, kapat in kapatilacaklar:
          konsol_ve_telegram_bildir(
              f"🟢 <b>{coin_adi} {yon} Kapatıldı</b> (Scale {scale_lvl}x)\n"
              f"• Neden: {kapat}\n"
              f"• PNL: <b>{round(pnl,3)}$</b> | İade Marjin: {marjin}$"
          )

      time.sleep(1.0)
    except Exception as e:
      throttled_error_log("tp", f"⚠️ TP takip hata: {e}")
      time.sleep(2.0)


# --- 🎯 SİNYAL TARAMA + HEDGE REVERSE SCALING ---
def multi_coin_tarama_dongusu():
  while True:
    try:
      if not bot_aktif_mi():
        time.sleep(2.0)
        continue

      for symbol, profile in config.PROFILES.items():
        with data_lock:
          v = dict(piyasa_verileri[symbol])

        klines = v.get("klines") or []
        anlik = v.get("anlik_fiyat", 0.0)
        if len(klines) < 2 or anlik <= 0:
          continue

        kapanmis_mum_ts = klines[-2][0]
        sinyal = strateji_analiz(symbol, v)
        if sinyal == "HOLD":
          continue

        coin_adi = profile["name"]
        qty_dec = int(profile.get("qty_decimals", 2))
        yon_str = "LONG" if sinyal == "BUY" else "SHORT"
        acilan_bilgi = None
        atlama_bilgi = None

        with data_lock:
          if son_islem_mum_ts.get(symbol) == kapanmis_mum_ts:
            continue

          legs = aktif_pozisyonlar[symbol]
          if any(p["yon"] == yon_str for p in legs):
            atlama_bilgi = (
                f"{symbol}_same_{yon_str}",
                f"⏭️ <b>{coin_adi} ({yon_str}) Atlandı</b>\n• Neden: Aynı yönde zaten açık pozisyon var.",
            )
          else:
            mevcut_scale = max((p["scale_level"] for p in legs), default=0)
            new_level = mevcut_scale + 1
            if new_level > config.MAX_SCALE_LEVEL:
              atlama_bilgi = (
                  f"{symbol}_max_scale",
                  f"⏭️ <b>{coin_adi} ({yon_str}) Atlandı</b>\n• Neden: Maksimum scale seviyesine ({config.MAX_SCALE_LEVEL}x) ulaşıldı.",
              )
            else:
              nakit = sanal_cuzdan["nakit_usdt"]
              toplam_m = toplam_marjin(symbol)
              max_sembol_marjin = (
                  sanal_cuzdan["baslangic_sermaye"] * config.MAX_MARJIN_ORANI
              )

              istenen_marjin = round(config.BASLANGIC_MARJIN * new_level, 2)
              if toplam_m + istenen_marjin > max_sembol_marjin:
                istenen_marjin = round(
                    max(0.0, max_sembol_marjin - toplam_m), 2
                )

              if istenen_marjin < config.MIN_MARJIN:
                atlama_bilgi = (
                    f"{symbol}_min_marjin",
                    f"⏭️ <b>{coin_adi} ({yon_str}) Atlandı</b>\n"
                    f"• Neden: Coin başı marjin limiti doldu (Kalan: {istenen_marjin}$, Min: {config.MIN_MARJIN}$).",
                )
              elif istenen_marjin > nakit:
                atlama_bilgi = (
                    f"{symbol}_no_cash",
                    f"⏭️ <b>{coin_adi} ({yon_str}) Atlandı</b>\n"
                    f"• Neden: Yetersiz nakit (Gereken: {istenen_marjin}$, Mevcut: {round(nakit, 2)}$).",
                )
              else:
                pozisyon_usdt = round(istenen_marjin * config.KALDIRAC, 2)
                qty = round(pozisyon_usdt / anlik, qty_dec)
                if qty <= 0:
                  atlama_bilgi = (
                      f"{symbol}_qty_zero",
                      f"⏭️ <b>{coin_adi} ({yon_str}) Atlandı</b>\n• Neden: Hesaplanan adet 0 çıktı (Fiyat: {anlik}).",
                  )
                else:
                  sanal_cuzdan["nakit_usdt"] -= istenen_marjin
                  yeni_leg = {
                      "id": f"{symbol}_{time.time_ns()}",
                      "yon": yon_str,
                      "adet": qty,
                      "giris_fiyati": anlik,
                      "marjin": istenen_marjin,
                      "scale_level": new_level,
                      "resmi_pnl": 0.0,
                      "acilis_ts": time.time(),
                  }
                  aktif_pozisyonlar[symbol].append(yeni_leg)
                  son_islem_mum_ts[symbol] = kapanmis_mum_ts
                  acilan_bilgi = (
                      yon_str,
                      new_level,
                      istenen_marjin,
                      pozisyon_usdt,
                      qty,
                      len(aktif_pozisyonlar[symbol]),
                  )

        if atlama_bilgi:
          skip_key, skip_msg = atlama_bilgi
          throttled_skip_bildir(skip_key, skip_msg)

        if acilan_bilgi:
          yon_str, new_level, istenen_marjin, pozisyon_usdt, qty, leg_sayisi = (
              acilan_bilgi
          )
          konsol_ve_telegram_bildir(
              f"🚀 <b>{coin_adi} {sinyal} Eklendi (Hedge)</b>\n"
              f"• Yön: {yon_str} | Scale: {new_level}x\n"
              f"• Fiyat: {anlik}\n"
              f"• Marjin: {istenen_marjin}$ | Pozisyon: {pozisyon_usdt}$\n"
              f"• Adet: {qty} | Toplam Açık Leg: {leg_sayisi}"
          )

      time.sleep(5.0)
    except Exception as e:
      throttled_error_log("scan", f"⚠️ Tarama hata: {e}")
      time.sleep(3.0)


# --- 🚀 ANA ---
if __name__ == "__main__":
  print("🎬 Hedge Reverse Scaling Bot (50 Coin - Bollinger Band) Başlatılıyor...")
  print("• Strateji: Sadece BB kırılımı (Length:12, Mult:1.2, Offset:4, SMA)")
  print("• Pozisyon: Hedge (ters sinyalde kapatmadan ekle, 1x→4x)")
  print(
      f"• İlk Marjin: {config.BASLANGIC_MARJIN}$ | Kaldıraç:"
      f" {config.KALDIRAC}x | Max Sembol Marjin:"
      f" %{int(config.MAX_MARJIN_ORANI * 100)}"
  )
  print(
      f"• Tekil TP: %{config.TAKE_PROFIT} | Toplam Hedge TP:"
      f" +{config.TOPLAM_TP_USDT}$"
  )
  print(f"• Toplam Coin Sayısı: {len(config.PROFILES)}")

  veri_guncelle_ve_klines_al()

  telegram_bildir(
      "🚀 <b>Hedge BB Bot Başlatıldı! (50 Coin)</b>\n"
      "• Sadece Bollinger Band (12, 1.2, Offset: 4, SMA)\n"
      "• Hedge Reverse Scaling (kapatmadan ekle)\n"
      f"• İlk Marjin: {config.BASLANGIC_MARJIN}$ | Scale 1x→4x | Max: %{int(config.MAX_MARJIN_ORANI * 100)}\n"
      f"• Tekil TP: %{config.TAKE_PROFIT} | Toplam Hedge TP: +{config.TOPLAM_TP_USDT}$\n"
      f"• Ana Para: {sanal_cuzdan['baslangic_sermaye']}$",
      reply_markup=inline_menu_olustur(),
  )

  threading.Thread(target=polling_veri_akis_dongusu, daemon=True).start()

  if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
    threading.Thread(target=telegram_gelen_mesaj_dinleyici, daemon=True).start()

  threading.Thread(target=periyodik_konsol_rapor_dongusu, daemon=True).start()
  threading.Thread(target=hizli_pozisyon_takip_dongusu, daemon=True).start()
  multi_coin_tarama_dongusu()

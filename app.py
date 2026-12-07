from datetime import datetime
import json
import math
import os
import threading
import time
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


class MultiBotConfig:

  def __init__(self):
    self.TIMEFRAME = "1h"
    self.KALDIRAC = 10
    self.BOT_CALISIYOR = True
    self.POLLING_PERIYODU = 10.0

    # Tam Kelly (1.0x) marjin ayarları (1000$ ana para uyumlu)
    self.KELLY_FRAKSIYON = 1.0
    self.MIN_MARJIN = 50.0
    self.MAX_MARJIN_ORANI = 0.50

    # Dinamik Tam Kelly pencere ve başlangıç marjini (10x'te 300$ marjin = 3000$ pozisyon)
    self.DINAMIK_MIN_ISLEM = 5
    self.DINAMIK_PENCERE = 30
    self.DINAMIK_BASLANGIC_MARJIN = 300.0

    # SOL dinamik tam kelly & XRP sabit tam kelly profilleri
    self.PROFILES = {
        "solusdt": {
            "name": "SOL",
            "kelly_modu": "dinamik_tam_kelly",
            "bb_len": 12,
            "bb_mult": 1.15,
            "use_squeeze": True,
            "squeeze_thresh": 0.20,
            "use_volume": True,
            "vol_len": 13,
            "vol_mult": 1.25,
            "stop_loss": 5.0,
            "take_profit": 2.0,
            "win_rate_pct": 80.0,
        },
        "xrpusdt": {
            "name": "XRP",
            "kelly_modu": "sabit_tam_kelly",
            "bb_len": 12,
            "bb_mult": 1.15,
            "use_squeeze": True,
            "squeeze_thresh": 0.10,
            "use_volume": True,
            "vol_len": 14,
            "vol_mult": 1.10,
            "stop_loss": 5.0,
            "take_profit": 5.0,
            "win_rate_pct": 55.0,
        },
    }


config = MultiBotConfig()

# 💰 SANAL CÜZDAN (1000$ ANA PARA)
sanal_cuzdan = {"nakit_usdt": 1000.0, "baslangic_sermaye": 1000.0}

piyasa_verileri = {
    "solusdt": {"klines": [], "anlik_fiyat": 0.0, "hassasiyet": 2},
    "xrpusdt": {"klines": [], "anlik_fiyat": 0.0, "hassasiyet": 2},
}

aktif_pozisyonlar = {
    "solusdt": {
        "aktif": False,
        "yon": None,
        "adet": 0.0,
        "giris_fiyati": 0.0,
        "marjin": 0.0,
        "kelly_oran": 0.0,
        "resmi_pnl": 0.0,
        "son_kapanis_mum_ts": None,
        "kapanmis_pnl_gecmisi": [],
    },
    "xrpusdt": {
        "aktif": False,
        "yon": None,
        "adet": 0.0,
        "giris_fiyati": 0.0,
        "marjin": 0.0,
        "kelly_oran": 0.0,
        "resmi_pnl": 0.0,
        "son_kapanis_mum_ts": None,
        "kapanmis_pnl_gecmisi": [],
    },
}

data_lock = threading.Lock()


def sabit_tam_kelly_marjin_hesapla( nakit_usdt: float, profile: dict ) -> tuple[float, float]:
  """Profildeki sabit win_rate_pct ve SL/TP oranıyla Tam Kelly (1.0x) marjinini döndürür."""
  sl_pct = float(profile.get("stop_loss", 0.0))
  tp_pct = float(profile.get("take_profit", 0.0))
  wr_pct = float(profile.get("win_rate_pct", 0.0))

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


def dinamik_tam_kelly_marjin_hesapla( nakit_usdt: float, kapanmis_pnl_gecmisi: list[float] ) -> tuple[float, float]:
  """Kapanmış işlemlerin gerçekleşen PnL serisine göre dinamik Tam Kelly (1.0x) marjinini döndürür."""
  if nakit_usdt <= 0.0:
    return 0.0, 0.0

  pencere = (
      kapanmis_pnl_gecmisi[-config.DINAMIK_PENCERE :]
      if config.DINAMIK_PENCERE
      else kapanmis_pnl_gecmisi
  )

  if len(pencere) < config.DINAMIK_MIN_ISLEM:
    marjin = min(
        config.DINAMIK_BASLANGIC_MARJIN, nakit_usdt * config.MAX_MARJIN_ORANI
    )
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


def kelly_marjin_hesapla( nakit_usdt: float, profile: dict, kapanmis_pnl_gecmisi: list[float] | None = None, ) -> tuple[float, float]:
  """Profildeki kelly_modu değerine göre Dinamik veya Sabit Tam Kelly marjini döndürür."""
  if profile.get("kelly_modu") == "dinamik_tam_kelly":
    return dinamik_tam_kelly_marjin_hesapla(
        nakit_usdt, kapanmis_pnl_gecmisi or []
    )
  return sabit_tam_kelly_marjin_hesapla(nakit_usdt, profile)


def bot_aktif_mi():
  with data_lock:
    return config.BOT_CALISIYOR


def bot_durumu_ayarla(durum: bool):
  with data_lock:
    config.BOT_CALISIYOR = durum


def toplam_varlik_hesapla():
  """Kilitli marjin ve anlık PNL dahil toplam sanal portföy değeri."""
  toplam = sanal_cuzdan["nakit_usdt"]
  for pos in aktif_pozisyonlar.values():
    if pos["aktif"]:
      toplam += pos["marjin"] + pos["resmi_pnl"]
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


def polling_veri_akis_dongusu():
  print("🔄 Çoklu Coin Polling Veri Akış Döngüsü Başlatıldı.")
  while True:
    try:
      veri_guncelle_ve_klines_al()
    except Exception as e:
      print(f"⚠️ Polling hata: {e}")
    time.sleep(config.POLLING_PERIYODU)


# --- 🛠️ STRATEJİ ANALİZİ ---
def strateji_analiz(symbol, v, profile):
  candles = list(v["klines"])
  if not candles or len(candles) < 50:
    return "HOLD"

  df = pd.DataFrame(candles)
  df = df.iloc[:, :6]
  df.columns = ["open_time", "open", "high", "low", "close", "volume"]

  for col in ["open", "high", "low", "close", "volume"]:
    df[col] = df[col].astype(float)

  vol_sma = df["volume"].rolling(window=profile["vol_len"]).mean()
  is_volume_ok = not profile["use_volume"] or (
      df["volume"].iloc[-2] > (vol_sma.iloc[-2] * profile["vol_mult"])
  )

  basis = df["close"].rolling(window=profile["bb_len"]).mean()
  dev = profile["bb_mult"] * df["close"].rolling(window=profile["bb_len"]).std(
      ddof=0
  )
  upper_band = basis + dev
  lower_band = basis - dev

  bb_width = (upper_band - lower_band) / basis.replace(0, float("nan"))
  is_squeezed = not profile["use_squeeze"] or (
      bb_width.iloc[-2] <= profile["squeeze_thresh"]
  )

  prev_close = df["close"].iloc[-3]
  curr_close = df["close"].iloc[-2]
  curr_upper = upper_band.iloc[-2]
  curr_lower = lower_band.iloc[-2]

  long_condition = (
      (prev_close <= curr_upper)
      and (curr_close > curr_upper)
      and is_squeezed
      and is_volume_ok
  )
  short_condition = (
      (prev_close >= curr_lower)
      and (curr_close < curr_lower)
      and is_squeezed
      and is_volume_ok
  )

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
    print(f"❌ Telegram gönderim hatası: {e}")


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
  temiz_mesaj = mesaj.replace("<b>", "").replace("</b>", "")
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
        "🟢 SOL Dinamik & XRP Sabit Tam Kelly Bot Aktif"
        if config.BOT_CALISIYOR
        else "🔴 Sistem Durduruldu"
    )
    toplam_portfoy = toplam_varlik_hesapla()

    rapor = (
        f"⚙️ <b>SOL Dinamik & XRP Sabit Tam Kelly Raporu</b>\n"
        f"• Sistem: {durum_str}\n"
        f"• Nakit Bakiye: <b>{round(sanal_cuzdan['nakit_usdt'], 2)}$</b>\n"
        f"• Toplam Varlık: <b>{round(toplam_portfoy, 2)}$</b>\n\n"
        f"⚡ <b>Açık İşlemler:</b>\n"
    )
    acik_var = False
    for sym, pos in aktif_pozisyonlar.items():
      if pos["aktif"]:
        acik_var = True
        coin_adi = config.PROFILES[sym]["name"]
        poz_usdt = round(pos["adet"] * pos["giris_fiyati"], 2)
        rapor += (
            f"• {coin_adi}USDT | {pos['yon']} | Poz: {poz_usdt}$"
            f" | Giriş: {pos['giris_fiyati']} | Marjin: {pos['marjin']}$"
            f" | PNL: <b>{round(pos['resmi_pnl'], 3)}$</b>\n"
        )

    if not acik_var:
      rapor += "Açık pozisyon bulunmuyor."
    return rapor


def telegram_gelen_mesaj_dinleyici():
  offset = None
  while True:
    try:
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
                  "🤖 <b>SOL Dinamik & XRP Sabit Tam Kelly Bot Paneli Aktif!</b>",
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
                toplam_varlik = round(toplam_varlik_hesapla(), 2)
                kar_zarar = (
                    toplam_varlik_hesapla() - sanal_cuzdan["baslangic_sermaye"]
                )
              p_str = (
                  f"+{round(kar_zarar, 2)}$"
                  if kar_zarar >= 0
                  else f"{round(kar_zarar, 2)}$"
              )
              telegram_bildir(
                  f"💰 <b>Sanal Cüzdan Durumu</b>\n\n"
                  f"• Ana Para: <b>{sanal_cuzdan['baslangic_sermaye']}$</b>\n"
                  f"• Nakit: <b>{nakit}$</b>\n"
                  f"• Toplam Varlık: <b>{toplam_varlik}$</b>\n"
                  f"• Toplam K/Z: <b>{p_str}</b>",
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
    except Exception:
      time.sleep(5)


# --- ⏰ 5 DAKİKALIK RAPOR ---
def periyodik_konsol_rapor_dongusu():
  while True:
    time.sleep(300)
    if bot_aktif_mi():
      with data_lock:
        toplam_portfoy = toplam_varlik_hesapla()
        nakit = round(sanal_cuzdan["nakit_usdt"], 2)
        poz_ozet = []
        for sym, pos in aktif_pozisyonlar.items():
          coin_adi = config.PROFILES[sym]["name"]
          if pos["aktif"]:
            poz_ozet.append(
                f"• {coin_adi} Açık: {pos['yon']} | Giriş: {pos['giris_fiyati']}"
                f" | Marjin: {pos['marjin']}$ | PNL: {round(pos['resmi_pnl'], 3)}$"
            )
          else:
            poz_ozet.append(f"• {coin_adi} Açık: Yok")

      print(
          "\n⏱️ [5 Dakikalık Konsol Raporu]"
          f" {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
      )
      print(f"• Nakit Bakiye: {nakit}$")
      print(f"• Toplam Varlık: {round(toplam_portfoy, 2)}$")
      for satir in poz_ozet:
        print(satir)
      print("-" * 40)


# --- 🚀 SL / TP TAKİP ---
def hizli_pozisyon_takip_dongusu():
  while True:
    try:
      if not bot_aktif_mi():
        time.sleep(1.0)
        continue

      with data_lock:
        islem_yapilacak_semboller = [
            s for s, p in aktif_pozisyonlar.items() if p["aktif"]
        ]

      for symbol in islem_yapilacak_semboller:
        with data_lock:
          v = dict(piyasa_verileri[symbol])
          pos = dict(aktif_pozisyonlar[symbol])
          profile = config.PROFILES[symbol]

        klines = v.get("klines") or []
        anlik_fiyat = v.get("anlik_fiyat", 0.0)
        if not klines or anlik_fiyat <= 0:
          continue

        son_mum = klines[-1]
        mum_high = float(son_mum[2])
        mum_low = float(son_mum[3])

        giris_fiyati = pos["giris_fiyati"]
        yon = pos["yon"]
        adet = pos["adet"]
        marjin = pos["marjin"]

        if yon == "LONG":
          fiyat_farki = anlik_fiyat - giris_fiyati
          en_iyi_pct = ((mum_high - giris_fiyati) / giris_fiyati) * 100
          en_kotu_pct = ((mum_low - giris_fiyati) / giris_fiyati) * 100
        else:
          fiyat_farki = giris_fiyati - anlik_fiyat
          en_iyi_pct = ((giris_fiyati - mum_low) / giris_fiyati) * 100
          en_kotu_pct = ((giris_fiyati - mum_high) / giris_fiyati) * 100

        resmi_pnl = fiyat_farki * adet

        with data_lock:
          aktif_pozisyonlar[symbol]["resmi_pnl"] = resmi_pnl

        kapatma_nedeni = None
        if en_kotu_pct <= -profile["stop_loss"]:
          kapatma_nedeni = f"Stop-Loss (-%{profile['stop_loss']})"
          if yon == "LONG":
            cikis_fiyati = min(
                anlik_fiyat, giris_fiyati * (1.0 - profile["stop_loss"] / 100.0)
            )
            resmi_pnl = (cikis_fiyati - giris_fiyati) * adet
          else:
            cikis_fiyati = max(
                anlik_fiyat, giris_fiyati * (1.0 + profile["stop_loss"] / 100.0)
            )
            resmi_pnl = (giris_fiyati - cikis_fiyati) * adet
        elif en_iyi_pct >= profile["take_profit"]:
          kapatma_nedeni = f"Take-Profit (+%{profile['take_profit']})"
          if yon == "LONG":
            cikis_fiyati = max(
                anlik_fiyat,
                giris_fiyati * (1.0 + profile["take_profit"] / 100.0),
            )
            resmi_pnl = (cikis_fiyati - giris_fiyati) * adet
          else:
            cikis_fiyati = min(
                anlik_fiyat,
                giris_fiyati * (1.0 - profile["take_profit"] / 100.0),
            )
            resmi_pnl = (giris_fiyati - cikis_fiyati) * adet

        if kapatma_nedeni:
          mevcut_mum_ts = son_mum[0]
          with data_lock:
            sanal_cuzdan["nakit_usdt"] += marjin + resmi_pnl
            aktif_pozisyonlar[symbol]["aktif"] = False
            aktif_pozisyonlar[symbol]["marjin"] = 0.0
            aktif_pozisyonlar[symbol]["kelly_oran"] = 0.0
            aktif_pozisyonlar[symbol]["resmi_pnl"] = 0.0
            aktif_pozisyonlar[symbol]["son_kapanis_mum_ts"] = mevcut_mum_ts
            aktif_pozisyonlar[symbol]["kapanmis_pnl_gecmisi"].append(
                round(resmi_pnl, 4)
            )
            yeni_nakit = round(sanal_cuzdan["nakit_usdt"], 2)

          coin_adi = profile["name"]
          konsol_ve_telegram_bildir(
              f"🔴 <b>{coin_adi} {yon} Kapatıldı!</b>\n"
              f"• Neden: <b>{kapatma_nedeni}</b>\n"
              f"• Net PNL: <b>{round(resmi_pnl, 3)}$</b>\n"
              f"• İade Marjin: {marjin}$ | Yeni Nakit: {yeni_nakit}$"
          )

      time.sleep(1.0)
    except Exception:
      time.sleep(2.0)


# --- 🎯 SİNYAL TARAMA ---
def multi_coin_tarama_dongusu():
  while True:
    try:
      if not bot_aktif_mi():
        time.sleep(2.0)
        continue

      for symbol, profile in config.PROFILES.items():
        with data_lock:
          if aktif_pozisyonlar[symbol]["aktif"]:
            continue
          v = dict(piyasa_verileri[symbol])
          son_kapanis_mum_ts = aktif_pozisyonlar[symbol].get(
              "son_kapanis_mum_ts"
          )
          kapanmis_pnl_gecmisi = list(
              aktif_pozisyonlar[symbol].get("kapanmis_pnl_gecmisi") or []
          )

        mevcut_mum_ts = v["klines"][-1][0] if v.get("klines") else None
        if (
            son_kapanis_mum_ts is not None
            and mevcut_mum_ts == son_kapanis_mum_ts
        ):
          continue

        sinyal = strateji_analiz(symbol, v, profile)
        anlik_fiyat = v.get("anlik_fiyat", 0.0)

        if sinyal != "HOLD" and anlik_fiyat > 0:
          with data_lock:
            nakit_anlik = sanal_cuzdan["nakit_usdt"]
            kelly_oran, marjin = kelly_marjin_hesapla(
                nakit_anlik, profile, kapanmis_pnl_gecmisi
            )
            if marjin <= 0.0 or nakit_anlik < marjin:
              continue

            pozisyon_usdt = round(marjin * config.KALDIRAC, 2)
            qty = round(pozisyon_usdt / anlik_fiyat, 2)

            if qty > 0:
              sanal_cuzdan["nakit_usdt"] -= marjin
              yon_str = "LONG" if sinyal == "BUY" else "SHORT"
              aktif_pozisyonlar[symbol].update({
                  "aktif": True,
                  "yon": yon_str,
                  "adet": qty,
                  "giris_fiyati": anlik_fiyat,
                  "marjin": marjin,
                  "kelly_oran": kelly_oran,
                  "resmi_pnl": 0.0,
              })
              coin_adi = profile["name"]
              mod_etiketi = (
                  "Dinamik Tam Kelly"
                  if profile.get("kelly_modu") == "dinamik_tam_kelly"
                  else "Sabit Tam Kelly"
              )
              konsol_ve_telegram_bildir(
                  f"🚀 <b>{coin_adi} {sinyal} Açıldı!</b>\n"
                  f"• Yön: {yon_str}\n"
                  f"• Fiyat: {anlik_fiyat}\n"
                  f"• Pozisyon: {pozisyon_usdt}$ ({config.KALDIRAC}x | Marjin: {marjin}$)\n"
                  f"• Mod: {mod_etiketi} (%{round(kelly_oran * 100, 1)})\n"
                  f"• Adet: {qty}"
              )

      time.sleep(5.0)
    except Exception:
      time.sleep(3.0)


# --- 🚀 ANA ---
if __name__ == "__main__":
  print(
      "🎬 SOL Dinamik & XRP Sabit Tam Kelly Polling Bot Başlatılıyor"
      " (1000$ Ana Para | Başlangıç 300$ Marjin / 3000$ Poz)..."
  )
  print(
      " SOL: Dinamik Tam Kelly (Başlangıç 300$ Marjin -> 3000$ Poz) |"
      " BB(12,1.15) Sq0.20 Vol(13,1.25) SL5.0% TP2.0%"
  )
  print(
      " XRP: Sabit Tam Kelly (WR55%, Kelly %10.0) |"
      " BB(12,1.15) Sq0.10 Vol(14,1.10) SL5.0% TP5.0%"
  )

  veri_guncelle_ve_klines_al()

  telegram_bildir(
      "🚀 <b>SOL Dinamik & XRP Sabit Tam Kelly Bot Başlatıldı!</b>\n"
      "• SOL: Dinamik Tam Kelly (Başlangıç 300$ Marjin / 3000$ Poz) | SL5% TP2%\n"
      "• XRP: Sabit Tam Kelly (%10.0) | SL5% TP5%\n"
      f"• Ana Para: {sanal_cuzdan['baslangic_sermaye']}$",
      reply_markup=inline_menu_olustur(),
  )

  threading.Thread(target=polling_veri_akis_dongusu, daemon=True).start()

  if TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
    threading.Thread(target=telegram_gelen_mesaj_dinleyici, daemon=True).start()

  threading.Thread(target=periyodik_konsol_rapor_dongusu, daemon=True).start()
  threading.Thread(target=hizli_pozisyon_takip_dongusu, daemon=True).start()
  multi_coin_tarama_dongusu()

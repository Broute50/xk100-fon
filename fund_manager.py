#!/usr/bin/env python3
"""
XK100 Şampiyonlar Fonu — Günlük Sanal Fon Yöneticisi & Mobil Web (PWA) Üreticisi.

Özellikler:
- Başlangıç Kasası     : 1,000,000.00 TL (1,000,000.0 adet pay -> 1.000000 TL birim pay fiyatı)
- Maksimum Açık Hisse  : Aynı anda en fazla 5 hisse (her boş slota kalan nakdin eşit payı)
- Komisyon             : %0.1 (BIST standart binde 1 alış/satış komisyonu)
- Hisse & Strateji     : 85 kârlı XK100 hissesi, her biri kendi Şampiyon Stratejisiyle (Grup 1..6)
- Bölünme Koruması     : Bedelsiz/temettü fiyat düzeltmelerinde açık pozisyon adet/maliyetini otomatik uyarlar
- Çıktı                : docs/index.html (GitHub Pages + Mobil Ana Ekran PWA uyumlu tek dosya web uygulaması)
"""

from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from backtest_all_6 import STRATEGY_NAMES, prepare_all_indicators, simulate_s5, simulate_standard

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PRICES_DIR = DATA_DIR / "prices"
FUND_DIR = BASE_DIR / "fund_data"
DOCS_DIR = BASE_DIR / "docs"

UNIVERSE_PATH = FUND_DIR / "champion_universe.json"
STATE_PATH = FUND_DIR / "fund_state.json"

INITIAL_CAPITAL = 1_000_000.0
INITIAL_UNITS = 1_000_000.0
MAX_SLOTS = 5
COMMISSION_RATE = 0.001  # %0.1


def analyze_stock_signals(df: pd.DataFrame, strat_no: int) -> pd.DataFrame:
    """
    Hissenin kendi Şampiyon Stratejisini (1..6) tüm geçmişte simüle ederek:
    - Hangi barlarda GERÇEK YENİ AL sinyali (nakitten pozisyona geçiş: green ▲ AL oku) oluştuğunu,
    - Hangi barlarda SAT ve Anomali sinyali oluştuğunu hesaplar.
    """
    ind = prepare_all_indicators(df)
    al_col = f"s{strat_no}Al"
    sat_col = f"s{strat_no}Sat"
    valid_col = "rsiEma150" if strat_no == 6 else "sma150"

    al_arr = ind[al_col].fillna(False).to_numpy(dtype=bool)
    sat_arr = ind[sat_col].fillna(False).to_numpy(dtype=bool)
    valid_arr = ind[valid_col].notna().to_numpy(dtype=bool)

    n = len(ind)
    virtual_in_pos = np.zeros(n, dtype=bool)
    fresh_buy = np.zeros(n, dtype=bool)
    fresh_sell = np.zeros(n, dtype=bool)

    in_p = False
    for i in range(n):
        if not valid_arr[i]:
            continue
        # Bir önceki barın sinyali bu barın başında pozisyon durumunu değiştirir (Pine Script birebir)
        if i > 0 and valid_arr[i - 1]:
            if (not in_p) and al_arr[i - 1]:
                in_p = True
            elif in_p and sat_arr[i - 1]:
                in_p = False

        virtual_in_pos[i] = in_p
        # Bu bar kapanışında oluşan YENİ sinyal (ertesi sabah açılışta emir doğuracak sinyal!)
        if (not in_p) and al_arr[i]:
            fresh_buy[i] = True
        elif in_p and sat_arr[i]:
            fresh_sell[i] = True

    ind["virtual_in_pos"] = virtual_in_pos
    ind["fresh_buy"] = fresh_buy
    ind["fresh_sell"] = fresh_sell
    return ind


def compute_3y_5y_benchmarks(ind: pd.DataFrame, strat_no: int, latest_ts: pd.Timestamp) -> Dict[str, Optional[float]]:
    """Seçili stratejinin son 3 yıllık ve son 5 yıllık Strateji Getirisi (%) ile Al-Tut Getirisini (%) hesaplar."""
    start_3y = pd.Timestamp(year=latest_ts.year - 3, month=latest_ts.month, day=min(latest_ts.day, 28))
    start_5y = pd.Timestamp(year=latest_ts.year - 5, month=latest_ts.month, day=min(latest_ts.day, 28))
    valid_col = "rsiEma150" if strat_no == 6 else "sma150"

    if strat_no == 5:
        r3 = simulate_s5(ind, start_3y)
        r5 = simulate_s5(ind, start_5y)
    else:
        r3 = simulate_standard(ind, f"s{strat_no}Al", f"s{strat_no}Sat", valid_col, start_3y)
        r5 = simulate_standard(ind, f"s{strat_no}Al", f"s{strat_no}Sat", valid_col, start_5y)

    return {
        "strat_3y": r3["Getiri (%)"] if r3 is not None else None,
        "altut_3y": r3["Al-Tut (%)"] if r3 is not None else None,
        "strat_5y": r5["Getiri (%)"] if r5 is not None else None,
        "altut_5y": r5["Al-Tut (%)"] if r5 is not None else None,
    }


def compute_radar_info(ind: pd.DataFrame, meta: Dict[str, Any], bench: Dict[str, Optional[float]]) -> Dict[str, Any]:
    """Son bar itibarıyla hissenin kendi şampiyon stratejisindeki sinyale yakınlık durumunu özetler."""
    last = ind.iloc[-1]
    prev = ind.iloc[-2] if len(ind) >= 2 else last
    close = float(last["Close"])
    prev_close = float(prev["Close"])
    daily_chg = ((close / prev_close) - 1.0) * 100.0 if prev_close > 0 else 0.0

    strat_no = int(meta["strateji_no"])
    sma10 = float(last["sma10"]) if pd.notna(last["sma10"]) else np.nan
    sma20 = float(last["sma20"]) if pd.notna(last["sma20"]) else np.nan
    sma50 = float(last["sma50"]) if pd.notna(last["sma50"]) else np.nan
    sma150 = float(last["sma150"]) if pd.notna(last["sma150"]) else np.nan
    rsi50 = float(last["rsi50"]) if pd.notna(last["rsi50"]) else np.nan
    ema150 = float(last["rsiEma150"]) if pd.notna(last["rsiEma150"]) else np.nan

    is_fresh_buy = bool(last["fresh_buy"])
    is_fresh_sell = bool(last["fresh_sell"])
    in_trend = bool(last["virtual_in_pos"])

    closeness_score = 0.0
    note = ""
    badge_type = "wait"  # "buy", "near", "trend", "wait"

    if is_fresh_buy:
        badge_type = "buy"
        closeness_score = 100.0
        note = "BU AKŞAM YENİ AL SİNYALİ OLUŞTU!"
    elif in_trend:
        badge_type = "trend"
        closeness_score = 40.0
        if is_fresh_sell:
            note = "Trend sonu: Bu akşam SAT sinyali verdi"
        else:
            dist150 = ((close / sma150) - 1.0) * 100.0 if sma150 > 0 else 0.0
            note = f"Trend içinde açık (SMA150 %{dist150:+.1f})"
    else:
        # Nakitte bekleyen hisse -> AL sinyaline ne kadar yakın?
        if strat_no == 6:
            if pd.notna(rsi50) and pd.notna(ema150):
                gap = ema150 - rsi50
                if ema150 > 50.0 and 0.0 <= gap <= 2.5:
                    badge_type = "near"
                    closeness_score = 92.0 - gap * 8.0
                    note = f"Çok Yakın: EMA150({ema150:.1f})>50, RSI50({rsi50:.1f}) kesişime {gap:.1f} puan"
                elif ema150 > 49.0 and 0.0 <= gap <= 5.0:
                    closeness_score = 65.0 - gap * 4.0
                    note = f"İzleniyor: RSI50={rsi50:.1f} / EMA150={ema150:.1f}"
                else:
                    closeness_score = 15.0
                    note = f"Beklemede: RSI50={rsi50:.1f} / EMA150={ema150:.1f}"
        elif strat_no in (4, 5):
            if pd.notna(sma150) and sma150 > 0:
                dist_pct = ((close / sma150) - 1.0) * 100.0
                if -3.5 <= dist_pct <= 0.0:
                    badge_type = "near"
                    closeness_score = 93.0 + dist_pct * 6.0
                    note = f"Çok Yakın: Fiyat SMA150'nin sadece %{abs(dist_pct):.1f} altında ({sma150:.2f} ₺)"
                elif 0.0 < dist_pct <= 4.0 and pd.notna(sma20) and pd.notna(sma50) and sma20 <= sma50:
                    gap20_50 = ((sma20 / sma50) - 1.0) * 100.0
                    if gap20_50 >= -2.5:
                        badge_type = "near"
                        closeness_score = 86.0 + gap20_50 * 4.0
                        note = f"Çok Yakın: Fiyat>SMA150, SMA20/50 kesişimine %{abs(gap20_50):.1f}"
                    else:
                        closeness_score = 55.0
                        note = f"Fiyat>SMA150, SMA20<SMA50 (%{gap20_50:.1f})"
                else:
                    closeness_score = max(5.0, 50.0 - abs(dist_pct))
                    note = f"SMA150 mesafesi: %{dist_pct:+.1f} ({sma150:.2f} ₺)"
        else:
            # Grup 1, 2, 3 (SMA Dizilimleri)
            checks = []
            if strat_no == 1 and pd.notna(sma10):
                checks.append(close > sma10)
            if strat_no in (1, 2) and pd.notna(sma10) and pd.notna(sma20):
                checks.append(sma10 > sma20)
            if pd.notna(sma20) and pd.notna(sma50):
                checks.append(sma20 > sma50)
            if pd.notna(sma50) and pd.notna(sma150):
                checks.append(sma50 > sma150)
            passed = sum(1 for c in checks if c)
            total_c = max(len(checks), 1)
            dist150 = ((close / sma150) - 1.0) * 100.0 if (pd.notna(sma150) and sma150 > 0) else -99.0
            if passed == total_c - 1 and dist150 > -3.0:
                badge_type = "near"
                closeness_score = 84.0
                note = f"Çok Yakın: {passed}/{total_c} dizilim şartı tamam (SMA150 %{dist150:+.1f})"
            else:
                closeness_score = (passed / total_c) * 55.0
                note = f"{passed}/{total_c} dizilim şartı sağlandı (SMA150 %{dist150:+.1f})"

    return {
        "sembol": meta["sembol"],
        "sirket": meta["sirket"],
        "sektor": meta["sektor"],
        "strateji_no": strat_no,
        "strateji_adi": meta["strateji_adi"],
        "oncelik_puani": meta["oncelik_puani"],
        "backtest_getiri": meta["backtest_getiri_yuzde"],
        "backtest_sharpe": meta["backtest_sharpe"],
        "strat_3y": bench["strat_3y"],
        "altut_3y": bench["altut_3y"],
        "strat_5y": bench["strat_5y"],
        "altut_5y": bench["altut_5y"],
        "fiyat": round(close, 2),
        "gunluk_degisim": round(daily_chg, 2),
        "sma150": round(sma150, 2) if pd.notna(sma150) else None,
        "rsi50": round(rsi50, 1) if pd.notna(rsi50) else None,
        "ema150": round(ema150, 1) if pd.notna(ema150) else None,
        "durum_tipi": badge_type,
        "yakinlik_puani": round(closeness_score, 1),
        "not": note,
    }


def create_initial_state(inception_date: str) -> Dict[str, Any]:
    return {
        "fund_name": "XK100 Şampiyonlar Fonu",
        "inception_date": inception_date,
        "last_processed_date": inception_date,
        "last_run_timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "initial_capital": INITIAL_CAPITAL,
        "total_units": INITIAL_UNITS,
        "max_slots": MAX_SLOTS,
        "commission_rate": COMMISSION_RATE,
        "cash": INITIAL_CAPITAL,
        "total_commission_paid": 0.0,
        "open_positions": {},
        "pending_orders": [],
        "closed_trades": [],
        "trade_events": [],
        "daily_checkins": [],
        "nav_history": [],
    }


def build_pending_orders_for_evening(
    day_ts: pd.Timestamp,
    state: Dict[str, Any],
    timelines: Dict[str, pd.DataFrame],
    universe_map: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Günün kapanış barına göre yarın sabah açılışta uygulanacak bekleyen emirleri çıkarır."""
    pending: List[Dict[str, Any]] = []
    open_pos: Dict[str, Any] = state["open_positions"]

    # 1) Açık pozisyonlardaki SAT veya Kısmi Satış sinyalleri
    projected_exits = 0
    for sym, pos in open_pos.items():
        ind = timelines.get(sym)
        if ind is None or day_ts not in ind.index:
            continue
        row = ind.loc[day_ts]
        strat_no = int(pos["strateji_no"])
        sat_col = f"s{strat_no}Sat"
        if bool(row[sat_col]):
            projected_exits += 1
            pending.append(
                {
                    "tip": "SAT",
                    "sembol": sym,
                    "sirket": pos["sirket"],
                    "strateji_adi": pos["strateji_adi"],
                    "sinyal_tarihi": day_ts.strftime("%Y-%m-%d"),
                    "referans_kapanis": round(float(row["Close"]), 2),
                    "aciklama": "Yarın sabah açılış fiyatından pozisyonun tamamı kapatılacak.",
                }
            )
        elif strat_no == 5 and (not pos.get("part_done", False)) and bool(row["anomaliHam"]):
            pending.append(
                {
                    "tip": "KISMİ SAT (%50 ANOMALİ)",
                    "sembol": sym,
                    "sirket": pos["sirket"],
                    "strateji_adi": pos["strateji_adi"],
                    "sinyal_tarihi": day_ts.strftime("%Y-%m-%d"),
                    "referans_kapanis": round(float(row["Close"]), 2),
                    "aciklama": "Anomali uyarısı nedeniyle yarın açılışta pozisyonun %50'si realize edilecek.",
                }
            )

    # 2) Yeni AL sinyali veren adaylar
    projected_available_slots = MAX_SLOTS - (len(open_pos) - projected_exits)
    buy_candidates: List[Tuple[float, str, float]] = []
    for sym, meta in universe_map.items():
        if sym in open_pos:
            continue
        ind = timelines.get(sym)
        if ind is None or day_ts not in ind.index:
            continue
        row = ind.loc[day_ts]
        if bool(row["fresh_buy"]):
            buy_candidates.append((float(meta["oncelik_puani"]), sym, float(row["Close"])))

    buy_candidates.sort(key=lambda x: x[0], reverse=True)
    for rank_idx, (score, sym, close_px) in enumerate(buy_candidates):
        meta = universe_map[sym]
        if rank_idx < projected_available_slots:
            pending.append(
                {
                    "tip": "AL",
                    "sembol": sym,
                    "sirket": meta["sirket"],
                    "strateji_adi": meta["strateji_adi"],
                    "sinyal_tarihi": day_ts.strftime("%Y-%m-%d"),
                    "referans_kapanis": round(close_px, 2),
                    "oncelik_puani": score,
                    "aciklama": f"Yarın sabah BIST açılış fiyatından 1/{MAX_SLOTS} slot bütçesiyle alınacak.",
                }
            )
        else:
            pending.append(
                {
                    "tip": "KONTENJAN DOLU (YEDEK AL)",
                    "sembol": sym,
                    "sirket": meta["sirket"],
                    "strateji_adi": meta["strateji_adi"],
                    "sinyal_tarihi": day_ts.strftime("%Y-%m-%d"),
                    "referans_kapanis": round(close_px, 2),
                    "oncelik_puani": score,
                    "aciklama": f"AL sinyali oluştu ancak {MAX_SLOTS}/{MAX_SLOTS} slot dolu olacağı için pas geçilecek.",
                }
            )

    return pending


def update_fund_ledger(reset: bool = False) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    FUND_DIR.mkdir(parents=True, exist_ok=True)
    if not UNIVERSE_PATH.exists():
        raise FileNotFoundError(f"Şampiyon hisse evreni bulunamadı: {UNIVERSE_PATH}")

    universe_list: List[Dict[str, Any]] = json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    universe_map: Dict[str, Dict[str, Any]] = {x["sembol"]: x for x in universe_list}

    timelines: Dict[str, pd.DataFrame] = {}
    all_dates_set = set()

    for sym, meta in universe_map.items():
        csv_p = PRICES_DIR / f"{sym}.csv"
        if not csv_p.exists():
            continue
        df = pd.read_csv(csv_p, parse_dates=["Date"], index_col="Date")
        if df.empty or len(df) < 155:
            continue
        df.index = pd.to_datetime(df.index).tz_localize(None)
        df = df.sort_index()
        ind = analyze_stock_signals(df, int(meta["strateji_no"]))
        timelines[sym] = ind
        all_dates_set.update(ind.index.tolist())

    if not all_dates_set:
        raise RuntimeError("Fiyat verisi okunamadı.")

    sorted_market_dates = sorted(all_dates_set)
    latest_market_ts = sorted_market_dates[-1]
    latest_date_str = latest_market_ts.strftime("%Y-%m-%d")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Her hisse için seçili stratejisinin güncel 3 Yıllık ve 5 Yıllık (Strateji % ve Al-Tut %) kazançlarını hesapla
    benchmarks_map: Dict[str, Dict[str, Optional[float]]] = {}
    for sym, ind in timelines.items():
        s_no = int(universe_map[sym]["strateji_no"])
        benchmarks_map[sym] = compute_3y_5y_benchmarks(ind, s_no, latest_market_ts)

    # İlk kurulum veya sıfırlama
    if reset or (not STATE_PATH.exists()):
        state = create_initial_state(latest_date_str)
        pending = build_pending_orders_for_evening(latest_market_ts, state, timelines, universe_map)
        state["pending_orders"] = pending

        buy_pend_cnt = sum(1 for p in pending if p["tip"] == "AL")
        pend_note = f" | Yarın açılış için {buy_pend_cnt} AL emri hazır!" if buy_pend_cnt > 0 else ""

        state["nav_history"].append(
            {
                "date": latest_date_str,
                "nav": round(INITIAL_CAPITAL, 2),
                "cash": round(INITIAL_CAPITAL, 2),
                "invested": 0.0,
                "unit_price": 1.0,
                "daily_return_pct": 0.0,
                "total_return_pct": 0.0,
                "open_slots": 0,
            }
        )
        state["daily_checkins"].append(
            {
                "tarih": latest_date_str,
                "kontrol_saati": now_str,
                "alim_yapildi_mi": "HAYIR (Fon Kuruluş Günü)",
                "satim_yapildi_mi": "HAYIR",
                "islem_ozeti": f"Fon 1.000.000 ₺ nakit ile kuruldu; 85 şampiyon hisse tarandı.{pend_note}",
                "dolu_slot": f"0 / {MAX_SLOTS}",
                "nakit_tl": round(INITIAL_CAPITAL, 2),
                "hisse_degeri_tl": 0.0,
                "toplam_fon_degeri_tl": round(INITIAL_CAPITAL, 2),
                "birim_pay_fiyati": 1.0,
                "gunluk_degisim_yuzde": 0.0,
                "toplam_getiri_yuzde": 0.0,
            }
        )
        STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        last_proc_ts = pd.Timestamp(state["last_processed_date"])

        new_days = [d for d in sorted_market_dates if d > last_proc_ts]

        if not new_days:
            # Aynı akşam tekrar çalıştırıldı -> Açık pozisyonların güncel kapanış değerlemesini ve bekleyen emirleri tazele
            open_pos = state["open_positions"]
            invested_val = 0.0
            for sym, pos in open_pos.items():
                ind = timelines.get(sym)
                if ind is not None and last_proc_ts in ind.index:
                    c_px = float(ind.loc[last_proc_ts, "Close"])
                    pos["son_fiyat"] = round(c_px, 4)
                    pos["guncel_deger_tl"] = round(float(pos["shares"]) * c_px, 2)
                    net_if_closed = pos.get("realized_partial_tl", 0.0) + float(pos["shares"]) * c_px - float(pos["initial_cost_tl"])
                    pos["net_kz_tl"] = round(net_if_closed, 2)
                    pos["net_kz_yuzde"] = round((net_if_closed / float(pos["initial_invested_tl"])) * 100.0, 2)
                    pos["tutma_gun"] = (last_proc_ts - pd.Timestamp(pos["giris_tarihi"])).days
                invested_val += float(pos.get("guncel_deger_tl", 0.0))

            total_nav = float(state["cash"]) + invested_val
            unit_px = total_nav / float(state["total_units"])
            total_ret = (total_nav / float(state["initial_capital"]) - 1.0) * 100.0
            prev_nav = float(state["nav_history"][-2]["nav"]) if len(state["nav_history"]) >= 2 else float(state["initial_capital"])
            daily_ret = (total_nav / prev_nav - 1.0) * 100.0 if prev_nav > 0 else 0.0

            state["pending_orders"] = build_pending_orders_for_evening(last_proc_ts, state, timelines, universe_map)
            state["last_run_timestamp"] = now_str

            if state["nav_history"]:
                state["nav_history"][-1].update(
                    {
                        "nav": round(total_nav, 2),
                        "cash": round(float(state["cash"]), 2),
                        "invested": round(invested_val, 2),
                        "unit_price": round(unit_px, 6),
                        "daily_return_pct": round(daily_ret, 2),
                        "total_return_pct": round(total_ret, 2),
                        "open_slots": len(open_pos),
                    }
                )
            if state["daily_checkins"]:
                state["daily_checkins"][-1]["kontrol_saati"] = now_str
                state["daily_checkins"][-1]["nakit_tl"] = round(float(state["cash"]), 2)
                state["daily_checkins"][-1]["hisse_degeri_tl"] = round(invested_val, 2)
                state["daily_checkins"][-1]["toplam_fon_degeri_tl"] = round(total_nav, 2)
                state["daily_checkins"][-1]["birim_pay_fiyati"] = round(unit_px, 6)
                state["daily_checkins"][-1]["gunluk_degisim_yuzde"] = round(daily_ret, 2)
                state["daily_checkins"][-1]["toplam_getiri_yuzde"] = round(total_ret, 2)

            STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            # Yeni işlem günlerini sırasıyla işle
            for day_ts in new_days:
                day_str = day_ts.strftime("%Y-%m-%d")
                prev_idx = sorted_market_dates.index(day_ts) - 1
                prev_ts = sorted_market_dates[prev_idx] if prev_idx >= 0 else day_ts

                open_pos = state["open_positions"]
                buys_today: List[str] = []
                sells_today: List[str] = []
                partials_today: List[str] = []
                skipped_today: List[str] = []

                # 0) Bölünme / Temettü fiyat düzeltmesi kontrolü (açık pozisyonlar için)
                for sym, pos in list(open_pos.items()):
                    ind = timelines.get(sym)
                    if ind is None or prev_ts not in ind.index:
                        continue
                    stored_last_px = float(pos.get("son_fiyat", 0.0))
                    adj_prev_px = float(ind.loc[prev_ts, "Close"])
                    if stored_last_px > 0 and adj_prev_px > 0:
                        ratio = adj_prev_px / stored_last_px
                        if abs(ratio - 1.0) > 0.003:
                            pos["giris_fiyati"] = round(float(pos["giris_fiyati"]) * ratio, 4)
                            pos["shares"] = float(pos["shares"]) / ratio
                            pos["son_fiyat"] = round(adj_prev_px, 4)

                # 1) Sabah Açılış: Önce SAT emirlerini gerçekleştir (nakit ve slot açılsın)
                for sym, pos in list(open_pos.items()):
                    ind = timelines.get(sym)
                    if ind is None or day_ts not in ind.index or prev_ts not in ind.index:
                        continue
                    strat_no = int(pos["strateji_no"])
                    sat_prev = bool(ind.loc[prev_ts, f"s{strat_no}Sat"])
                    open_px = float(ind.loc[day_ts, "Open"])
                    if sat_prev and open_px > 0:
                        gross = float(pos["shares"]) * open_px
                        comm = gross * COMMISSION_RATE
                        net_proc = gross - comm
                        state["cash"] = float(state["cash"]) + net_proc
                        state["total_commission_paid"] = float(state["total_commission_paid"]) + comm

                        total_received = float(pos.get("realized_partial_tl", 0.0)) + net_proc
                        net_pnl_tl = total_received - float(pos["initial_cost_tl"])
                        net_pnl_pct = (net_pnl_tl / float(pos["initial_invested_tl"])) * 100.0
                        hold_days = (day_ts - pd.Timestamp(pos["giris_tarihi"])).days

                        closed_rec = {
                            "sembol": sym,
                            "sirket": pos["sirket"],
                            "strateji_adi": pos["strateji_adi"],
                            "giris_tarihi": pos["giris_tarihi"],
                            "giris_fiyati": round(float(pos["giris_fiyati"]), 2),
                            "cikis_tarihi": day_str,
                            "cikis_fiyati": round(open_px, 2),
                            "yatirilan_tl": round(float(pos["initial_invested_tl"]), 2),
                            "net_kz_tl": round(net_pnl_tl, 2),
                            "net_kz_yuzde": round(net_pnl_pct, 2),
                            "tutma_gun": hold_days,
                        }
                        state["closed_trades"].append(closed_rec)
                        state["trade_events"].append(
                            {
                                "tarih": day_str,
                                "islem_tipi": "SATIM",
                                "sembol": sym,
                                "strateji": pos["strateji_adi"],
                                "fiyat": round(open_px, 2),
                                "tutar_tl": round(net_proc, 2),
                                "komisyon_tl": round(comm, 2),
                                "net_kz_tl": round(net_pnl_tl, 2),
                                "net_kz_yuzde": round(net_pnl_pct, 2),
                                "not": f"{hold_days} gün taşındı ({net_pnl_pct:+.2f}%)",
                            }
                        )
                        sells_today.append(f"{sym} ({net_pnl_pct:+.1f}%)")
                        del open_pos[sym]

                # 2) Grup 5 Kısmi Kâr (+%20 limit veya Anomali %50 satış)
                for sym, pos in list(open_pos.items()):
                    if int(pos["strateji_no"]) != 5 or pos.get("part_done", False):
                        continue
                    ind = timelines.get(sym)
                    if ind is None or day_ts not in ind.index or prev_ts not in ind.index:
                        continue
                    open_px = float(ind.loc[day_ts, "Open"])
                    high_px = float(ind.loc[day_ts, "High"])
                    anom_prev = bool(ind.loc[prev_ts, "anomaliHam"])
                    hedef_px = float(pos["giris_fiyati"]) * 1.20

                    fill_px = None
                    reason_txt = ""
                    if anom_prev and open_px > 0:
                        fill_px = open_px
                        reason_txt = "%50 Kısmi Satış (Anomali Uyarısı)"
                    elif high_px >= hedef_px:
                        fill_px = max(open_px, hedef_px)
                        reason_txt = "%50 Kısmi Kâr Al (+%20 Hedef)"

                    if fill_px is not None:
                        sell_sh = float(pos["shares"]) * 0.50
                        gross = sell_sh * fill_px
                        comm = gross * COMMISSION_RATE
                        net_proc = gross - comm
                        state["cash"] = float(state["cash"]) + net_proc
                        state["total_commission_paid"] = float(state["total_commission_paid"]) + comm
                        pos["shares"] = float(pos["shares"]) - sell_sh
                        pos["part_done"] = True
                        pos["realized_partial_tl"] = float(pos.get("realized_partial_tl", 0.0)) + net_proc
                        partials_today.append(f"{sym} (%50)")
                        state["trade_events"].append(
                            {
                                "tarih": day_str,
                                "islem_tipi": "KISMİ SATIM (%50)",
                                "sembol": sym,
                                "strateji": pos["strateji_adi"],
                                "fiyat": round(fill_px, 2),
                                "tutar_tl": round(net_proc, 2),
                                "komisyon_tl": round(comm, 2),
                                "net_kz_tl": round(net_proc - (float(pos["initial_cost_tl"]) * 0.5), 2),
                                "net_kz_yuzde": round(((fill_px / float(pos["giris_fiyati"])) - 1.0) * 100.0, 2),
                                "not": reason_txt,
                            }
                        )

                # 3) Sabah Açılış: Önceki kapanışta YENİ AL sinyali veren hisselerden boş slot kadar al
                buy_cands: List[Tuple[float, str]] = []
                for sym, meta in universe_map.items():
                    if sym in open_pos:
                        continue
                    ind = timelines.get(sym)
                    if ind is None or prev_ts not in ind.index or day_ts not in ind.index:
                        continue
                    if bool(ind.loc[prev_ts, "fresh_buy"]):
                        buy_cands.append((float(meta["oncelik_puani"]), sym))

                buy_cands.sort(key=lambda x: x[0], reverse=True)

                for score, sym in buy_cands:
                    meta = universe_map[sym]
                    ind = timelines[sym]
                    open_px = float(ind.loc[day_ts, "Open"])
                    if open_px <= 0:
                        continue
                    if len(open_pos) < MAX_SLOTS and float(state["cash"]) > 1000.0:
                        empty_slots = MAX_SLOTS - len(open_pos)
                        slot_budget = float(state["cash"]) / float(empty_slots)
                        invest_tl = slot_budget / (1.0 + COMMISSION_RATE)
                        comm = invest_tl * COMMISSION_RATE
                        total_cost = invest_tl + comm
                        sh = invest_tl / open_px

                        state["cash"] = max(0.0, float(state["cash"]) - total_cost)
                        state["total_commission_paid"] = float(state["total_commission_paid"]) + comm

                        b_info = benchmarks_map.get(sym, {})
                        open_pos[sym] = {
                            "sembol": sym,
                            "sirket": meta["sirket"],
                            "sektor": meta["sektor"],
                            "strateji_no": int(meta["strateji_no"]),
                            "strateji_adi": meta["strateji_adi"],
                            "strat_3y": b_info.get("strat_3y"),
                            "altut_3y": b_info.get("altut_3y"),
                            "strat_5y": b_info.get("strat_5y"),
                            "altut_5y": b_info.get("altut_5y"),
                            "giris_sinyal_tarihi": prev_ts.strftime("%Y-%m-%d"),
                            "giris_tarihi": day_str,
                            "giris_fiyati": round(open_px, 4),
                            "shares": sh,
                            "initial_invested_tl": round(invest_tl, 2),
                            "initial_cost_tl": round(total_cost, 2),
                            "realized_partial_tl": 0.0,
                            "part_done": False,
                            "son_fiyat": round(open_px, 4),
                            "guncel_deger_tl": round(invest_tl, 2),
                            "net_kz_tl": round(-comm, 2),
                            "net_kz_yuzde": -0.10,
                            "tutma_gun": 0,
                        }
                        buys_today.append(f"{sym} (@{open_px:.2f} ₺)")
                        state["trade_events"].append(
                            {
                                "tarih": day_str,
                                "islem_tipi": "ALIM",
                                "sembol": sym,
                                "strateji": meta["strateji_adi"],
                                "fiyat": round(open_px, 2),
                                "tutar_tl": round(invest_tl, 2),
                                "komisyon_tl": round(comm, 2),
                                "net_kz_tl": 0.0,
                                "net_kz_yuzde": 0.0,
                                "not": f"Slot {len(open_pos)}/{MAX_SLOTS} • Öncelik Puanı: {score:.2f}",
                            }
                        )
                    else:
                        skipped_today.append(sym)
                        state["trade_events"].append(
                            {
                                "tarih": day_str,
                                "islem_tipi": "PAS GEÇİLDİ (5/5 DOLU)",
                                "sembol": sym,
                                "strateji": meta["strateji_adi"],
                                "fiyat": round(open_px, 2),
                                "tutar_tl": 0.0,
                                "komisyon_tl": 0.0,
                                "net_kz_tl": 0.0,
                                "net_kz_yuzde": 0.0,
                                "not": f"AL sinyali geldi ancak {MAX_SLOTS}/{MAX_SLOTS} kontenjan dolu olduğu için alınmadı.",
                            }
                        )

                # 4) Akşam Kapanış Değerlemesi (Mark-to-Market)
                invested_val = 0.0
                for sym, pos in open_pos.items():
                    ind = timelines.get(sym)
                    c_px = float(ind.loc[day_ts, "Close"]) if (ind is not None and day_ts in ind.index) else float(pos["son_fiyat"])
                    pos["son_fiyat"] = round(c_px, 4)
                    mkt_val = float(pos["shares"]) * c_px
                    pos["guncel_deger_tl"] = round(mkt_val, 2)
                    net_kz = float(pos.get("realized_partial_tl", 0.0)) + mkt_val - float(pos["initial_cost_tl"])
                    pos["net_kz_tl"] = round(net_kz, 2)
                    pos["net_kz_yuzde"] = round((net_kz / float(pos["initial_invested_tl"])) * 100.0, 2)
                    pos["tutma_gun"] = (day_ts - pd.Timestamp(pos["giris_tarihi"])).days
                    invested_val += mkt_val

                prev_nav = float(state["nav_history"][-1]["nav"]) if state["nav_history"] else INITIAL_CAPITAL
                total_nav = float(state["cash"]) + invested_val
                unit_px = total_nav / float(state["total_units"])
                daily_ret = (total_nav / prev_nav - 1.0) * 100.0 if prev_nav > 0 else 0.0
                total_ret = (total_nav / float(state["initial_capital"]) - 1.0) * 100.0

                state["nav_history"].append(
                    {
                        "date": day_str,
                        "nav": round(total_nav, 2),
                        "cash": round(float(state["cash"]), 2),
                        "invested": round(invested_val, 2),
                        "unit_price": round(unit_px, 6),
                        "daily_return_pct": round(daily_ret, 2),
                        "total_return_pct": round(total_ret, 2),
                        "open_slots": len(open_pos),
                    }
                )

                alim_str = f"EVET ({', '.join(buys_today)})" if buys_today else "HAYIR"
                all_sells = sells_today + partials_today
                satim_str = f"EVET ({', '.join(all_sells)})" if all_sells else "HAYIR"

                parts_summary = []
                if buys_today:
                    parts_summary.append(f"{len(buys_today)} Alım: {', '.join(buys_today)}")
                if sells_today:
                    parts_summary.append(f"{len(sells_today)} Satım: {', '.join(sells_today)}")
                if partials_today:
                    parts_summary.append(f"Kısmi Kâr: {', '.join(partials_today)}")
                if skipped_today:
                    parts_summary.append(f"Kontenjan Dolu Pas: {', '.join(skipped_today)}")
                if not parts_summary:
                    parts_summary.append("Alım veya satım yapılmadı (Sinyal yok / mevcut pozisyonlar korunuyor).")

                state["daily_checkins"].append(
                    {
                        "tarih": day_str,
                        "kontrol_saati": now_str,
                        "alim_yapildi_mi": alim_str,
                        "satim_yapildi_mi": satim_str,
                        "islem_ozeti": " | ".join(parts_summary),
                        "dolu_slot": f"{len(open_pos)} / {MAX_SLOTS}",
                        "nakit_tl": round(float(state["cash"]), 2),
                        "hisse_degeri_tl": round(invested_val, 2),
                        "toplam_fon_degeri_tl": round(total_nav, 2),
                        "birim_pay_fiyati": round(unit_px, 6),
                        "gunluk_degisim_yuzde": round(daily_ret, 2),
                        "toplam_getiri_yuzde": round(total_ret, 2),
                    }
                )

                state["last_processed_date"] = day_str

            state["pending_orders"] = build_pending_orders_for_evening(latest_market_ts, state, timelines, universe_map)
            state["last_run_timestamp"] = now_str
            STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    # Mevcut açık pozisyonlara, bekleyen emirlere ve işlem kayıtlarına güncel 3Y/5Y verilerini ekle
    for sym, pos in state.get("open_positions", {}).items():
        if sym in benchmarks_map:
            pos.update(benchmarks_map[sym])
    for p_ord in state.get("pending_orders", []):
        sym = p_ord.get("sembol")
        if sym in benchmarks_map:
            p_ord.update(benchmarks_map[sym])
    for ev in state.get("trade_events", []):
        sym = ev.get("sembol")
        if sym in benchmarks_map and "strat_3y" not in ev:
            ev.update(benchmarks_map[sym])

    # 85 Şampiyon Hisse Canlı Radar Listesini Hazırla
    radar_rows: List[Dict[str, Any]] = []
    open_syms = set(state["open_positions"].keys())
    for sym, meta in universe_map.items():
        ind = timelines.get(sym)
        if ind is None or ind.empty:
            continue
        r_info = compute_radar_info(ind, meta, benchmarks_map.get(sym, {}))
        r_info["fonda_acik_mi"] = sym in open_syms
        radar_rows.append(r_info)

    radar_rows.sort(key=lambda x: (x["durum_tipi"] == "buy", x["yakinlik_puani"], x["oncelik_puani"]), reverse=True)
    return state, radar_rows


def render_pwa_files(state: Dict[str, Any], radar_rows: List[Dict[str, Any]]) -> Path:
    """GitHub Pages ve Mobil Ana Ekran (PWA) uyumlu docs/index.html, manifest ve ikonu üretir."""
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    # GitHub Pages Jekyll işlemesini devre dışı bırakmak için .nojekyll
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    icon_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0f172a"/>
      <stop offset="100%" stop-color="#1e293b"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="112" fill="url(#g)"/>
  <path d="M96 352 L192 248 L264 296 L408 144" fill="none" stroke="#22c55e" stroke-width="36" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="408" cy="144" r="24" fill="#38bdf8"/>
  <text x="256" y="442" text-anchor="middle" fill="#f8fafc" font-family="-apple-system,sans-serif" font-size="62" font-weight="800">XK100</text>
</svg>"""
    (DOCS_DIR / "icon.svg").write_text(icon_svg, encoding="utf-8")

    manifest = {
        "name": "XK100 Şampiyonlar Fonu",
        "short_name": "XK100 Fon",
        "description": "BIST Katılım 100 - 6 Strateji Algoritmik Fon Takip Paneli",
        "start_url": "./index.html",
        "display": "standalone",
        "background_color": "#090d16",
        "theme_color": "#090d16",
        "icons": [{"src": "./icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    }
    (DOCS_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    payload = {
        "state": state,
        "radar": radar_rows,
        "strategy_names": STRATEGY_NAMES,
    }
    payload_json = json.dumps(payload, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="XK100 Fon">
<meta name="theme-color" content="#090d16">
<link rel="manifest" href="./manifest.json">
<link rel="icon" href="./icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="./icon.svg">
<title>XK100 Şampiyonlar Fonu — Günlük Takip</title>
<style>
  :root {{
    --bg: #090d16;
    --surface: #111827;
    --surface2: #1e293b;
    --border: rgba(148, 163, 184, 0.16);
    --text: #f8fafc;
    --muted: #94a3b8;
    --green: #10b981;
    --green-bg: rgba(16, 185, 129, 0.14);
    --red: #f43f5e;
    --red-bg: rgba(244, 63, 94, 0.14);
    --blue: #38bdf8;
    --blue-bg: rgba(56, 189, 248, 0.14);
    --amber: #f59e0b;
    --amber-bg: rgba(245, 158, 11, 0.15);
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
    padding-bottom: calc(84px + env(safe-area-inset-bottom));
  }}
  .app {{ max-width: 960px; margin: 0 auto; padding: 16px 14px 24px; }}

  /* Üst Başlık */
  .topbar {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 14px; padding-top: env(safe-area-inset-top); }}
  .brand {{ display: flex; align-items: center; gap: 10px; }}
  .brand-logo {{ width: 38px; height: 38px; border-radius: 10px; background: linear-gradient(135deg, #10b981, #0284c7); display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: 0.85rem; letter-spacing: -0.03em; color: #fff; box-shadow: 0 4px 14px rgba(16,185,129,0.25); }}
  .brand-title {{ font-size: 1.08rem; font-weight: 700; letter-spacing: -0.01em; }}
  .brand-sub {{ font-size: 0.75rem; color: var(--muted); }}
  .sync-pill {{ background: var(--surface); border: 1px solid var(--border); padding: 5px 10px; border-radius: 999px; font-size: 0.72rem; color: var(--muted); text-align: right; }}
  .sync-dot {{ display: inline-block; width: 7px; height: 7px; border-radius: 50%; background: var(--green); margin-right: 5px; vertical-align: middle; }}

  /* Ana Fon Kartı (Hero) */
  .hero {{
    background: radial-gradient(120% 120% at 0% 0%, rgba(56,189,248,0.14) 0%, rgba(17,24,39,0.98) 55%), var(--surface);
    border: 1px solid rgba(56, 189, 248, 0.25);
    border-radius: 20px;
    padding: 20px 18px;
    margin-bottom: 14px;
    box-shadow: 0 12px 32px rgba(0,0,0,0.35);
  }}
  .hero-label {{ font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }}
  .hero-nav {{ font-size: 2.05rem; font-weight: 800; letter-spacing: -0.02em; margin-top: 2px; display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }}
  .hero-badge {{ font-size: 0.86rem; font-weight: 700; padding: 3px 10px; border-radius: 999px; }}
  .pos {{ color: var(--green); }}
  .neg {{ color: var(--red); }}
  .bg-pos {{ background: var(--green-bg); color: var(--green); }}
  .bg-neg {{ background: var(--red-bg); color: var(--red); }}
  .bg-neutral {{ background: rgba(148,163,184,0.15); color: var(--text); }}

  .hero-metrics {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-top: 16px; padding-top: 14px; border-top: 1px solid var(--border); }}
  .hm-item {{ display: flex; flex-direction: column; }}
  .hm-lbl {{ font-size: 0.72rem; color: var(--muted); }}
  .hm-val {{ font-size: 0.96rem; font-weight: 700; margin-top: 2px; }}

  /* 5'li Slot Göstergesi */
  .slots-wrap {{ margin-top: 16px; }}
  .slots-hdr {{ display: flex; justify-content: space-between; font-size: 0.75rem; color: var(--muted); margin-bottom: 7px; }}
  .slots-grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 7px; }}
  .slot-box {{
    border-radius: 10px; padding: 8px 4px; text-align: center; font-size: 0.74rem; font-weight: 700;
    border: 1px dashed rgba(148,163,184,0.25); background: rgba(15,23,42,0.55); color: var(--muted);
  }}
  .slot-box.filled {{
    border-style: solid; border-color: rgba(56,189,248,0.4); background: rgba(56,189,248,0.1); color: var(--text);
  }}
  .slot-sub {{ display: block; font-size: 0.67rem; font-weight: 600; margin-top: 2px; }}

  /* Nakit / Hisse Dağılım Çubuğu */
  .alloc-bar {{ height: 7px; background: rgba(148,163,184,0.18); border-radius: 999px; overflow: hidden; margin-top: 14px; display: flex; }}
  .alloc-invested {{ background: linear-gradient(90deg, #38bdf8, #10b981); height: 100%; transition: width 0.3s; }}
  .alloc-legend {{ display: flex; justify-content: space-between; font-size: 0.73rem; color: var(--muted); margin-top: 6px; }}

  /* Günlük Durum Banner Kartları */
  .status-banner {{
    border-radius: 16px; padding: 14px 16px; margin-bottom: 14px; border: 1px solid var(--border);
    background: var(--surface); display: flex; gap: 12px; align-items: flex-start;
  }}
  .status-banner.traded {{ border-color: rgba(16,185,129,0.45); background: linear-gradient(90deg, rgba(16,185,129,0.12), var(--surface)); }}
  .status-banner.pending {{ border-color: rgba(245,158,11,0.45); background: linear-gradient(90deg, rgba(245,158,11,0.13), var(--surface)); }}
  .sb-icon {{ font-size: 1.35rem; line-height: 1.1; }}
  .sb-title {{ font-size: 0.9rem; font-weight: 700; }}
  .sb-desc {{ font-size: 0.8rem; color: var(--muted); margin-top: 3px; }}

  /* Kart ve Bölüm Başlıkları */
  .section-title {{ font-size: 0.92rem; font-weight: 700; margin: 18px 0 10px; display: flex; justify-content: space-between; align-items: center; }}
  .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 15px; margin-bottom: 12px; }}

  /* Açık Pozisyon Kartları */
  .pos-card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 15px; margin-bottom: 10px; }}
  .pos-top {{ display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 10px; }}
  .pos-sym {{ font-size: 1.08rem; font-weight: 800; display: flex; align-items: center; gap: 8px; }}
  .strat-tag {{ font-size: 0.68rem; font-weight: 600; padding: 2px 8px; border-radius: 6px; background: var(--blue-bg); color: var(--blue); }}
  .pos-comp {{ font-size: 0.76rem; color: var(--muted); margin-top: 2px; }}
  .pos-pnl {{ text-align: right; }}
  .pos-pnl-pct {{ font-size: 1.05rem; font-weight: 800; }}
  .pos-pnl-tl {{ font-size: 0.76rem; }}
  .pos-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; padding-top: 10px; border-top: 1px solid var(--border); font-size: 0.78rem; }}
  .pg-lbl {{ color: var(--muted); font-size: 0.7rem; }}
  .pg-val {{ font-weight: 600; margin-top: 1px; }}

  /* Bekleyen Emir Satırı */
  .pend-item {{ display: flex; justify-content: space-between; align-items: center; padding: 11px 0; border-bottom: 1px solid var(--border); gap: 10px; }}
  .pend-item:last-child {{ border-bottom: none; padding-bottom: 0; }}
  .pill {{ display: inline-block; padding: 3px 8px; border-radius: 6px; font-size: 0.7rem; font-weight: 700; }}
  .pill-buy {{ background: var(--green-bg); color: var(--green); }}
  .pill-sell {{ background: var(--red-bg); color: var(--red); }}
  .pill-warn {{ background: var(--amber-bg); color: var(--amber); }}
  .pill-wait {{ background: rgba(148,163,184,0.14); color: var(--muted); }}

  /* Tablolar / Mobil Kart Listeleri */
  .table-scroll {{ overflow-x: auto; -webkit-overflow-scrolling: touch; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.81rem; white-space: nowrap; }}
  th, td {{ padding: 10px 10px; border-bottom: 1px solid var(--border); text-align: right; }}
  th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) {{ text-align: left; }}
  th {{ color: var(--muted); font-weight: 600; font-size: 0.74rem; background: rgba(15,23,42,0.6); }}

  /* Arama & Filtre */
  .filter-row {{ display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }}
  input, select {{
    background: var(--surface); color: var(--text); border: 1px solid var(--border);
    padding: 10px 12px; border-radius: 12px; font-size: 0.86rem; outline: none;
  }}
  input {{ flex: 1; min-width: 170px; }}

  /* Alt Sabit Mobil Sekme Barı */
  .bottom-nav {{
    position: fixed; bottom: 0; left: 0; right: 0; z-index: 50;
    background: rgba(15, 23, 42, 0.92); backdrop-filter: blur(16px); -webkit-backdrop-filter: blur(16px);
    border-top: 1px solid var(--border);
    padding: 6px 8px calc(6px + env(safe-area-inset-bottom));
  }}
  .nav-inner {{ max-width: 640px; margin: 0 auto; display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; }}
  .nav-btn {{
    background: none; border: none; color: var(--muted); padding: 6px 4px; border-radius: 12px;
    font-size: 0.7rem; font-weight: 600; cursor: pointer; display: flex; flex-direction: column; align-items: center; gap: 3px;
  }}
  .nav-btn svg {{ width: 20px; height: 20px; stroke: currentColor; fill: none; stroke-width: 2; }}
  .nav-btn.active {{ color: var(--blue); background: rgba(56,189,248,0.1); }}

  .tab-pane {{ display: none; }}
  .tab-pane.active {{ display: block; }}
  .empty-state {{ text-align: center; padding: 26px 14px; color: var(--muted); font-size: 0.85rem; }}

  @media (max-width: 520px) {{
    .hero-nav {{ font-size: 1.72rem; }}
    .hm-val {{ font-size: 0.88rem; }}
  }}
</style>
</head>
<body>
<div class="app">
  <div class="topbar">
    <div class="brand">
      <div class="brand-logo">XK5</div>
      <div>
        <div class="brand-title" id="fundTitle">XK100 Şampiyonlar Fonu</div>
        <div class="brand-sub">6 Strateji Hibrit • Maks. 5 Hisse</div>
      </div>
    </div>
    <div class="sync-pill">
      <span class="sync-dot"></span><span id="lastSyncTxt">-</span>
    </div>
  </div>

  <!-- SEKME 1: ÖZET & PORTFÖY -->
  <div id="tab-portfolio" class="tab-pane active">
    <div class="hero">
      <div class="hero-label">Toplam Fon Değeri (Net Varlık)</div>
      <div class="hero-nav">
        <span id="heroNav">1.000.000,00 ₺</span>
        <span id="heroTotalBadge" class="hero-badge bg-neutral">%0,00</span>
      </div>

      <div class="hero-metrics">
        <div class="hm-item">
          <span class="hm-lbl">Birim Pay Fiyatı</span>
          <span class="hm-val" id="heroUnitPx">1,000000 ₺</span>
        </div>
        <div class="hm-item">
          <span class="hm-lbl">Günlük Değişim</span>
          <span class="hm-val" id="heroDailyChg">%0,00</span>
        </div>
        <div class="hm-item">
          <span class="hm-lbl">Net Kâr / Zarar</span>
          <span class="hm-val" id="heroNetPnl">0 ₺</span>
        </div>
      </div>

      <div class="slots-wrap">
        <div class="slots-hdr">
          <span>Portföy Kontenjanı (Maks. 5 Alım)</span>
          <strong id="slotsCountTxt">0 / 5 Dolu</strong>
        </div>
        <div class="slots-grid" id="slotsGrid"></div>
      </div>

      <div class="alloc-bar"><div class="alloc-invested" id="allocFill" style="width:0%"></div></div>
      <div class="alloc-legend">
        <span id="allocStockTxt">Hisse: 0 ₺ (%0,0)</span>
        <span id="allocCashTxt">Nakit Kasa: 1.000.000 ₺ (%100,0)</span>
      </div>
    </div>

    <!-- Bugün Alım Yapıldı mı Banner -->
    <div id="todayBanner" class="status-banner"></div>

    <!-- Yarın Sabah Bekleyen Emirler -->
    <div id="pendingBox" style="display:none;">
      <div class="section-title">
        <span>🔔 Yarın Sabah Açılış İçin Bekleyen Emirler</span>
        <span id="pendingCount" style="font-size:0.76rem;color:var(--amber);"></span>
      </div>
      <div class="card" id="pendingList"></div>
    </div>

    <!-- Açık Pozisyonlar -->
    <div class="section-title">
      <span>💼 Açık Pozisyonlar</span>
      <span style="font-size:0.75rem;color:var(--muted);" id="openPosSub">0 Hisse</span>
    </div>
    <div id="openPositionsList"></div>

    <!-- Fon Büyüme Grafiği -->
    <div class="section-title">
      <span>📈 Fon Büyüme Eğrisi (1.000.000 ₺ Baz)</span>
      <span style="font-size:0.75rem;color:var(--muted);" id="inceptionTxt"></span>
    </div>
    <div class="card" id="chartCard"></div>
  </div>

  <!-- SEKME 2: GÜNLÜK DEFTER (YOKLAMA) -->
  <div id="tab-checkins" class="tab-pane">
    <div class="section-title">
      <span>🗓️ Günlük Kapanış Yoklama Defteri</span>
      <span style="font-size:0.75rem;color:var(--muted);" id="checkinCountTxt"></span>
    </div>
    <div class="card">
      <div style="font-size:0.78rem;color:var(--muted);margin-bottom:10px;">
        Her akşam tarama çalıştırıldığında o gün alım veya satım yapılıp yapılmadığı ve gün sonu fon değeri bu deftere işlenir.
      </div>
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Tarih</th>
              <th>Alım Yapıldı mı?</th>
              <th>Satım Yapıldı mı?</th>
              <th>Slot</th>
              <th>Fon Değeri (₺)</th>
              <th>Günlük (%)</th>
              <th>Toplam (%)</th>
              <th>Gün Sonu Notu</th>
            </tr>
          </thead>
          <tbody id="checkinsBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- SEKME 3: İŞLEM GEÇMİŞİ -->
  <div id="tab-trades" class="tab-pane">
    <div class="section-title">
      <span>🧾 Fon İşlem Geçmişi &amp; İstatistikler</span>
    </div>
    <div class="card" style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;text-align:center;" id="tradeStatsCard"></div>
    <div class="card">
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
            <th>Tarih</th>
              <th>İşlem</th>
              <th>Sembol</th>
              <th>Alım Stratejisi</th>
              <th>3Y (Strateji / Al-Tut)</th>
              <th>5Y (Strateji / Al-Tut)</th>
              <th>Fiyat (₺)</th>
              <th>Tutar (₺)</th>
              <th>Net K/Z (%)</th>
              <th>Açıklama</th>
            </tr>
          </thead>
          <tbody id="tradesBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- SEKME 4: 85 ŞAMPİYON HİSSE SİNYAL RADARI -->
  <div id="tab-radar" class="tab-pane">
    <div class="section-title">
      <span>📡 85 Şampiyon Hisse Sinyal Radarı</span>
      <span style="font-size:0.75rem;color:var(--muted);" id="radarCountTxt"></span>
    </div>
    <div class="filter-row">
      <input type="text" id="radarSearch" placeholder="Hisse ara (ASELS, TUPRS, VAKKO)...">
      <select id="radarFilter">
        <option value="ALL">Tüm 85 Hisse</option>
        <option value="NEAR_OR_BUY">⚡ Yeni AL &amp; Sinyale Çok Yakınlar</option>
        <option value="1">Grup 1 (Fiyat+10-20-50-150)</option>
        <option value="2">Grup 2 (10-20-50-150)</option>
        <option value="3">Grup 3 (20-50-150)</option>
        <option value="4">Grup 4 (150 SMA Kesişim v2)</option>
        <option value="5">Grup 5 (150 SMA + Kısmi Kâr)</option>
        <option value="6">Grup 6 (RSI 50 / EMA 150)</option>
      </select>
    </div>
    <div class="card">
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Sembol</th>
              <th>Sinyal Durumu &amp; Yakınlık</th>
              <th>Fiyat (₺)</th>
              <th>Günlük</th>
              <th>Şampiyon Strateji</th>
              <th>3Y (Strateji / Al-Tut)</th>
              <th>5Y (Strateji / Al-Tut)</th>
              <th>Öncelik</th>
            </tr>
          </thead>
          <tbody id="radarBody"></tbody>
        </table>
      </div>
    </div>
  </div>
</div>

<!-- Alt Sabit Mobil Menü -->
<nav class="bottom-nav">
  <div class="nav-inner">
    <button class="nav-btn active" data-tab="tab-portfolio">
      <svg viewBox="0 0 24 24"><path d="M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6"/></svg>
      <span>Fon Özeti</span>
    </button>
    <button class="nav-btn" data-tab="tab-checkins">
      <svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
      <span>Günlük Defter</span>
    </button>
    <button class="nav-btn" data-tab="tab-trades">
      <svg viewBox="0 0 24 24"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
      <span>İşlemler</span>
    </button>
    <button class="nav-btn" data-tab="tab-radar">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/></svg>
      <span>Sinyal Radarı</span>
    </button>
  </div>
</nav>

<script>
const PAYLOAD = {payload_json};
const S = PAYLOAD.state;
const RADAR = PAYLOAD.radar;
const BENCH_BY_SYM = Object.fromEntries(RADAR.map(r => [r.sembol, r]));

const fmtTL = (v, dec=2) => Number(v || 0).toLocaleString("tr-TR", {{minimumFractionDigits: dec, maximumFractionDigits: dec}}) + " ₺";
const fmtPct = (v, dec=2) => (Number(v||0) > 0 ? "+" : "") + Number(v || 0).toLocaleString("tr-TR", {{minimumFractionDigits: dec, maximumFractionDigits: dec}}) + "%";
const fmtOptPct = (v, dec=1) => (v === null || v === undefined || Number.isNaN(Number(v))) ? "-" : fmtPct(v, dec);

function getBench(obj) {{
  const fb = BENCH_BY_SYM[obj.sembol] || {{}};
  return {{
    s3: obj.strat_3y !== undefined && obj.strat_3y !== null ? obj.strat_3y : fb.strat_3y,
    b3: obj.altut_3y !== undefined && obj.altut_3y !== null ? obj.altut_3y : fb.altut_3y,
    s5: obj.strat_5y !== undefined && obj.strat_5y !== null ? obj.strat_5y : fb.strat_5y,
    b5: obj.altut_5y !== undefined && obj.altut_5y !== null ? obj.altut_5y : fb.altut_5y,
  }};
}}

function initHero() {{
  const navArr = S.nav_history || [];
  const lastNavObj = navArr.length ? navArr[navArr.length - 1] : {{nav: S.initial_capital, cash: S.cash, invested: 0, unit_price: 1, daily_return_pct: 0, total_return_pct: 0}};
  const totalNav = lastNavObj.nav;
  const netPnl = totalNav - S.initial_capital;
  const totRet = lastNavObj.total_return_pct;
  const dayRet = lastNavObj.daily_return_pct;

  document.getElementById("lastSyncTxt").textContent = S.last_processed_date + " • " + (S.last_run_timestamp || "").slice(11, 16);
  document.getElementById("heroNav").textContent = fmtTL(totalNav, 2);

  const badge = document.getElementById("heroTotalBadge");
  badge.textContent = fmtPct(totRet);
  badge.className = "hero-badge " + (totRet > 0 ? "bg-pos" : (totRet < 0 ? "bg-neg" : "bg-neutral"));

  document.getElementById("heroUnitPx").textContent = Number(lastNavObj.unit_price).toLocaleString("tr-TR", {{minimumFractionDigits: 6, maximumFractionDigits: 6}}) + " ₺";

  const dEl = document.getElementById("heroDailyChg");
  dEl.textContent = fmtPct(dayRet);
  dEl.className = "hm-val " + (dayRet > 0 ? "pos" : (dayRet < 0 ? "neg" : ""));

  const pEl = document.getElementById("heroNetPnl");
  pEl.textContent = (netPnl > 0 ? "+" : "") + fmtTL(netPnl, 0);
  pEl.className = "hm-val " + (netPnl > 0 ? "pos" : (netPnl < 0 ? "neg" : ""));

  // 5'li Slot Göstergesi
  const openList = Object.values(S.open_positions || {{}});
  document.getElementById("slotsCountTxt").textContent = `${{openList.length}} / ${{S.max_slots}} Dolu`;
  document.getElementById("openPosSub").textContent = `${{openList.length}} Açık Hisse`;
  let slotsHtml = "";
  for (let i = 0; i < S.max_slots; i++) {{
    if (i < openList.length) {{
      const p = openList[i];
      const cls = p.net_kz_yuzde >= 0 ? "pos" : "neg";
      slotsHtml += `<div class="slot-box filled">${{p.sembol}}<span class="slot-sub ${{cls}}">${{fmtPct(p.net_kz_yuzde, 1)}}</span></div>`;
    }} else {{
      slotsHtml += `<div class="slot-box">BOŞ<span class="slot-sub">Nakit</span></div>`;
    }}
  }}
  document.getElementById("slotsGrid").innerHTML = slotsHtml;

  // Dağılım çubuğu
  const invPct = totalNav > 0 ? (lastNavObj.invested / totalNav * 100) : 0;
  const cashPct = 100 - invPct;
  document.getElementById("allocFill").style.width = `${{Math.min(100, Math.max(0, invPct)).toFixed(1)}}%`;
  document.getElementById("allocStockTxt").textContent = `Hisse: ${{fmtTL(lastNavObj.invested, 0)}} (%${{invPct.toFixed(1)}})`;
  document.getElementById("allocCashTxt").textContent = `Nakit Kasa: ${{fmtTL(lastNavObj.cash, 0)}} (%${{cashPct.toFixed(1)}})`;

  // Bugünün Durumu Banner
  const checkins = S.daily_checkins || [];
  const todayChk = checkins.length ? checkins[checkins.length - 1] : null;
  const bannerEl = document.getElementById("todayBanner");
  if (todayChk) {{
    const didBuy = todayChk.alim_yapildi_mi.startsWith("EVET");
    const didSell = todayChk.satim_yapildi_mi.startsWith("EVET");
    if (didBuy || didSell) {{
      bannerEl.className = "status-banner traded";
      bannerEl.innerHTML = `<div class="sb-icon">✅</div><div><div class="sb-title">${{todayChk.tarih}} — Bugün Fon İşlemi Gerçekleşti!</div><div class="sb-desc">${{todayChk.islem_ozeti}}</div></div>`;
    }} else {{
      bannerEl.className = "status-banner";
      bannerEl.innerHTML = `<div class="sb-icon">📋</div><div><div class="sb-title">${{todayChk.tarih}} — Bugün Alım veya Satım Yapılmadı</div><div class="sb-desc">${{todayChk.islem_ozeti}}</div></div>`;
    }}
  }}

  // Bekleyen Emirler
  const pend = S.pending_orders || [];
  const pendBox = document.getElementById("pendingBox");
  if (pend.length > 0) {{
    pendBox.style.display = "block";
    document.getElementById("pendingCount").textContent = `${{pend.length}} Sinyal`;
    document.getElementById("pendingList").innerHTML = pend.map(p => {{
      const pillCls = p.tip === "AL" ? "pill-buy" : (p.tip.includes("SAT") ? "pill-sell" : "pill-warn");
      const bn = getBench(p);
      return `<div class="pend-item">
        <div>
          <div><span class="pill ${{pillCls}}">${{p.tip}}</span> <strong style="margin-left:6px;">${{p.sembol}}</strong> <span style="color:var(--blue);font-size:0.76rem;font-weight:600;">(${{p.strateji_adi}})</span></div>
          <div style="font-size:0.74rem;color:var(--text);margin-top:4px;">
            <strong>3Y:</strong> Strateji <span class="${{(bn.s3||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.s3)}}</span> / Al-Tut <span class="${{(bn.b3||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.b3)}}</span>
            &nbsp;•&nbsp;
            <strong>5Y:</strong> Strateji <span class="${{(bn.s5||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.s5)}}</span> / Al-Tut <span class="${{(bn.b5||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.b5)}}</span>
          </div>
          <div style="font-size:0.74rem;color:var(--muted);margin-top:2px;">${{p.aciklama}}</div>
        </div>
        <div style="text-align:right;font-size:0.8rem;">
          <div style="color:var(--muted);font-size:0.7rem;">Kapanış</div>
          <strong>${{fmtTL(p.referans_kapanis)}}</strong>
        </div>
      </div>`;
    }}).join("");
  }} else {{
    pendBox.style.display = "none";
  }}

  // Açık Pozisyon Kartları
  const openContainer = document.getElementById("openPositionsList");
  if (openList.length === 0) {{
    openContainer.innerHTML = `<div class="card empty-state">Şu anda açık hisse pozisyonu bulunmuyor (<strong>%100 Nakit: ${{fmtTL(S.cash, 0)}}</strong>).<br><span style="font-size:0.78rem;">Alım yapıldığında ilgili hissenin seçili stratejisi ile <strong>3 Yıllık ve 5 Yıllık Strateji &amp; Al-Tut kazançları</strong> bu kartta gösterilir.</span></div>`;
  }} else {{
    openList.sort((a,b) => b.net_kz_yuzde - a.net_kz_yuzde);
    openContainer.innerHTML = openList.map(p => {{
      const cls = p.net_kz_yuzde >= 0 ? "pos" : "neg";
      const partBadge = p.part_done ? ` <span class="pill pill-warn">%50 Kâr Alındı</span>` : "";
      const bn = getBench(p);
      return `<div class="pos-card">
        <div class="pos-top">
          <div>
            <div class="pos-sym">${{p.sembol}} <span class="strat-tag">${{p.strateji_adi}}</span>${{partBadge}}</div>
            <div class="pos-comp">${{p.sirket}}</div>
          </div>
          <div class="pos-pnl ${{cls}}">
            <div class="pos-pnl-pct">${{fmtPct(p.net_kz_yuzde)}}</div>
            <div class="pos-pnl-tl">${{p.net_kz_tl >= 0 ? "+" : ""}}${{fmtTL(p.net_kz_tl, 0)}}</div>
          </div>
        </div>
        <div class="pos-grid">
          <div><div class="pg-lbl">Alış Tarihi / Gün</div><div class="pg-val">${{p.giris_tarihi}} (${{p.tutma_gun}}g)</div></div>
          <div><div class="pg-lbl">Maliyet → Güncel</div><div class="pg-val">${{fmtTL(p.giris_fiyati)}} → ${{fmtTL(p.son_fiyat)}}</div></div>
          <div><div class="pg-lbl">Pozisyon Değeri</div><div class="pg-val">${{fmtTL(p.guncel_deger_tl, 0)}}</div></div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px;padding-top:10px;border-top:1px dashed var(--border);font-size:0.75rem;">
          <div style="background:rgba(15,23,42,0.55);padding:7px 10px;border-radius:10px;">
            <div class="pg-lbl">3 Yıllık Geçmiş (Bu Strateji)</div>
            <div style="margin-top:2px;">Strateji: <strong class="${{(bn.s3||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.s3)}}</strong> &nbsp;|&nbsp; Al-Tut: <strong class="${{(bn.b3||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.b3)}}</strong></div>
          </div>
          <div style="background:rgba(15,23,42,0.55);padding:7px 10px;border-radius:10px;">
            <div class="pg-lbl">5 Yıllık Geçmiş (Bu Strateji)</div>
            <div style="margin-top:2px;">Strateji: <strong class="${{(bn.s5||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.s5)}}</strong> &nbsp;|&nbsp; Al-Tut: <strong class="${{(bn.b5||0)>=0?'pos':'neg'}}">${{fmtOptPct(bn.b5)}}</strong></div>
          </div>
        </div>
      </div>`;
    }}).join("");
  }}

  // SVG Fon Büyüme Grafiği
  document.getElementById("inceptionTxt").textContent = `Başlangıç: ${{S.inception_date}}`;
  renderChart(navArr);
}}

function renderChart(navArr) {{
  const box = document.getElementById("chartCard");
  if (!navArr || navArr.length < 2) {{
    box.innerHTML = `<div class="empty-state" style="padding:16px;">Fon bugün (<strong>${{S.inception_date}}</strong>) <strong>1.000.000 ₺</strong> başlangıç kasasıyla kuruldu.<br><span style="font-size:0.78rem;">Her akşam kapanış sonrası çalıştırdıkça günlük büyüme eğrisi burada çizilecek.</span></div>`;
    return;
  }}
  const w = 600, h = 170, pad = 24;
  const vals = navArr.map(d => d.nav);
  const minV = Math.min(S.initial_capital * 0.98, ...vals);
  const maxV = Math.max(S.initial_capital * 1.02, ...vals);
  const span = Math.max(maxV - minV, 1);
  const pts = navArr.map((d, i) => {{
    const x = pad + (i / (navArr.length - 1)) * (w - pad * 2);
    const y = h - pad - ((d.nav - minV) / span) * (h - pad * 2);
    return `${{x.toFixed(1)}},${{y.toFixed(1)}}`;
  }}).join(" ");
  const baseY = (h - pad - ((S.initial_capital - minV) / span) * (h - pad * 2)).toFixed(1);
  const isUp = vals[vals.length - 1] >= S.initial_capital;
  const strokeCol = isUp ? "#10b981" : "#f43f5e";

  box.innerHTML = `<svg viewBox="0 0 ${{w}} ${{h}}" style="width:100%;height:auto;display:block;">
    <line x1="${{pad}}" y1="${{baseY}}" x2="${{w-pad}}" y2="${{baseY}}" stroke="rgba(148,163,184,0.3)" stroke-dasharray="4 4"/>
    <polyline fill="none" stroke="${{strokeCol}}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" points="${{pts}}"/>
  </svg>`;
}}

function initCheckins() {{
  const arr = [...(S.daily_checkins || [])].reverse();
  document.getElementById("checkinCountTxt").textContent = `${{arr.length}} Gün Kayıtlı`;
  document.getElementById("checkinsBody").innerHTML = arr.map(c => {{
    const buyYes = c.alim_yapildi_mi.startsWith("EVET");
    const sellYes = c.satim_yapildi_mi.startsWith("EVET");
    return `<tr>
      <td><strong>${{c.tarih}}</strong><div style="font-size:0.68rem;color:var(--muted);">${{(c.kontrol_saati||"").slice(11,16)}}</div></td>
      <td><span class="pill ${{buyYes?'pill-buy':'pill-wait'}}">${{c.alim_yapildi_mi}}</span></td>
      <td><span class="pill ${{sellYes?'pill-sell':'pill-wait'}}">${{c.satim_yapildi_mi}}</span></td>
      <td>${{c.dolu_slot}}</td>
      <td><strong>${{fmtTL(c.toplam_fon_degeri_tl, 0)}}</strong></td>
      <td class="${{c.gunluk_degisim_yuzde>=0?'pos':'neg'}}">${{fmtPct(c.gunluk_degisim_yuzde)}}</td>
      <td class="${{c.toplam_getiri_yuzde>=0?'pos':'neg'}}">${{fmtPct(c.toplam_getiri_yuzde)}}</td>
      <td style="text-align:left;color:var(--muted);font-size:0.76rem;">${{c.islem_ozeti}}</td>
    </tr>`;
  }}).join("");
}}

function initTrades() {{
  const closed = S.closed_trades || [];
  const wins = closed.filter(t => t.net_kz_tl > 0).length;
  const wr = closed.length ? (wins / closed.length * 100).toFixed(1) + "%" : "-";
  document.getElementById("tradeStatsCard").innerHTML = `
    <div><div class="hm-lbl">Kapalı İşlem</div><div class="hm-val">${{closed.length}}</div></div>
    <div><div class="hm-lbl">Başarı Oranı</div><div class="hm-val pos">${{wr}}</div></div>
    <div><div class="hm-lbl">Ödenen Komisyon</div><div class="hm-val">${{fmtTL(S.total_commission_paid, 0)}}</div></div>
  `;

  const evs = [...(S.trade_events || [])].reverse();
  const tbody = document.getElementById("tradesBody");
  if (!evs.length) {{
    tbody.innerHTML = `<tr><td colspan="10" class="empty-state">Henüz gerçekleşen alım-satım işlemi bulunmuyor.</td></tr>`;
    return;
  }}
  tbody.innerHTML = evs.map(e => {{
    const cls = e.islem_tipi === "ALIM" ? "pill-buy" : (e.islem_tipi.includes("SATIM") ? "pill-sell" : "pill-warn");
    const bn = getBench(e);
    return `<tr>
      <td>${{e.tarih}}</td>
      <td><span class="pill ${{cls}}">${{e.islem_tipi}}</span></td>
      <td><strong>${{e.sembol}}</strong></td>
      <td style="text-align:left;"><span class="strat-tag">${{e.strateji}}</span></td>
      <td><span class="${{(bn.s3||0)>=0?'pos':'neg'}}"><strong>${{fmtOptPct(bn.s3)}}</strong></span> <span style="color:var(--muted)">/ ${{fmtOptPct(bn.b3)}}</span></td>
      <td><span class="${{(bn.s5||0)>=0?'pos':'neg'}}"><strong>${{fmtOptPct(bn.s5)}}</strong></span> <span style="color:var(--muted)">/ ${{fmtOptPct(bn.b5)}}</span></td>
      <td>${{fmtTL(e.fiyat)}}</td>
      <td>${{e.tutar_tl > 0 ? fmtTL(e.tutar_tl, 0) : "-"}}</td>
      <td class="${{e.net_kz_yuzde>=0?'pos':'neg'}}">${{e.islem_tipi.includes("SATIM") ? fmtPct(e.net_kz_yuzde) : "-"}}</td>
      <td style="text-align:left;color:var(--muted);font-size:0.75rem;">${{e.not}}</td>
    </tr>`;
  }}).join("");
}}

function renderRadar() {{
  const q = document.getElementById("radarSearch").value.trim().toUpperCase();
  const f = document.getElementById("radarFilter").value;
  let rows = RADAR.filter(r => {{
    if (f === "NEAR_OR_BUY" && !["buy", "near"].includes(r.durum_tipi)) return false;
    if (!["ALL", "NEAR_OR_BUY"].includes(f) && String(r.strateji_no) !== f) return false;
    if (q && !(r.sembol.toUpperCase().includes(q) || r.sirket.toUpperCase().includes(q))) return false;
    return true;
  }});
  document.getElementById("radarCountTxt").textContent = `${{rows.length}} / ${{RADAR.length}} Hisse`;
  document.getElementById("radarBody").innerHTML = rows.map(r => {{
    let pillHtml = `<span class="pill pill-wait">⏳ Beklemede</span>`;
    if (r.durum_tipi === "buy") pillHtml = `<span class="pill pill-buy">🟢 YENİ AL SİNYALİ</span>`;
    else if (r.durum_tipi === "near") pillHtml = `<span class="pill pill-warn">⚡ Sinyale Çok Yakın</span>`;
    else if (r.durum_tipi === "trend") pillHtml = `<span class="pill" style="background:var(--blue-bg);color:var(--blue);">🔵 Trend İçinde</span>`;
    const inFund = r.fonda_acik_mi ? ` <span class="pill pill-buy">FONDA AÇIK</span>` : "";
    return `<tr>
      <td><strong>${{r.sembol}}</strong>${{inFund}}<div style="font-size:0.68rem;color:var(--muted);max-width:150px;overflow:hidden;text-overflow:ellipsis;">${{r.sirket}}</div></td>
      <td>${{pillHtml}}<div style="font-size:0.73rem;color:var(--muted);margin-top:2px;">${{r.not}}</div></td>
      <td><strong>${{fmtTL(r.fiyat)}}</strong></td>
      <td class="${{r.gunluk_degisim>=0?'pos':'neg'}}">${{fmtPct(r.gunluk_degisim)}}</td>
      <td style="text-align:left;"><span class="strat-tag">Grup ${{r.strateji_no}}</span> <span style="font-size:0.73rem;color:var(--muted);">${{r.strateji_adi.slice(3)}}</span></td>
      <td><span class="${{(r.strat_3y||0)>=0?'pos':'neg'}}"><strong>${{fmtOptPct(r.strat_3y)}}</strong></span> <span style="color:var(--muted)">/ ${{fmtOptPct(r.altut_3y)}}</span></td>
      <td><span class="${{(r.strat_5y||0)>=0?'pos':'neg'}}"><strong>${{fmtOptPct(r.strat_5y)}}</strong></span> <span style="color:var(--muted)">/ ${{fmtOptPct(r.altut_5y)}}</span></td>
      <td>${{r.oncelik_puani.toFixed(2)}}</td>
    </tr>`;
  }}).join("");
}}

// Sekme geçişleri
document.querySelectorAll(".nav-btn").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
    document.querySelectorAll(".tab-pane").forEach(p => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(btn.dataset.tab).classList.add("active");
    window.scrollTo({{top: 0, behavior: "smooth"}});
  }});
}});

document.getElementById("radarSearch").addEventListener("input", renderRadar);
document.getElementById("radarFilter").addEventListener("change", renderRadar);

initHero();
initCheckins();
initTrades();
renderRadar();
</script>
</body>
</html>
"""
    index_path = DOCS_DIR / "index.html"
    index_path.write_text(html, encoding="utf-8")

    # Varsa iCloud Drive klasörüne de otomatik kopyala (iPhone Dosyalar uygulamasından direkt açabilmek için)
    icloud_root = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    try:
        if icloud_root.exists():
            icloud_target = icloud_root / "XK100_Sampiyonlar_Fonu"
            icloud_target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(index_path, icloud_target / "index.html")
            print(f"iCloud Drive kopyası güncellendi: {icloud_target / 'index.html'}")
    except Exception:
        pass

    return index_path


def main() -> None:
    parser = argparse.ArgumentParser(description="XK100 Şampiyonlar Fonu Günlük Güncelleyici")
    parser.add_argument("--reset", action="store_true", help="Fonu bugünden itibaren 1.000.000 TL nakit ile sıfırlar.")
    args = parser.parse_args()

    state, radar_rows = update_fund_ledger(reset=args.reset)
    index_path = render_pwa_files(state, radar_rows)

    last_chk = state["daily_checkins"][-1]
    pend = state["pending_orders"]
    near_cnt = sum(1 for r in radar_rows if r["durum_tipi"] == "near")

    print("\n============================================================")
    print(f"  {state['fund_name']} — Gün Sonu Raporu ({state['last_processed_date']})")
    print("============================================================")
    print(f"Toplam Fon Değeri   : {last_chk['toplam_fon_degeri_tl']:,.2f} TL ({last_chk['toplam_getiri_yuzde']:+.2f}%)")
    print(f"Birim Pay Fiyatı    : {last_chk['birim_pay_fiyati']:.6f} TL (Günlük: {last_chk['gunluk_degisim_yuzde']:+.2f}%)")
    print(f"Nakit Kasa          : {last_chk['nakit_tl']:,.2f} TL | Hisse: {last_chk['hisse_degeri_tl']:,.2f} TL")
    print(f"Dolu Slot           : {last_chk['dolu_slot']}")
    print(f"Bugün Alım Yapıldı? : {last_chk['alim_yapildi_mi']}")
    print(f"Bugün Satım Yapıldı?: {last_chk['satim_yapildi_mi']}")
    print(f"Bekleyen Emirler    : {len(pend)} adet | Sinyale Çok Yakın Hisse: {near_cnt} adet")
    if pend:
        for p in pend:
            print(f"  -> [{p['tip']}] {p['sembol']} ({p['strateji_adi']}) @ Ref Kapanış: {p['referans_kapanis']} TL")
    print(f"Web Dashboard Hazır : {index_path}")


if __name__ == "__main__":
    main()

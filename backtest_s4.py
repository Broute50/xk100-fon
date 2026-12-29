#!/usr/bin/env python3
"""
BIST Katılım 100 (XK100) - 4. Model: 150 SMA Kesişim (20-50-150) Backtest Motoru
Hem v1 (Orijinal Pine Script) hem de v2 (Kör Noktalar Giderilmiş Güncel Model 4) destekler.

v2 Güncellemeleri:
1) Kör Nokta 1 Çözümü (s4AlKosul3 - Trend Devamı / Yeniden Giriş):
   (sma50 >= sma150) ve (sma20 > sma50) ve (close > sma150)
   -> Halihazırda güçlü yükseliş trendinde olan veya kısa düzeltmede stop olduktan sonra
      SMA50 hiç SMA150 altına inmeden tekrar SMA150 üstünde trende dönen hisseleri yakalar.
2) Kör Nokta 2 Çözümü (s4Sat - Sahte Kırılım Kilitlenmesini Kaldırma):
   (sma50 > sma20) ve (close < sma150) ve (close < sma20)
   -> Orijinaldeki (sma50 > sma150) zorunluluğu kaldırılarak sahte kırılımlarda pozisyonun
      -%75/-%87 zararda kilitlenmesi önlendi; (close < sma20) teyidi ile 1 günlük ihlal testeresi filtrelendi.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PRICES_DIR = DATA_DIR / "prices"
RESULTS_DIR = BASE_DIR / "results"

INITIAL_CAPITAL = 1_000_000.0
QTY_PERCENT = 0.95
COMMISSION_RATE = 0.001  # %0.1


@dataclass
class TradeRecord:
    sembol: str
    sirket: str
    islem_no: int
    giris_sinyal_tarihi: str
    giris_tarihi: str
    giris_fiyati: float
    giris_nedeni: str
    cikis_sinyal_tarihi: str
    cikis_tarihi: str
    cikis_fiyati: float
    adet: float
    yatirilan_tutar_tl: float
    net_kar_tl: float
    net_kar_yuzde: float
    tutma_gun: int
    durum: str  # "KAPALI" veya "AÇIK"


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Pine Script SMA(20), SMA(50), SMA(150) ile v1 ve v2 sinyallerini hesaplar."""
    out = df.copy()
    close = out["Close"].astype(float)

    out["sma20"] = close.rolling(window=20, min_periods=20).mean()
    out["sma50"] = close.rolling(window=50, min_periods=50).mean()
    out["sma150"] = close.rolling(window=150, min_periods=150).mean()

    prev_close = close.shift(1)
    prev_sma150 = out["sma150"].shift(1)

    valid_cross = out["sma150"].notna() & prev_sma150.notna()
    out["fiyat150Yukari"] = valid_cross & (close > out["sma150"]) & (prev_close <= prev_sma150)
    out["fiyat150Asagi"] = valid_cross & (close < out["sma150"]) & (prev_close >= prev_sma150)

    valid_all = out["sma20"].notna() & out["sma50"].notna() & out["sma150"].notna()

    # Ortak Koşul 1 & Koşul 2 (SMA50 < SMA150 dip/dönüş bölgesi)
    out["s4AlKosul1"] = (
        valid_all
        & (out["sma20"] > out["sma50"])
        & (out["sma50"] < out["sma150"])
        & out["fiyat150Yukari"]
    )
    out["s4AlKosul2"] = (
        valid_all
        & (out["sma20"] < out["sma50"])
        & (out["sma150"] > out["sma50"])
        & (out["fiyat150Yukari"] | (close > out["sma150"]))
    )

    # --- v1 (Orijinal Model 4) ---
    out["s4Al_v1"] = out["s4AlKosul1"] | out["s4AlKosul2"]
    out["s4Sat_v1"] = (
        valid_all
        & (out["sma50"] > out["sma20"])
        & (out["sma50"] > out["sma150"])
        & (out["fiyat150Asagi"] | (close < out["sma150"]))
    )

    # --- v2 (Kör Noktalar Giderilmiş Güncel Model 4) ---
    # Kör Nokta 1 Çözümü: SMA50 >= SMA150 iken güçlü trend devamı / yeniden giriş
    out["s4AlKosul3"] = (
        valid_all
        & (out["sma50"] >= out["sma150"])
        & (out["sma20"] > out["sma50"])
        & (close > out["sma150"])
    )
    out["s4Al_v2"] = out["s4AlKosul1"] | out["s4AlKosul2"] | out["s4AlKosul3"]

    # Kör Nokta 2 Çözümü: sma50 > sma150 kilidi kaldırıldı + close < sma20 teyidi eklendi
    out["s4Sat_v2"] = (
        valid_all
        & (out["sma50"] > out["sma20"])
        & (out["fiyat150Asagi"] | (close < out["sma150"]))
        & (close < out["sma20"])
    )

    # Geriye dönük uyumluluk için varsayılan kolonları v2 yap
    out["s4Al_raw"] = out["s4Al_v2"]
    out["s4Sat_raw"] = out["s4Sat_v2"]

    return out


def backtest_single_stock(
    sembol: str,
    sirket: str,
    sektor: str,
    df: pd.DataFrame,
    start_date: pd.Timestamp,
    version: str = "v2",
) -> Tuple[Optional[Dict], List[TradeRecord], pd.Series]:
    """
    Tek bir hisse üzerinde Pine Script v5 Strategy 4 (v1 veya v2) backtest'ini çalıştırır.
    """
    if df is None or len(df) < 155:
        return None, [], pd.Series(dtype=float)

    ind = compute_indicators(df)
    ind.index = pd.to_datetime(ind.index).tz_localize(None)
    ind = ind.sort_index()

    in_window = ind.index >= start_date
    if in_window.sum() < 10:
        return None, [], pd.Series(dtype=float)

    al_col = "s4Al_v2" if version == "v2" else "s4Al_v1"
    sat_col = "s4Sat_v2" if version == "v2" else "s4Sat_v1"

    s4_al = (ind[al_col] & in_window).to_numpy()
    s4_sat = (ind[sat_col] & in_window).to_numpy()
    k1_arr = ind["s4AlKosul1"].to_numpy()
    k2_arr = ind["s4AlKosul2"].to_numpy()

    opens = ind["Open"].astype(float).to_numpy()
    closes = ind["Close"].astype(float).to_numpy()
    sma150_valid = ind["sma150"].notna().to_numpy()
    dates = ind.index

    active_mask = (dates >= start_date) & sma150_valid
    if not active_mask.any():
        return None, [], pd.Series(dtype=float)

    first_active_idx = int(np.argmax(active_mask))
    first_active_date = dates[first_active_idx]
    last_date = dates[-1]

    cash = INITIAL_CAPITAL
    shares = 0.0
    in_pos = False

    entry_px = 0.0
    entry_date = None
    entry_sig_date = None
    entry_reason = ""
    equity_before_entry = INITIAL_CAPITAL

    trades: List[TradeRecord] = []
    trade_no = 0
    bars_in_pos = 0
    equity_curve = np.full(len(ind), np.nan, dtype=float)

    # Sağ Üst Pano (%100 bileşik simGuncelle)
    p4 = False
    e4 = 0.0
    q4 = 100.0

    for i in range(first_active_idx, len(ind)):
        if i > first_active_idx:
            al_prev = bool(s4_al[i - 1])
            sat_prev = bool(s4_sat[i - 1])
            open_px = opens[i]

            if (not in_pos) and al_prev and open_px > 0:
                alloc_tl = cash * QTY_PERCENT
                comm_tl = alloc_tl * COMMISSION_RATE
                if alloc_tl + comm_tl > cash:
                    alloc_tl = cash / (1.0 + COMMISSION_RATE)
                    comm_tl = alloc_tl * COMMISSION_RATE

                equity_before_entry = cash
                shares = alloc_tl / open_px
                cash -= (alloc_tl + comm_tl)
                in_pos = True
                entry_px = open_px
                entry_date = dates[i]
                entry_sig_date = dates[i - 1]
                if k1_arr[i - 1]:
                    entry_reason = "Koşul 1 (20>50, 50<150, Yukarı Kesişim)"
                elif k2_arr[i - 1]:
                    entry_reason = "Koşul 2 (20<50, 150>50, Fiyat>150)"
                else:
                    entry_reason = "Koşul 3 (20>50>=150, Trend Devamı)"

            elif in_pos and sat_prev and open_px > 0:
                gross_proceeds = shares * open_px
                exit_comm = gross_proceeds * COMMISSION_RATE
                cash += (gross_proceeds - exit_comm)

                trade_no += 1
                net_pnl_tl = cash - equity_before_entry
                net_pnl_pct = (net_pnl_tl / (shares * entry_px)) * 100.0 if (shares * entry_px) > 0 else 0.0
                hold_days = (dates[i] - entry_date).days

                trades.append(
                    TradeRecord(
                        sembol=sembol,
                        sirket=sirket,
                        islem_no=trade_no,
                        giris_sinyal_tarihi=entry_sig_date.strftime("%Y-%m-%d"),
                        giris_tarihi=entry_date.strftime("%Y-%m-%d"),
                        giris_fiyati=round(entry_px, 4),
                        giris_nedeni=entry_reason,
                        cikis_sinyal_tarihi=dates[i - 1].strftime("%Y-%m-%d"),
                        cikis_tarihi=dates[i].strftime("%Y-%m-%d"),
                        cikis_fiyati=round(open_px, 4),
                        adet=round(shares, 4),
                        yatirilan_tutar_tl=round(shares * entry_px, 2),
                        net_kar_tl=round(net_pnl_tl, 2),
                        net_kar_yuzde=round(net_pnl_pct, 2),
                        tutma_gun=hold_days,
                        durum="KAPALI",
                    )
                )
                shares = 0.0
                in_pos = False

            if (not p4) and al_prev and open_px > 0:
                p4 = True
                e4 = open_px
                q4 = q4 * (1.0 - COMMISSION_RATE)
            elif p4 and sat_prev and open_px > 0:
                p4 = False
                oran = (open_px / e4) if e4 > 0 else 1.0
                q4 = q4 * oran * (1.0 - COMMISSION_RATE)

        if in_pos:
            bars_in_pos += 1

        equity_curve[i] = cash + (shares * closes[i] if in_pos else 0.0)

    open_pnl_pct = 0.0
    if in_pos:
        last_close = closes[-1]
        est_gross = shares * last_close
        open_pnl_tl = (cash + est_gross) - equity_before_entry
        open_pnl_pct = (open_pnl_tl / (shares * entry_px)) * 100.0 if (shares * entry_px) > 0 else 0.0
        trades.append(
            TradeRecord(
                sembol=sembol,
                sirket=sirket,
                islem_no=trade_no + 1,
                giris_sinyal_tarihi=entry_sig_date.strftime("%Y-%m-%d"),
                giris_tarihi=entry_date.strftime("%Y-%m-%d"),
                giris_fiyati=round(entry_px, 4),
                giris_nedeni=entry_reason,
                cikis_sinyal_tarihi="-",
                cikis_tarihi=last_date.strftime("%Y-%m-%d"),
                cikis_fiyati=round(last_close, 4),
                adet=round(shares, 4),
                yatirilan_tutar_tl=round(shares * entry_px, 2),
                net_kar_tl=round(open_pnl_tl, 2),
                net_kar_yuzde=round(open_pnl_pct, 2),
                tutma_gun=(last_date - entry_date).days,
                durum="AÇIK",
            )
        )

    eq_series = pd.Series(equity_curve[first_active_idx:], index=dates[first_active_idx:])
    final_equity = float(eq_series.iloc[-1])
    total_net_profit_tl = final_equity - INITIAL_CAPITAL
    total_return_pct = (total_net_profit_tl / INITIAL_CAPITAL) * 100.0

    pano_return_pct = ((q4 * (closes[-1] / e4)) - 100.0) if (p4 and e4 > 0) else (q4 - 100.0)

    bh_start_px = closes[first_active_idx]
    bh_end_px = closes[-1]
    bh_return_pct = ((bh_end_px / bh_start_px) - 1.0) * 100.0 if bh_start_px > 0 else 0.0

    running_max = eq_series.cummax()
    drawdowns = (eq_series - running_max) / running_max * 100.0
    max_dd_pct = float(drawdowns.min())

    daily_ret = eq_series.pct_change().dropna()
    if len(daily_ret) > 2 and daily_ret.std() > 0:
        sharpe = float((daily_ret.mean() / daily_ret.std()) * np.sqrt(252))
    else:
        sharpe = 0.0

    elapsed_years = max((last_date - first_active_date).days / 365.25, 0.1)
    cagr_pct = ((final_equity / INITIAL_CAPITAL) ** (1.0 / elapsed_years) - 1.0) * 100.0 if final_equity > 0 else -100.0

    closed_trades = [t for t in trades if t.durum == "KAPALI"]
    n_closed = len(closed_trades)
    wins = [t for t in closed_trades if t.net_kar_tl > 0]
    losses = [t for t in closed_trades if t.net_kar_tl <= 0]
    n_wins = len(wins)
    win_rate_pct = (n_wins / n_closed * 100.0) if n_closed > 0 else 0.0

    gross_profit = sum(t.net_kar_tl for t in wins)
    gross_loss = abs(sum(t.net_kar_tl for t in losses))
    if gross_loss > 0:
        profit_factor = round(gross_profit / gross_loss, 2)
    elif gross_profit > 0:
        profit_factor = 99.99
    else:
        profit_factor = 0.0

    avg_trade_pct = float(np.mean([t.net_kar_yuzde for t in closed_trades])) if n_closed > 0 else 0.0
    avg_hold_days = float(np.mean([t.tutma_gun for t in closed_trades])) if n_closed > 0 else 0.0
    total_active_bars = len(eq_series)
    exposure_pct = (bars_in_pos / total_active_bars * 100.0) if total_active_bars > 0 else 0.0

    son_bar_al_sinyali = bool(s4_al[-1]) and (not in_pos)
    son_bar_sat_sinyali = bool(s4_sat[-1]) and in_pos

    summary = {
        "Sembol": sembol,
        "Şirket": sirket,
        "Sektör": sektor,
        "Test Başlangıç": first_active_date.strftime("%Y-%m-%d"),
        "Test Bitiş": last_date.strftime("%Y-%m-%d"),
        "Başlangıç Sermaye (TL)": INITIAL_CAPITAL,
        "Son Özkaynak (TL)": round(final_equity, 2),
        "Net Kâr (TL)": round(total_net_profit_tl, 2),
        "Toplam Getiri (%)": round(total_return_pct, 2),
        "Pano Getirisi %100 (%)": round(pano_return_pct, 2),
        "CAGR Yıllık (%)": round(cagr_pct, 2),
        "Al-Tut Getirisi (%)": round(bh_return_pct, 2),
        "Strateji - AlTut Farkı (%)": round(total_return_pct - bh_return_pct, 2),
        "Max Drawdown (%)": round(max_dd_pct, 2),
        "Kapalı İşlem Sayısı": n_closed,
        "Kazanan İşlem": n_wins,
        "Başarı Oranı (%)": round(win_rate_pct, 2),
        "Profit Factor": profit_factor,
        "Ort. İşlem Getirisi (%)": round(avg_trade_pct, 2),
        "Ort. Tutma Süresi (Gün)": round(avg_hold_days, 1),
        "Piyasada Kalma (%)": round(exposure_pct, 1),
        "Sharpe Oranı": round(sharpe, 2),
        "Güncel Durum": "AÇIK" if in_pos else "NAKİT",
        "Açık Poz. Kâr/Zarar (%)": round(open_pnl_pct, 2) if in_pos else 0.0,
        "Son Bar Sinyali": "YENİ AL" if son_bar_al_sinyali else ("YENİ SAT" if son_bar_sat_sinyali else "-"),
    }

    return summary, trades, eq_series

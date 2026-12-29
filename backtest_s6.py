#!/usr/bin/env python3
"""
BIST Katılım 100 (XK100) - 6. Model: RSI 50 / RSI-Based EMA 150 (>50 Middle Band) Backtest Motoru
ve Model 4 v2 (150 SMA Kesişim) ile Birebir Karşılaştırma Raporu.

6. Model Kuralları (Pine Script v5 Birebir):
- rsi50          = ta.rsi(close, 50)
- rsiBasedEma150 = ta.ema(rsi50, 150)
- AL             = ta.crossover(rsi50, rsiBasedEma150) and (rsiBasedEma150 > 50.0)
- SAT            = ta.crossunder(rsi50, rsiBasedEma150)
- Sermaye: 1,000,000 TL | Pozisyon: %95 Özkaynak | Komisyon: %0.1
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backtest_s4 import (
    COMMISSION_RATE,
    DATA_DIR,
    INITIAL_CAPITAL,
    PRICES_DIR,
    QTY_PERCENT,
    RESULTS_DIR,
    TradeRecord,
    backtest_single_stock as backtest_s4_stock,
)


def pine_rma(src: np.ndarray, length: int) -> np.ndarray:
    """Pine Script ta.rma(src, length) birebir uygulaması (ilk `length` geçerli değerin SMA'sı ile başlar)."""
    out = np.full(len(src), np.nan, dtype=float)
    valid_idx = np.where(~np.isnan(src))[0]
    if len(valid_idx) < length:
        return out
    first_end = valid_idx[length - 1]
    out[first_end] = float(np.mean(src[valid_idx[:length]]))
    alpha = 1.0 / float(length)
    for i in range(first_end + 1, len(src)):
        if np.isnan(src[i]):
            out[i] = np.nan
        else:
            out[i] = alpha * src[i] + (1.0 - alpha) * out[i - 1]
    return out


def pine_rsi(close: np.ndarray, length: int = 50) -> np.ndarray:
    """Pine Script ta.rsi(close, length) birebir uygulaması."""
    diff = np.empty(len(close), dtype=float)
    diff[0] = np.nan
    diff[1:] = close[1:] - close[:-1]
    u = np.where(np.isnan(diff), np.nan, np.maximum(diff, 0.0))
    d = np.where(np.isnan(diff), np.nan, np.maximum(-diff, 0.0))

    rma_u = pine_rma(u, length)
    rma_d = pine_rma(d, length)

    out = np.full(len(close), np.nan, dtype=float)
    valid = (~np.isnan(rma_u)) & (~np.isnan(rma_d))
    for i in np.where(valid)[0]:
        if rma_d[i] == 0.0:
            out[i] = 100.0 if rma_u[i] > 0 else 50.0
        else:
            rs = rma_u[i] / rma_d[i]
            out[i] = 100.0 - (100.0 / (1.0 + rs))
    return out


def pine_ema(src: np.ndarray, length: int = 150) -> np.ndarray:
    """Pine Script ta.ema(src, length) birebir uygulaması (ilk `length` geçerli değerin SMA'sı ile başlar)."""
    out = np.full(len(src), np.nan, dtype=float)
    valid_idx = np.where(~np.isnan(src))[0]
    if len(valid_idx) < length:
        return out
    first_end = valid_idx[length - 1]
    out[first_end] = float(np.mean(src[valid_idx[:length]]))
    alpha = 2.0 / (float(length) + 1.0)
    for i in range(first_end + 1, len(src)):
        if np.isnan(src[i]):
            out[i] = np.nan
        else:
            out[i] = alpha * src[i] + (1.0 - alpha) * out[i - 1]
    return out


def compute_s6_indicators(df: pd.DataFrame, rsi_len: int = 50, ema_len: int = 150, mid_band: float = 50.0) -> pd.DataFrame:
    out = df.copy()
    closes = out["Close"].astype(float).to_numpy()

    rsi = pine_rsi(closes, rsi_len)
    rsi_ema = pine_ema(rsi, ema_len)

    out["rsi50"] = rsi
    out["rsiEma150"] = rsi_ema

    prev_rsi = out["rsi50"].shift(1)
    prev_ema = out["rsiEma150"].shift(1)
    valid_cross = out["rsi50"].notna() & out["rsiEma150"].notna() & prev_rsi.notna() & prev_ema.notna()

    # RSI 50 çizgisi RSI-based EMA 150 çizgisini alttan yukarı keser
    out["rsiYukariKesis"] = valid_cross & (out["rsi50"] > out["rsiEma150"]) & (prev_rsi <= prev_ema)
    # RSI 50 çizgisi RSI-based EMA 150 çizgisini yukarıdan aşağı keser
    out["rsiAsagiKesis"] = valid_cross & (out["rsi50"] < out["rsiEma150"]) & (prev_rsi >= prev_ema)

    out["s6Al_raw"] = out["rsiYukariKesis"] & (out["rsiEma150"] > mid_band)
    out["s6Sat_raw"] = out["rsiAsagiKesis"]
    return out


def backtest_s6_stock(
    sembol: str,
    sirket: str,
    sektor: str,
    df: pd.DataFrame,
    start_date: pd.Timestamp,
) -> Tuple[Optional[Dict], List[TradeRecord], pd.Series]:
    if df is None or len(df) < 205:
        return None, [], pd.Series(dtype=float)

    ind = compute_s6_indicators(df)
    ind.index = pd.to_datetime(ind.index).tz_localize(None)
    ind = ind.sort_index()

    in_window = ind.index >= start_date
    if in_window.sum() < 10:
        return None, [], pd.Series(dtype=float)

    s6_al = (ind["s6Al_raw"] & in_window).to_numpy()
    s6_sat = (ind["s6Sat_raw"] & in_window).to_numpy()

    opens = ind["Open"].astype(float).to_numpy()
    closes = ind["Close"].astype(float).to_numpy()
    rsi_arr = ind["rsi50"].to_numpy()
    ema_arr = ind["rsiEma150"].to_numpy()
    ema_valid = ind["rsiEma150"].notna().to_numpy()
    dates = ind.index

    active_mask = (dates >= start_date) & ema_valid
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

    p6 = False
    e6 = 0.0
    q6 = 100.0

    for i in range(first_active_idx, len(ind)):
        if i > first_active_idx:
            al_prev = bool(s6_al[i - 1])
            sat_prev = bool(s6_sat[i - 1])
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
                entry_reason = f"RSI50({rsi_arr[i-1]:.1f}) > EMA150({ema_arr[i-1]:.1f}) > 50"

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

            if (not p6) and al_prev and open_px > 0:
                p6 = True
                e6 = open_px
                q6 = q6 * (1.0 - COMMISSION_RATE)
            elif p6 and sat_prev and open_px > 0:
                p6 = False
                oran = (open_px / e6) if e6 > 0 else 1.0
                q6 = q6 * oran * (1.0 - COMMISSION_RATE)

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
    pano_return_pct = ((q6 * (closes[-1] / e6)) - 100.0) if (p6 and e6 > 0) else (q6 - 100.0)

    bh_start_px = closes[first_active_idx]
    bh_end_px = closes[-1]
    bh_return_pct = ((bh_end_px / bh_start_px) - 1.0) * 100.0 if bh_start_px > 0 else 0.0

    running_max = eq_series.cummax()
    drawdowns = (eq_series - running_max) / running_max * 100.0
    max_dd_pct = float(drawdowns.min())

    daily_ret = eq_series.pct_change().dropna()
    sharpe = float((daily_ret.mean() / daily_ret.std()) * np.sqrt(252)) if len(daily_ret) > 2 and daily_ret.std() > 0 else 0.0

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
    exposure_pct = (bars_in_pos / len(eq_series) * 100.0) if len(eq_series) > 0 else 0.0

    son_bar_al = bool(s6_al[-1]) and (not in_pos)
    son_bar_sat = bool(s6_sat[-1]) and in_pos

    summary = {
        "Sembol": sembol,
        "Şirket": sirket,
        "Sektör": sektor,
        "Test Başlangıç": first_active_date.strftime("%Y-%m-%d"),
        "Test Bitiş": last_date.strftime("%Y-%m-%d"),
        "Son RSI(50)": round(float(rsi_arr[-1]), 2),
        "Son RSI-EMA(150)": round(float(ema_arr[-1]), 2),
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
        "Son Bar Sinyali": "YENİ AL" if son_bar_al else ("YENİ SAT" if son_bar_sat else "-"),
    }
    return summary, trades, eq_series


def summarize_model(df_sum: pd.DataFrame, df_trd: pd.DataFrame) -> Dict:
    n = len(df_sum)
    prof = int((df_sum["Toplam Getiri (%)"] > 0).sum())
    no_trade = int(((df_sum["Kapalı İşlem Sayısı"] == 0) & (df_sum["Güncel Durum"] == "NAKİT")).sum())
    beat = int((df_sum["Strateji - AlTut Farkı (%)"] > 0).sum())
    opn = df_sum[df_sum["Güncel Durum"] == "AÇIK"]
    open_cnt = len(opn)
    worst_open = round(float(opn["Açık Poz. Kâr/Zarar (%)"].min()), 2) if open_cnt > 0 else 0.0

    closed = df_trd[df_trd["durum"] == "KAPALI"] if not df_trd.empty else pd.DataFrame()
    n_closed = len(closed)
    wr = round(float((closed["net_kar_tl"] > 0).mean() * 100.0), 2) if n_closed > 0 else 0.0
    avg_hold = round(float(closed["tutma_gun"].mean()), 1) if n_closed > 0 else 0.0
    avg_trd_ret = round(float(closed["net_kar_yuzde"].mean()), 2) if n_closed > 0 else 0.0
    med_trd_ret = round(float(closed["net_kar_yuzde"].median()), 2) if n_closed > 0 else 0.0
    worst_closed = round(float(closed["net_kar_yuzde"].min()), 2) if n_closed > 0 else 0.0

    return {
        "n_stocks": n,
        "profitable": prof,
        "profitable_pct": round(prof / n * 100.0, 1) if n else 0.0,
        "no_trade_stocks": no_trade,
        "beat_bh": beat,
        "beat_bh_pct": round(beat / n * 100.0, 1) if n else 0.0,
        "mean_return": round(float(df_sum["Toplam Getiri (%)"].mean()), 2),
        "median_return": round(float(df_sum["Toplam Getiri (%)"].median()), 2),
        "mean_cagr": round(float(df_sum["CAGR Yıllık (%)"].mean()), 2),
        "median_cagr": round(float(df_sum["CAGR Yıllık (%)"].median()), 2),
        "mean_mdd": round(float(df_sum["Max Drawdown (%)"].mean()), 2),
        "median_mdd": round(float(df_sum["Max Drawdown (%)"].median()), 2),
        "mean_exposure": round(float(df_sum["Piyasada Kalma (%)"].mean()), 1),
        "mean_sharpe": round(float(df_sum["Sharpe Oranı"].mean()), 2),
        "n_closed": n_closed,
        "win_rate": wr,
        "avg_trade_ret": avg_trd_ret,
        "med_trade_ret": med_trd_ret,
        "avg_hold": avg_hold,
        "open_cnt": open_cnt,
        "worst_open": worst_open,
        "worst_closed": worst_closed,
    }


def export_excel(
    df_kpi: pd.DataFrame,
    df_s6: pd.DataFrame,
    df_comp: pd.DataFrame,
    df_trades_s6: pd.DataFrame,
    out_path: Path,
) -> None:
    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="1E293B")
    header_font = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
    green_fill = PatternFill("solid", fgColor="DCFCE7")
    red_fill = PatternFill("solid", fgColor="FEE2E2")
    blue_fill = PatternFill("solid", fgColor="DBEAFE")
    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    def write_sheet(ws, df: pd.DataFrame, highlight_col: str = ""):
        cols = list(df.columns)
        for c_idx, col_name in enumerate(cols, start=1):
            cell = ws.cell(row=1, column=c_idx, value=col_name)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = thin_border
        ws.row_dimensions[1].height = 28
        ws.freeze_panes = "A2"

        for r_idx, row in enumerate(df.itertuples(index=False), start=2):
            for c_idx, val in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx, value=val)
                cell.border = thin_border
                col_name = cols[c_idx - 1]
                if isinstance(val, (int, float)):
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                    if "(TL)" in col_name or "Özkaynak" in col_name or "Sermaye" in col_name or "tutar" in col_name:
                        cell.number_format = "#,##0"
                    elif "(%)" in col_name or "Fark" in col_name or "yuzde" in col_name:
                        cell.number_format = "+0.00;-0.00;0.00"
                    elif isinstance(val, float):
                        cell.number_format = "0.00"
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")

                if col_name == highlight_col and isinstance(val, (int, float)):
                    cell.fill = green_fill if val >= 0 else red_fill
                elif col_name in ("Güncel Durum", "S6 Durum", "durum") and val == "AÇIK":
                    cell.fill = blue_fill

        for c_idx, col_name in enumerate(cols, start=1):
            max_len = max(
                len(str(col_name)),
                max((len(str(v)) for v in df.iloc[:, c_idx - 1].head(200)), default=8),
            )
            ws.column_dimensions[get_column_letter(c_idx)].width = min(max(max_len + 4, 12), 40)

    ws1 = wb.active
    ws1.title = "Model 6 vs Model 4 v2 Özet"
    write_sheet(ws1, df_kpi)

    ws2 = wb.create_sheet("Model 6 Hisse Sonuçları")
    write_sheet(ws2, df_s6, highlight_col="Toplam Getiri (%)")

    ws3 = wb.create_sheet("Hisse Bazlı S6 vs S4v2")
    write_sheet(ws3, df_comp, highlight_col="S6 - S4v2 Fark (%)")

    ws4 = wb.create_sheet("Model 6 Açık Pozisyonlar")
    df_open = df_s6[df_s6["Güncel Durum"] == "AÇIK"].copy()
    if not df_open.empty:
        write_sheet(ws4, df_open, highlight_col="Açık Poz. Kâr/Zarar (%)")

    ws5 = wb.create_sheet("Model 6 Tüm İşlemler")
    if not df_trades_s6.empty:
        write_sheet(ws5, df_trades_s6, highlight_col="net_kar_yuzde")

    wb.save(out_path)


def export_html_s6(df_comp: pd.DataFrame, m6: Dict, m4: Dict, period: str, out_path: Path) -> None:
    records_json = json.dumps(df_comp.to_dict(orient="records"), ensure_ascii=False)
    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BIST Katılım 100 — 6. Model (RSI 50 / RSI-EMA 150) vs 4. Model v2 Karşılaştırması</title>
<style>
  :root {{
    --bg: #0f172a; --card: #1e293b; --border: #334155;
    --text: #f8fafc; --muted: #94a3b8;
    --green: #22c55e; --red: #ef4444; --blue: #38bdf8; --amber: #f59e0b;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding: 24px; line-height: 1.5; }}
  .container {{ max-width: 1520px; margin: 0 auto; }}
  header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 16px; margin-bottom: 20px; padding-bottom: 16px; border-bottom: 1px solid var(--border); }}
  h1 {{ font-size: 1.5rem; font-weight: 700; }}
  .subtitle {{ color: var(--muted); font-size: 0.9rem; margin-top: 4px; }}
  .badge {{ background: rgba(56,189,248,0.15); color: var(--blue); border: 1px solid rgba(56,189,248,0.35); padding: 6px 12px; border-radius: 8px; font-size: 0.85rem; font-weight: 600; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-bottom: 22px; }}
  .kpi {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }}
  .kpi-label {{ color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }}
  .kpi-val {{ font-size: 1.45rem; font-weight: 700; margin-top: 6px; }}
  .kpi-sub {{ font-size: 0.82rem; color: var(--muted); margin-top: 4px; }}
  .pos {{ color: var(--green); }}
  .neg {{ color: var(--red); }}
  .rules-box {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 20px; font-size: 0.88rem; color: var(--muted); }}
  .rules-box code {{ color: var(--amber); background: rgba(245,158,11,0.1); padding: 2px 6px; border-radius: 4px; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; align-items: center; background: var(--card); padding: 14px; border-radius: 12px; border: 1px solid var(--border); }}
  input, select {{ background: var(--bg); color: var(--text); border: 1px solid var(--border); padding: 8px 12px; border-radius: 8px; font-size: 0.9rem; }}
  input {{ min-width: 240px; }}
  .table-wrap {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.85rem; white-space: nowrap; }}
  th, td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); text-align: right; }}
  th:nth-child(1), th:nth-child(2), td:nth-child(1), td:nth-child(2) {{ text-align: left; }}
  th {{ background: #162032; color: var(--muted); font-weight: 600; cursor: pointer; user-select: none; position: sticky; top: 0; }}
  th:hover {{ color: var(--text); }}
  tr:hover td {{ background: rgba(255,255,255,0.03); }}
  .pill {{ padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; }}
  .pill-open {{ background: rgba(34,197,94,0.18); color: var(--green); }}
  .pill-cash {{ background: rgba(148,163,184,0.15); color: var(--muted); }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>BIST Katılım 100 (XK100) — 6. Model: RSI(50) / RSI-EMA(150) Backtest &amp; Karşılaştırma</h1>
      <div class="subtitle">Son 5 Yıl Günlük (1G) | Sermaye: 1.000.000 TL | Pozisyon: %95 Özkaynak | Komisyon: %0.1</div>
    </div>
    <div class="badge">{period} ({m6['n_stocks']} Hisse)</div>
  </header>

  <div class="rules-box">
    <strong>6. Model Kuralları:</strong>
    AL: <code>ta.crossover(ta.rsi(close, 50), ta.ema(rsi50, 150)) and ta.ema(rsi50, 150) &gt; 50</code> |
    SAT: <code>ta.crossunder(ta.rsi(close, 50), ta.ema(rsi50, 150))</code>
  </div>

  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-label">Model 6 Kârlı Hisse</div><div class="kpi-val pos">{m6['profitable']}/{m6['n_stocks']} (%{m6['profitable_pct']})</div><div class="kpi-sub">Model 4 v2: {m4['profitable']}/{m4['n_stocks']} (%{m4['profitable_pct']})</div></div>
    <div class="kpi"><div class="kpi-label">Model 6 Medyan Getiri</div><div class="kpi-val {'pos' if m6['median_return']>=0 else 'neg'}">%{m6['median_return']}</div><div class="kpi-sub">Model 4 v2: %{m4['median_return']}</div></div>
    <div class="kpi"><div class="kpi-label">Model 6 Ortalama Getiri</div><div class="kpi-val {'pos' if m6['mean_return']>=0 else 'neg'}">%{m6['mean_return']}</div><div class="kpi-sub">Model 4 v2: %{m4['mean_return']}</div></div>
    <div class="kpi"><div class="kpi-label">Model 6 Ort. Max Drawdown</div><div class="kpi-val neg">%{m6['mean_mdd']}</div><div class="kpi-sub">Model 4 v2: %{m4['mean_mdd']}</div></div>
    <div class="kpi"><div class="kpi-label">Model 6 Ort. Sharpe</div><div class="kpi-val">{m6['mean_sharpe']}</div><div class="kpi-sub">Model 4 v2: {m4['mean_sharpe']}</div></div>
    <div class="kpi"><div class="kpi-label">Model 6 İşlem &amp; Maruziyet</div><div class="kpi-val">{m6['n_closed']} İşlem</div><div class="kpi-sub">WR: %{m6['win_rate']} | Maruziyet: %{m6['mean_exposure']}</div></div>
  </div>

  <div class="controls">
    <input type="text" id="searchInput" placeholder="Sembol veya şirket ara (ör. ASELS, TUPRS, MAVI)...">
    <select id="statusFilter">
      <option value="ALL">Tüm Hisseler</option>
      <option value="S6_WIN">Model 6 &gt; Model 4 v2 Olanlar</option>
      <option value="AÇIK">Model 6 AÇIK Pozisyonlar</option>
    </select>
    <span id="rowCount" style="color:var(--muted);font-size:0.85rem;margin-left:auto;"></span>
  </div>

  <div class="table-wrap">
    <table id="compTable">
      <thead>
        <tr>
          <th data-key="Sembol">Sembol</th>
          <th data-key="Şirket">Şirket</th>
          <th data-key="S6 Getiri (%)">Model 6 Getiri (%)</th>
          <th data-key="S4v2 Getiri (%)">Model 4 v2 Getiri (%)</th>
          <th data-key="S6 - S4v2 Fark (%)">Fark (S6 - S4v2)</th>
          <th data-key="Al-Tut (%)">Al-Tut (%)</th>
          <th data-key="S6 Max DD (%)">S6 MaxDD (%)</th>
          <th data-key="S4v2 Max DD (%)">S4v2 MaxDD (%)</th>
          <th data-key="S6 İşlem">S6 İşlem</th>
          <th data-key="S6 Başarı (%)">S6 Başarı (%)</th>
          <th data-key="S6 Sharpe">S6 Sharpe</th>
          <th data-key="Son RSI(50)">RSI(50)</th>
          <th data-key="Son EMA(150)">EMA(150)</th>
          <th data-key="S6 Durum">S6 Durum</th>
        </tr>
      </thead>
      <tbody></tbody>
    </table>
  </div>
</div>
<script>
const DATA = {records_json};
let sortKey = "S6 Getiri (%)";
let sortAsc = false;
function fmt(v, d=2) {{
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  return Number(v).toLocaleString("tr-TR", {{minimumFractionDigits:d, maximumFractionDigits:d}});
}}
function render() {{
  const q = document.getElementById("searchInput").value.trim().toUpperCase();
  const st = document.getElementById("statusFilter").value;
  let rows = DATA.filter(r => {{
    if (st === "S6_WIN" && r["S6 - S4v2 Fark (%)"] <= 0) return false;
    if (st === "AÇIK" && r["S6 Durum"] !== "AÇIK") return false;
    if (q && !(String(r["Sembol"]).toUpperCase().includes(q) || String(r["Şirket"]).toUpperCase().includes(q))) return false;
    return true;
  }});
  rows.sort((a,b) => {{
    const va = a[sortKey], vb = b[sortKey];
    if (typeof va === "number" && typeof vb === "number") return sortAsc ? va - vb : vb - va;
    return sortAsc ? String(va).localeCompare(String(vb),"tr") : String(vb).localeCompare(String(va),"tr");
  }});
  document.querySelector("#compTable tbody").innerHTML = rows.map(r => {{
    const g6 = r["S6 Getiri (%)"], g4 = r["S4v2 Getiri (%)"], df = r["S6 - S4v2 Fark (%)"];
    const isOpen = r["S6 Durum"] === "AÇIK";
    return `<tr>
      <td><strong>${{r["Sembol"]}}</strong></td>
      <td>${{r["Şirket"]}}</td>
      <td class="${{g6>=0?'pos':'neg'}}"><strong>${{g6>=0?'+':''}}${{fmt(g6)}}%</strong></td>
      <td class="${{g4>=0?'pos':'neg'}}">${{g4>=0?'+':''}}${{fmt(g4)}}%</td>
      <td class="${{df>=0?'pos':'neg'}}"><strong>${{df>=0?'+':''}}${{fmt(df)}}%</strong></td>
      <td>${{r["Al-Tut (%)"]>=0?'+':''}}${{fmt(r["Al-Tut (%)"])}}%</td>
      <td class="neg">${{fmt(r["S6 Max DD (%)"])}}%</td>
      <td class="neg">${{fmt(r["S4v2 Max DD (%)"])}}%</td>
      <td>${{r["S6 İşlem"]}}</td>
      <td>${{fmt(r["S6 Başarı (%)"], 1)}}%</td>
      <td>${{fmt(r["S6 Sharpe"])}}</td>
      <td>${{fmt(r["Son RSI(50)"], 1)}}</td>
      <td>${{fmt(r["Son EMA(150)"], 1)}}</td>
      <td><span class="pill ${{isOpen?'pill-open':'pill-cash'}}">${{r["S6 Durum"]}}</span></td>
    </tr>`;
  }}).join("");
  document.getElementById("rowCount").textContent = `${{rows.length}} / ${{DATA.length}} hisse`;
}}
document.querySelectorAll("#compTable th").forEach(th => {{
  th.addEventListener("click", () => {{
    const k = th.dataset.key;
    if (sortKey === k) sortAsc = !sortAsc; else {{ sortKey = k; sortAsc = false; }}
    render();
  }});
}});
document.getElementById("searchInput").addEventListener("input", render);
document.getElementById("statusFilter").addEventListener("change", render);
render();
</script>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    df_const = pd.read_csv(DATA_DIR / "xk100_constituents.csv")

    loaded_dfs: Dict[str, pd.DataFrame] = {}
    all_max_dates = []
    for row in df_const.itertuples(index=False):
        p = PRICES_DIR / f"{row.Sembol}.csv"
        if p.exists():
            d = pd.read_csv(p, parse_dates=["Date"], index_col="Date")
            if not d.empty:
                loaded_dfs[row.Sembol] = d
                all_max_dates.append(d.index.max())

    latest_date = max(all_max_dates)
    start_date_5y = pd.Timestamp(
        year=latest_date.year - 5,
        month=latest_date.month,
        day=min(latest_date.day, 28),
    )
    print(f"Backtest Penceresi (5 Yıl): {start_date_5y.strftime('%Y-%m-%d')} -> {latest_date.strftime('%Y-%m-%d')}")

    sum_s6, trd_s6 = [], []
    sum_s4, trd_s4 = [], []
    skipped_s6 = []

    for row in df_const.itertuples(index=False):
        sym, comp, sec = str(row.Sembol), str(row.Sirket), str(row.Sektor)
        df_px = loaded_dfs.get(sym)
        if df_px is None:
            skipped_s6.append(f"{sym} (veri yok)")
            continue

        r6, t6, _ = backtest_s6_stock(sym, comp, sec, df_px, start_date_5y)
        r4, t4, _ = backtest_s4_stock(sym, comp, sec, df_px, start_date_5y, version="v2")
        if r6 is None or r4 is None:
            skipped_s6.append(f"{sym} (<205 bar veri)")
            continue

        sum_s6.append(r6)
        trd_s6.extend(t6)
        sum_s4.append(r4)
        trd_s4.extend(t4)

    df_s6 = pd.DataFrame(sum_s6).sort_values("Toplam Getiri (%)", ascending=False).reset_index(drop=True)
    df_s4 = pd.DataFrame(sum_s4).sort_values("Toplam Getiri (%)", ascending=False).reset_index(drop=True)
    df_t6 = pd.DataFrame([asdict(t) for t in trd_s6]) if trd_s6 else pd.DataFrame()
    df_t4 = pd.DataFrame([asdict(t) for t in trd_s4]) if trd_s4 else pd.DataFrame()

    m6 = summarize_model(df_s6, df_t6)
    m4 = summarize_model(df_s4, df_t4)

    s4_map = df_s4.set_index("Sembol")
    comp_rows = []
    for _, row6 in df_s6.iterrows():
        sym = row6["Sembol"]
        row4 = s4_map.loc[sym]
        g6 = float(row6["Toplam Getiri (%)"])
        g4 = float(row4["Toplam Getiri (%)"])
        comp_rows.append(
            {
                "Sembol": sym,
                "Şirket": row6["Şirket"],
                "Sektör": row6["Sektör"],
                "S6 Getiri (%)": round(g6, 2),
                "S4v2 Getiri (%)": round(g4, 2),
                "S6 - S4v2 Fark (%)": round(g6 - g4, 2),
                "Al-Tut (%)": float(row6["Al-Tut Getirisi (%)"]),
                "S6 Max DD (%)": float(row6["Max Drawdown (%)"]),
                "S4v2 Max DD (%)": float(row4["Max Drawdown (%)"]),
                "S6 İşlem": int(row6["Kapalı İşlem Sayısı"]),
                "S4v2 İşlem": int(row4["Kapalı İşlem Sayısı"]),
                "S6 Başarı (%)": float(row6["Başarı Oranı (%)"]),
                "S6 Profit Factor": float(row6["Profit Factor"]),
                "S6 Maruziyet (%)": float(row6["Piyasada Kalma (%)"]),
                "S6 Sharpe": float(row6["Sharpe Oranı"]),
                "S4v2 Sharpe": float(row4["Sharpe Oranı"]),
                "Son RSI(50)": float(row6["Son RSI(50)"]),
                "Son EMA(150)": float(row6["Son RSI-EMA(150)"]),
                "S6 Durum": str(row6["Güncel Durum"]),
                "S6 Açık K/Z (%)": float(row6["Açık Poz. Kâr/Zarar (%)"]),
                "S6 Son Bar Sinyali": str(row6["Son Bar Sinyali"]),
            }
        )
    df_comp = pd.DataFrame(comp_rows).sort_values("S6 Getiri (%)", ascending=False).reset_index(drop=True)

    kpi_rows = [
        ("Test Edilen Ortak XK100 Hisse Sayısı", f"{m6['n_stocks']}", f"{m4['n_stocks']}", "-"),
        ("Kârda Kapanan Hisse Sayısı", f"{m6['profitable']}/{m6['n_stocks']} (%{m6['profitable_pct']})", f"{m4['profitable']}/{m4['n_stocks']} (%{m4['profitable_pct']})", f"{m6['profitable'] - m4['profitable']:+d} Hisse"),
        ("Hiç İşlem Açmayan Hisse Sayısı", f"{m6['no_trade_stocks']}", f"{m4['no_trade_stocks']}", f"{m6['no_trade_stocks'] - m4['no_trade_stocks']:+d} Hisse"),
        ("Al-Tut (Buy & Hold) Geçen Hisse", f"{m6['beat_bh']}/{m6['n_stocks']} (%{m6['beat_bh_pct']})", f"{m4['beat_bh']}/{m4['n_stocks']} (%{m4['beat_bh_pct']})", f"{m6['beat_bh'] - m4['beat_bh']:+d} Hisse"),
        ("Ortalama Toplam Strateji Getirisi (%)", f"%{m6['mean_return']}", f"%{m4['mean_return']}", f"{m6['mean_return'] - m4['mean_return']:+.2f} Puan"),
        ("Medyan Toplam Strateji Getirisi (%)", f"%{m6['median_return']}", f"%{m4['median_return']}", f"{m6['median_return'] - m4['median_return']:+.2f} Puan"),
        ("Ortalama Yıllık Bileşik Getiri - CAGR (%)", f"%{m6['mean_cagr']}", f"%{m4['mean_cagr']}", f"{m6['mean_cagr'] - m4['mean_cagr']:+.2f} Puan"),
        ("Medyan Yıllık Bileşik Getiri - CAGR (%)", f"%{m6['median_cagr']}", f"%{m4['median_cagr']}", f"{m6['median_cagr'] - m4['median_cagr']:+.2f} Puan"),
        ("Ortalama Max Drawdown (%)", f"%{m6['mean_mdd']}", f"%{m4['mean_mdd']}", f"{m6['mean_mdd'] - m4['mean_mdd']:+.2f} Puan"),
        ("Medyan Max Drawdown (%)", f"%{m6['median_mdd']}", f"%{m4['median_mdd']}", f"{m6['median_mdd'] - m4['median_mdd']:+.2f} Puan"),
        ("Ortalama Sharpe Oranı", f"{m6['mean_sharpe']}", f"{m4['mean_sharpe']}", f"{m6['mean_sharpe'] - m4['mean_sharpe']:+.2f}"),
        ("Ortalama Piyasada Kalma Oranı (%)", f"%{m6['mean_exposure']}", f"%{m4['mean_exposure']}", f"{m6['mean_exposure'] - m4['mean_exposure']:+.1f} Puan"),
        ("Toplam Kapalı İşlem Sayısı", f"{m6['n_closed']}", f"{m4['n_closed']}", f"{m6['n_closed'] - m4['n_closed']:+d}"),
        ("Genel İşlem Başarı Oranı (Win Rate %)", f"%{m6['win_rate']}", f"%{m4['win_rate']}", f"{m6['win_rate'] - m4['win_rate']:+.2f} Puan"),
        ("Ortalama İşlem Başı Getiri (%)", f"%{m6['avg_trade_ret']}", f"%{m4['avg_trade_ret']}", f"{m6['avg_trade_ret'] - m4['avg_trade_ret']:+.2f} Puan"),
        ("Ortalama İşlem Tutma Süresi (Gün)", f"{m6['avg_hold']}", f"{m4['avg_hold']}", f"{m6['avg_hold'] - m4['avg_hold']:+.1f} Gün"),
        ("Güncel Açık Pozisyon Sayısı", f"{m6['open_cnt']}", f"{m4['open_cnt']}", f"{m6['open_cnt'] - m4['open_cnt']:+d}"),
        ("En Kötü Açık Pozisyon K/Z (%)", f"%{m6['worst_open']}", f"%{m4['worst_open']}", f"{m6['worst_open'] - m4['worst_open']:+.2f} Puan"),
        ("En Kötü Kapalı İşlem Zararı (%)", f"%{m6['worst_closed']}", f"%{m4['worst_closed']}", f"{m6['worst_closed'] - m4['worst_closed']:+.2f} Puan"),
    ]
    df_kpi = pd.DataFrame(kpi_rows, columns=["Metrik", "6. Model (RSI50 / EMA150 > 50)", "4. Model v2 (150 SMA Kesişim)", "Fark (Model 6 - Model 4 v2)"])

    df_s6.to_csv(RESULTS_DIR / "xk100_s6_ozet.csv", index=False, encoding="utf-8-sig")
    df_t6.to_csv(RESULTS_DIR / "xk100_s6_islemler.csv", index=False, encoding="utf-8-sig")
    df_comp.to_csv(RESULTS_DIR / "xk100_s6_vs_s4v2_karsilastirma.csv", index=False, encoding="utf-8-sig")

    export_excel(df_kpi, df_s6, df_comp, df_t6, RESULTS_DIR / "xk100_s6_backtest_raporu.xlsx")
    period_str = f"{start_date_5y.strftime('%Y-%m-%d')} → {latest_date.strftime('%Y-%m-%d')}"
    export_html_s6(df_comp, m6, m4, period_str, RESULTS_DIR / "xk100_s6_dashboard.html")

    print("\n================ MODEL 6 vs MODEL 4 v2 GENEL KARŞILAŞTIRMA ================")
    print(df_kpi.to_string(index=False))
    if skipped_s6:
        print(f"Atlanan Hisseler ({len(skipped_s6)}): {skipped_s6}")

    s6_better = int((df_comp["S6 - S4v2 Fark (%)"] > 0).sum())
    s4_better = int((df_comp["S6 - S4v2 Fark (%)"] < 0).sum())
    print(f"\nHisse Bazlı Üstünlük -> Model 6 Üstün: {s6_better} hisse | Model 4 v2 Üstün: {s4_better} hisse")

    print("\n--- Model 6 En Yüksek Getirili İlk 15 Hisse ---")
    cols6 = ["Sembol", "S6 Getiri (%)", "S4v2 Getiri (%)", "Al-Tut (%)", "S6 Max DD (%)", "S6 İşlem", "S6 Başarı (%)", "S6 Sharpe", "S6 Maruziyet (%)", "S6 Durum"]
    print(df_comp[cols6].head(15).to_string(index=False))

    print("\n--- Model 6'nın Model 4 v2'yi En Çok Geçtiği İlk 10 Hisse ---")
    print(df_comp.sort_values("S6 - S4v2 Fark (%)", ascending=False)[["Sembol", "S6 Getiri (%)", "S4v2 Getiri (%)", "S6 - S4v2 Fark (%)", "S6 Max DD (%)", "S4v2 Max DD (%)", "S6 İşlem", "S6 Durum"]].head(10).to_string(index=False))

    print("\n--- Model 6 Güncel Açık Pozisyonlar ---")
    op6 = df_comp[df_comp["S6 Durum"] == "AÇIK"].sort_values("S6 Açık K/Z (%)", ascending=False)
    print(op6[["Sembol", "Şirket", "S6 Açık K/Z (%)", "S6 Getiri (%)", "Son RSI(50)", "Son EMA(150)", "S6 Son Bar Sinyali"]].to_string(index=False) if not op6.empty else "Açık pozisyon yok.")


if __name__ == "__main__":
    main()

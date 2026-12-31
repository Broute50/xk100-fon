#!/usr/bin/env python3
"""
XK100 Şampiyonlar Fonu — Bağımsız 3 Yıllık ve 5 Yıllık Geçmiş Dönem Fon Backtest Motoru.

ÖNEMLİ: Bu betik canlı fon dosyalarına (fund_data/fund_state.json ve docs/index.html)
KESİNLİKLE DOKUNMAZ (salt-okunur çalışır). Tüm çıktılarını yalnızca results/ klasörüne yazar.

Simüle Edilen Fon Kuralları (fund_manager.py ile %100 birebir):
- Başlangıç Kasası     : 1,000,000.00 TL (Birim Pay: 1.000000 TL)
- Maksimum Açık Hisse  : Aynı anda en fazla 5 hisse
- Pozisyon Büyüklüğü   : Boş slot başına kalan nakdin eşit payı (cash / bos_slot)
- Komisyon             : %0.1 (BIST alış ve satış komisyonu)
- Sinyal & Emir        : Bar kapanışında oluşan YENİ AL (flat->long) / SAT sinyali ertesi gün Open'da işlenir
- Öncelik              : Aynı gün boş slottan fazla AL sinyali gelirse öncelik puanı yüksek olan seçilir
- Grup 5 Özel Kuralı   : +%20 hedefte veya Anomali uyarısında %50 kısmi kâr alır
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from backtest_all_6 import (
    STRATEGY_NAMES,
    prepare_all_indicators,
    simulate_s5,
    simulate_standard,
)
from fund_manager import (
    COMMISSION_RATE,
    DATA_DIR,
    FUND_DIR,
    INITIAL_CAPITAL,
    INITIAL_UNITS,
    MAX_SLOTS,
    PRICES_DIR,
    UNIVERSE_PATH,
    analyze_stock_signals,
)

BASE_DIR = Path(__file__).resolve().parent
RESULTS_DIR = BASE_DIR / "results"


def run_portfolio_simulation(
    start_date: pd.Timestamp,
    end_date: pd.Timestamp,
    universe_map: Dict[str, Dict[str, Any]],
    timelines: Dict[str, pd.DataFrame],
    all_raw_dfs: Dict[str, pd.DataFrame],
) -> Dict[str, Any]:
    """Belirtilen tarih aralığında 5 slotlu 1.000.000 TL kasalı fonu gün gün simüle eder."""
    all_dates = sorted(
        {
            d
            for ind in timelines.values()
            for d in ind.index
            if start_date <= d <= end_date
        }
    )
    if len(all_dates) < 5:
        raise RuntimeError("Simülasyon için yeterli işlem günü bulunamadı.")

    # Tüm piyasa tarihleri dizisi (bir önceki işlem gününü bulmak için)
    full_dates = sorted({d for ind in timelines.values() for d in ind.index if d <= end_date})
    date_to_idx = {d: idx for idx, d in enumerate(full_dates)}

    cash = INITIAL_CAPITAL
    total_comm = 0.0
    open_pos: Dict[str, Dict[str, Any]] = {}
    closed_trades: List[Dict[str, Any]] = []
    nav_rows: List[Dict[str, Any]] = []
    skipped_signals_count = 0

    first_sim_day = all_dates[0]

    for day_ts in all_dates:
        day_str = day_ts.strftime("%Y-%m-%d")
        f_idx = date_to_idx[day_ts]
        prev_ts = full_dates[f_idx - 1] if f_idx > 0 else None

        buys_cnt = 0
        sells_cnt = 0

        # İlk gün fon 1.000.000 TL nakitle kurulur; emirler kuruluş gününün akşamından itibaren ertesi sabah başlar
        if day_ts > first_sim_day and prev_ts is not None:
            # 1) Sabah Açılış: Önce SAT sinyallerini kapat
            for sym, pos in list(open_pos.items()):
                ind = timelines[sym]
                if day_ts not in ind.index or prev_ts not in ind.index:
                    continue
                strat_no = int(pos["strateji_no"])
                if bool(ind.loc[prev_ts, f"s{strat_no}Sat"]):
                    open_px = float(ind.loc[day_ts, "Open"])
                    if open_px > 0:
                        gross = float(pos["shares"]) * open_px
                        comm = gross * COMMISSION_RATE
                        net_proc = gross - comm
                        cash += net_proc
                        total_comm += comm

                        total_rec = float(pos["realized_partial_tl"]) + net_proc
                        net_pnl_tl = total_rec - float(pos["initial_cost_tl"])
                        net_pnl_pct = (net_pnl_tl / float(pos["initial_invested_tl"])) * 100.0
                        hold_days = (day_ts - pd.Timestamp(pos["giris_tarihi"])).days

                        closed_trades.append(
                            {
                                "Sembol": sym,
                                "Şirket": pos["sirket"],
                                "Grup": f"Grup {strat_no}",
                                "Strateji": pos["strateji_adi"],
                                "Giriş Tarihi": pos["giris_tarihi"],
                                "Giriş Fiyatı": round(float(pos["giris_fiyati"]), 4),
                                "Çıkış Tarihi": day_str,
                                "Çıkış Fiyatı": round(open_px, 4),
                                "Yatırılan Tutar (TL)": round(float(pos["initial_invested_tl"]), 2),
                                "Net Kâr/Zarar (TL)": round(net_pnl_tl, 2),
                                "Net Kâr/Zarar (%)": round(net_pnl_pct, 2),
                                "Tutma Süresi (Gün)": hold_days,
                                "Durum": "KAPALI",
                            }
                        )
                        sells_cnt += 1
                        del open_pos[sym]

            # 2) Grup 5 Kısmi Kâr (+%20 hedef veya Anomali %50 satış)
            for sym, pos in list(open_pos.items()):
                if int(pos["strateji_no"]) != 5 or pos["part_done"]:
                    continue
                ind = timelines[sym]
                if day_ts not in ind.index or prev_ts not in ind.index:
                    continue
                open_px = float(ind.loc[day_ts, "Open"])
                high_px = float(ind.loc[day_ts, "High"])
                anom_prev = bool(ind.loc[prev_ts, "anomaliHam"])
                hedef_px = float(pos["giris_fiyati"]) * 1.20

                fill_px = None
                if anom_prev and open_px > 0:
                    fill_px = open_px
                elif high_px >= hedef_px:
                    fill_px = max(open_px, hedef_px)

                if fill_px is not None:
                    sell_sh = float(pos["shares"]) * 0.50
                    gross = sell_sh * fill_px
                    comm = gross * COMMISSION_RATE
                    net_proc = gross - comm
                    cash += net_proc
                    total_comm += comm
                    pos["shares"] = float(pos["shares"]) - sell_sh
                    pos["part_done"] = True
                    pos["realized_partial_tl"] = float(pos["realized_partial_tl"]) + net_proc

            # 3) Sabah Açılış: Önceki akşam YENİ AL (fresh_buy) sinyali veren adaylardan boş slot kadar al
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
                ind = timelines[sym]
                open_px = float(ind.loc[day_ts, "Open"])
                if open_px <= 0:
                    continue
                if len(open_pos) < MAX_SLOTS and cash > 1000.0:
                    empty_slots = MAX_SLOTS - len(open_pos)
                    slot_budget = cash / float(empty_slots)
                    invest_tl = slot_budget / (1.0 + COMMISSION_RATE)
                    comm = invest_tl * COMMISSION_RATE
                    total_cost = invest_tl + comm
                    sh = invest_tl / open_px

                    cash = max(0.0, cash - total_cost)
                    total_comm += comm
                    meta = universe_map[sym]
                    open_pos[sym] = {
                        "sembol": sym,
                        "sirket": meta["sirket"],
                        "strateji_no": int(meta["strateji_no"]),
                        "strateji_adi": meta["strateji_adi"],
                        "giris_tarihi": day_str,
                        "giris_fiyati": open_px,
                        "shares": sh,
                        "initial_invested_tl": invest_tl,
                        "initial_cost_tl": total_cost,
                        "realized_partial_tl": 0.0,
                        "part_done": False,
                        "last_close": open_px,
                    }
                    buys_cnt += 1
                else:
                    skipped_signals_count += 1

        # 4) Akşam Kapanış Mark-to-Market
        invested_val = 0.0
        for sym, pos in open_pos.items():
            ind = timelines[sym]
            if day_ts in ind.index:
                pos["last_close"] = float(ind.loc[day_ts, "Close"])
            invested_val += float(pos["shares"]) * float(pos["last_close"])

        total_nav = cash + invested_val
        prev_nav = nav_rows[-1]["nav"] if nav_rows else INITIAL_CAPITAL
        daily_ret = (total_nav / prev_nav - 1.0) * 100.0 if prev_nav > 0 else 0.0

        nav_rows.append(
            {
                "date": day_str,
                "nav": round(total_nav, 2),
                "cash": round(cash, 2),
                "invested": round(invested_val, 2),
                "unit_price": round(total_nav / INITIAL_UNITS, 6),
                "daily_ret_pct": round(daily_ret, 4),
                "total_ret_pct": round((total_nav / INITIAL_CAPITAL - 1.0) * 100.0, 2),
                "open_slots": len(open_pos),
                "buys": buys_cnt,
                "sells": sells_cnt,
            }
        )

    # Dönem sonunda açık kalan pozisyonları da rapor listesine (AÇIK etiketiyle) ekle
    last_day_ts = all_dates[-1]
    last_day_str = last_day_ts.strftime("%Y-%m-%d")
    open_records: List[Dict[str, Any]] = []
    for sym, pos in open_pos.items():
        mkt_val = float(pos["shares"]) * float(pos["last_close"])
        net_pnl_tl = float(pos["realized_partial_tl"]) + mkt_val - float(pos["initial_cost_tl"])
        net_pnl_pct = (net_pnl_tl / float(pos["initial_invested_tl"])) * 100.0
        hold_days = (last_day_ts - pd.Timestamp(pos["giris_tarihi"])).days
        rec = {
            "Sembol": sym,
            "Şirket": pos["sirket"],
            "Grup": f"Grup {pos['strateji_no']}",
            "Strateji": pos["strateji_adi"],
            "Giriş Tarihi": pos["giris_tarihi"],
            "Giriş Fiyatı": round(float(pos["giris_fiyati"]), 4),
            "Çıkış Tarihi": last_day_str,
            "Çıkış Fiyatı": round(float(pos["last_close"]), 4),
            "Yatırılan Tutar (TL)": round(float(pos["initial_invested_tl"]), 2),
            "Net Kâr/Zarar (TL)": round(net_pnl_tl, 2),
            "Net Kâr/Zarar (%)": round(net_pnl_pct, 2),
            "Tutma Süresi (Gün)": hold_days,
            "Durum": "%50 AÇIK" if pos["part_done"] else "AÇIK",
        }
        open_records.append(rec)

    all_trades_df = pd.DataFrame(closed_trades + open_records)
    nav_df = pd.DataFrame(nav_rows)
    nav_df["dt"] = pd.to_datetime(nav_df["date"])

    # Eşit Ağırlıklı XK100 (Tüm mevcut hisseler Al-Tut) Benchmark Eğrisi
    bench_curves = []
    for sym, raw_df in all_raw_dfs.items():
        sub = raw_df.loc[(raw_df.index >= first_sim_day) & (raw_df.index <= last_day_ts), "Close"]
        if len(sub) >= 10 and float(sub.iloc[0]) > 0:
            # Dönem başında işlem gören hisselerden eşit ağırlıklı Al-Tut endeksi
            if sub.index[0] <= all_dates[min(5, len(all_dates) - 1)]:
                bench_curves.append(sub / float(sub.iloc[0]))
    if bench_curves:
        bench_df = pd.concat(bench_curves, axis=1).ffill().bfill()
        bench_eq = bench_df.mean(axis=1) * INITIAL_CAPITAL
        nav_df["benchmark_nav"] = nav_df["dt"].map(bench_eq).ffill().bfill().round(2)
    else:
        nav_df["benchmark_nav"] = INITIAL_CAPITAL

    # Performans Metrikleri
    final_nav = float(nav_df["nav"].iloc[-1])
    total_ret_pct = (final_nav / INITIAL_CAPITAL - 1.0) * 100.0
    elapsed_years = max((last_day_ts - first_sim_day).days / 365.25, 0.1)
    cagr_pct = ((final_nav / INITIAL_CAPITAL) ** (1.0 / elapsed_years) - 1.0) * 100.0

    eq_s = nav_df["nav"]
    dd_s = (eq_s - eq_s.cummax()) / eq_s.cummax() * 100.0
    max_dd_pct = float(dd_s.min())

    dr = eq_s.pct_change().dropna()
    sharpe = float((dr.mean() / dr.std()) * np.sqrt(252)) if len(dr) > 2 and dr.std() > 0 else 0.0
    downside = dr[dr < 0]
    sortino = float((dr.mean() / downside.std()) * np.sqrt(252)) if len(downside) > 2 and downside.std() > 0 else 0.0
    calmar = abs(cagr_pct / max_dd_pct) if max_dd_pct < 0 else 0.0

    # Benchmark Metrikleri
    b_final = float(nav_df["benchmark_nav"].iloc[-1])
    b_ret_pct = (b_final / INITIAL_CAPITAL - 1.0) * 100.0
    b_cagr_pct = ((b_final / INITIAL_CAPITAL) ** (1.0 / elapsed_years) - 1.0) * 100.0
    b_dd = ((nav_df["benchmark_nav"] - nav_df["benchmark_nav"].cummax()) / nav_df["benchmark_nav"].cummax() * 100.0).min()
    b_dr = nav_df["benchmark_nav"].pct_change().dropna()
    b_sharpe = float((b_dr.mean() / b_dr.std()) * np.sqrt(252)) if len(b_dr) > 2 and b_dr.std() > 0 else 0.0

    # İşlem İstatistikleri
    n_closed = len(closed_trades)
    wins = [t for t in closed_trades if t["Net Kâr/Zarar (TL)"] > 0]
    losses = [t for t in closed_trades if t["Net Kâr/Zarar (TL)"] <= 0]
    win_rate = (len(wins) / n_closed * 100.0) if n_closed > 0 else 0.0
    gross_p = sum(t["Net Kâr/Zarar (TL)"] for t in wins)
    gross_l = abs(sum(t["Net Kâr/Zarar (TL)"] for t in losses))
    pf = round(gross_p / gross_l, 2) if gross_l > 0 else (99.99 if gross_p > 0 else 0.0)
    avg_trd_pct = float(np.mean([t["Net Kâr/Zarar (%)"] for t in closed_trades])) if n_closed > 0 else 0.0
    avg_hold = float(np.mean([t["Tutma Süresi (Gün)"] for t in closed_trades])) if n_closed > 0 else 0.0
    avg_slots = float(nav_df["open_slots"].mean())
    avg_invested_pct = float((nav_df["invested"] / nav_df["nav"] * 100.0).mean())

    # Takvim Yılı Kırılımı
    nav_df["year"] = nav_df["dt"].dt.year
    yearly_rows = []
    prev_y_end_nav = INITIAL_CAPITAL
    prev_y_end_bench = INITIAL_CAPITAL
    for yr, grp in nav_df.groupby("year"):
        y_end_nav = float(grp["nav"].iloc[-1])
        y_end_bench = float(grp["benchmark_nav"].iloc[-1])
        y_ret = (y_end_nav / prev_y_end_nav - 1.0) * 100.0
        yb_ret = (y_end_bench / prev_y_end_bench - 1.0) * 100.0
        y_dd = float(((grp["nav"] - grp["nav"].cummax()) / grp["nav"].cummax() * 100.0).min())
        yearly_rows.append(
            {
                "Yıl": int(yr),
                "Fon Yıl Sonu Değeri (TL)": round(y_end_nav, 2),
                "Fon Yıllık Getiri (%)": round(y_ret, 2),
                "XK100 Eşit Ağırlık Al-Tut (%)": round(yb_ret, 2),
                "Fark / Alfa (%)": round(y_ret - yb_ret, 2),
                "Yıl İçi Max DD (%)": round(y_dd, 2),
                "Ort. Dolu Slot": round(float(grp["open_slots"].mean()), 2),
            }
        )
        prev_y_end_nav = y_end_nav
        prev_y_end_bench = y_end_bench

    # Strateji Grubu Katkı Analizi
    if not all_trades_df.empty:
        grp_contrib = (
            all_trades_df.groupby(["Grup", "Strateji"], as_index=False)
            .agg(
                Islem_Sayisi=("Sembol", "count"),
                Basari_Yuzde=("Net Kâr/Zarar (TL)", lambda s: round((s > 0).mean() * 100.0, 1)),
                Toplam_Net_Katki_TL=("Net Kâr/Zarar (TL)", lambda s: round(s.sum(), 2)),
                Ort_Islem_Getiri_Yuzde=("Net Kâr/Zarar (%)", lambda s: round(s.mean(), 2)),
                Ort_Tutma_Gun=("Tutma Süresi (Gün)", lambda s: round(s.mean(), 1)),
            )
            .sort_values("Toplam_Net_Katki_TL", ascending=False)
            .reset_index(drop=True)
        )
    else:
        grp_contrib = pd.DataFrame()

    summary = {
        "start_date": first_sim_day.strftime("%Y-%m-%d"),
        "end_date": last_day_str,
        "trading_days": len(nav_df),
        "initial_capital": INITIAL_CAPITAL,
        "final_nav": round(final_nav, 2),
        "net_profit_tl": round(final_nav - INITIAL_CAPITAL, 2),
        "unit_price": round(final_nav / INITIAL_UNITS, 6),
        "total_return_pct": round(total_ret_pct, 2),
        "cagr_pct": round(cagr_pct, 2),
        "max_dd_pct": round(max_dd_pct, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "calmar": round(calmar, 2),
        "bench_final_nav": round(b_final, 2),
        "bench_return_pct": round(b_ret_pct, 2),
        "bench_cagr_pct": round(b_cagr_pct, 2),
        "bench_max_dd_pct": round(float(b_dd), 2),
        "bench_sharpe": round(b_sharpe, 2),
        "closed_trades": n_closed,
        "open_positions": len(open_records),
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": pf,
        "avg_trade_pct": round(avg_trd_pct, 2),
        "avg_hold_days": round(avg_hold, 1),
        "avg_slots": round(avg_slots, 2),
        "avg_invested_pct": round(avg_invested_pct, 1),
        "skipped_signals": skipped_signals_count,
        "total_commission_tl": round(total_comm, 2),
    }

    return {
        "summary": summary,
        "nav_df": nav_df.drop(columns=["dt", "year"]),
        "trades_df": all_trades_df,
        "yearly_df": pd.DataFrame(yearly_rows),
        "group_df": grp_contrib,
    }


def build_walkforward_oos_universe(
    train_start: pd.Timestamp,
    train_end: pd.Timestamp,
    all_raw_dfs: Dict[str, pd.DataFrame],
    const_df: pd.DataFrame,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, pd.DataFrame]]:
    """
    Geleceği görme yanlılığını (look-ahead bias) test etmek için:
    Sadece 2021-12-29 -> 2023-12-29 (ilk 2 yıl) verisine bakarak her hissenin o dönemdeki şampiyon
    stratejisini ve öncelik puanını seçer; ardından hiç dokunmadan 2023-12-29 -> 2026-12-29 (son 3 yıl)
    Out-of-Sample fon performansını ölçmek için kullanılır.
    """
    oos_universe: Dict[str, Dict[str, Any]] = {}
    oos_timelines: Dict[str, pd.DataFrame] = {}

    for row in const_df.itertuples(index=False):
        sym = str(row.Sembol)
        raw_df = all_raw_dfs.get(sym)
        if raw_df is None:
            continue
        train_slice = raw_df.loc[raw_df.index <= train_end]
        if len(train_slice) < 160:
            continue

        ind_train = prepare_all_indicators(train_slice)
        res_map = {
            3: simulate_standard(ind_train, "s3Al", "s3Sat", "sma150", train_start),
            4: simulate_standard(ind_train, "s4Al", "s4Sat", "sma150", train_start),
            6: simulate_standard(ind_train, "s6Al", "s6Sat", "rsiEma150", train_start) if len(train_slice) >= 205 else None,
        }
        valid = {k: v for k, v in res_map.items() if v is not None}
        if not valid:
            continue
        best_k = max(valid.keys(), key=lambda k: valid[k]["Getiri (%)"])
        best_v = valid[best_k]
        if best_v["Getiri (%)"] <= 0:
            continue

        ret = best_v["Getiri (%)"]
        sh = best_v["Sharpe"]
        mdd = best_v["Max DD (%)"]
        score = round(sh * 1.5 + math.log1p(max(0.0, ret)) * 0.45 - abs(mdd) / 50.0, 3)

        oos_universe[sym] = {
            "sembol": sym,
            "sirket": str(row.Sirket),
            "sektor": str(row.Sektor),
            "strateji_no": best_k,
            "strateji_adi": STRATEGY_NAMES[best_k],
            "oncelik_puani": score,
        }
        oos_timelines[sym] = analyze_stock_signals(raw_df, best_k)

    return oos_universe, oos_timelines


def export_excel_report(res_3y: Dict[str, Any], res_5y: Dict[str, Any], oos_3y: Dict[str, Any], out_path: Path) -> None:
    wb = Workbook()
    header_fill = PatternFill("solid", fgColor="1E293B")
    header_font = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
    green_fill = PatternFill("solid", fgColor="DCFCE7")
    red_fill = PatternFill("solid", fgColor="FEE2E2")
    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    def write_df(ws, df: pd.DataFrame, hl_col: str = ""):
        cols = list(df.columns)
        for c_i, col in enumerate(cols, start=1):
            c = ws.cell(row=1, column=c_i, value=col)
            c.fill = header_fill
            c.font = header_font
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = thin_border
        ws.row_dimensions[1].height = 28
        ws.freeze_panes = "A2"

        for r_i, row in enumerate(df.itertuples(index=False), start=2):
            for c_i, val in enumerate(row, start=1):
                c = ws.cell(row=r_i, column=c_i, value=val)
                c.border = thin_border
                col_name = cols[c_i - 1]
                if isinstance(val, (int, float)):
                    c.alignment = Alignment(horizontal="right", vertical="center")
                    if "(TL)" in col_name or "Değeri" in col_name:
                        c.number_format = "#,##0"
                    elif "(%)" in col_name or "Yuzde" in col_name:
                        c.number_format = "+0.00;-0.00;0.00"
                    elif isinstance(val, float):
                        c.number_format = "0.00"
                else:
                    c.alignment = Alignment(horizontal="left", vertical="center")
                if col_name == hl_col and isinstance(val, (int, float)):
                    c.fill = green_fill if val >= 0 else red_fill

        for c_i, col in enumerate(cols, start=1):
            max_l = max(len(str(col)), max((len(str(v)) for v in df.iloc[:, c_i - 1].head(200)), default=8))
            ws.column_dimensions[get_column_letter(c_i)].width = min(max(max_l + 4, 13), 40)

    s3 = res_3y["summary"]
    s5 = res_5y["summary"]
    so = oos_3y["summary"]

    kpi_df = pd.DataFrame(
        [
            ("Test Dönemi", f"{s3['start_date']} → {s3['end_date']}", f"{s5['start_date']} → {s5['end_date']}", f"{so['start_date']} → {so['end_date']}"),
            ("Başlangıç Kasası", "1,000,000 TL", "1,000,000 TL", "1,000,000 TL"),
            ("Dönem Sonu Fon Değeri (TL)", f"{s3['final_nav']:,.0f} TL", f"{s5['final_nav']:,.0f} TL", f"{so['final_nav']:,.0f} TL"),
            ("Net Kâr (TL)", f"{s3['net_profit_tl']:+,.0f} TL", f"{s5['net_profit_tl']:+,.0f} TL", f"{so['net_profit_tl']:+,.0f} TL"),
            ("Birim Pay Fiyatı (1.000000 Baz)", f"{s3['unit_price']:.6f} TL", f"{s5['unit_price']:.6f} TL", f"{so['unit_price']:.6f} TL"),
            ("Toplam Fon Getirisi (%)", f"%{s3['total_return_pct']:+.2f}", f"%{s5['total_return_pct']:+.2f}", f"%{so['total_return_pct']:+.2f}"),
            ("XK100 Eşit Ağırlık Al-Tut Getirisi (%)", f"%{s3['bench_return_pct']:+.2f}", f"%{s5['bench_return_pct']:+.2f}", f"%{so['bench_return_pct']:+.2f}"),
            ("Yıllık Bileşik Getiri - CAGR (%)", f"%{s3['cagr_pct']:+.2f}", f"%{s5['cagr_pct']:+.2f}", f"%{so['cagr_pct']:+.2f}"),
            ("Fon Max Drawdown (%)", f"%{s3['max_dd_pct']:.2f}", f"%{s5['max_dd_pct']:.2f}", f"%{so['max_dd_pct']:.2f}"),
            ("XK100 Al-Tut Max Drawdown (%)", f"%{s3['bench_max_dd_pct']:.2f}", f"%{s5['bench_max_dd_pct']:.2f}", f"%{so['bench_max_dd_pct']:.2f}"),
            ("Sharpe Oranı (Fon / Al-Tut)", f"{s3['sharpe']} / {s3['bench_sharpe']}", f"{s5['sharpe']} / {s5['bench_sharpe']}", f"{so['sharpe']} / {so['bench_sharpe']}"),
            ("Sortino Oranı", f"{s3['sortino']}", f"{s5['sortino']}", f"{so['sortino']}"),
            ("Calmar Oranı (CAGR / MaxDD)", f"{s3['calmar']}", f"{s5['calmar']}", f"{so['calmar']}"),
            ("Kapalı İşlem Sayısı (+Açık)", f"{s3['closed_trades']} (+{s3['open_positions']})", f"{s5['closed_trades']} (+{s5['open_positions']})", f"{so['closed_trades']} (+{so['open_positions']})"),
            ("İşlem Başarı Oranı (Win Rate %)", f"%{s3['win_rate_pct']}", f"%{s5['win_rate_pct']}", f"%{so['win_rate_pct']}"),
            ("Profit Factor", f"{s3['profit_factor']}", f"{s5['profit_factor']}", f"{so['profit_factor']}"),
            ("Ortalama İşlem Getirisi (%)", f"%{s3['avg_trade_pct']:+.2f}", f"%{s5['avg_trade_pct']:+.2f}", f"%{so['avg_trade_pct']:+.2f}"),
            ("Ortalama Tutma Süresi (Gün)", f"{s3['avg_hold_days']} Gün", f"{s5['avg_hold_days']} Gün", f"{so['avg_hold_days']} Gün"),
            ("Ortalama Dolu Slot (Maks 5)", f"{s3['avg_slots']} / 5", f"{s5['avg_slots']} / 5", f"{so['avg_slots']} / 5"),
            ("Ortalama Hissede Kalma Oranı (%)", f"%{s3['avg_invested_pct']}", f"%{s5['avg_invested_pct']}", f"%{so['avg_invested_pct']}"),
            ("5/5 Dolu Nedeniyle Pas Geçilen Sinyal", f"{s3['skipped_signals']}", f"{s5['skipped_signals']}", f"{so['skipped_signals']}"),
            ("Ödenen Toplam Komisyon (TL)", f"{s3['total_commission_tl']:,.0f} TL", f"{s5['total_commission_tl']:,.0f} TL", f"{so['total_commission_tl']:,.0f} TL"),
        ],
        columns=["Metrik", "3 Yıllık Fon Backtest", "5 Yıllık Fon Backtest", "3Y Kör Test (Out-of-Sample Kontrol)"],
    )

    ws1 = wb.active
    ws1.title = "3Y ve 5Y Genel Özet"
    write_df(ws1, kpi_df)

    ws2 = wb.create_sheet("5Y Yıllık Performans")
    write_df(ws2, res_5y["yearly_df"], hl_col="Fon Yıllık Getiri (%)")

    ws3 = wb.create_sheet("3Y Yıllık Performans")
    write_df(ws3, res_3y["yearly_df"], hl_col="Fon Yıllık Getiri (%)")

    ws4 = wb.create_sheet("5Y Strateji Grubu Katkısı")
    write_df(ws4, res_5y["group_df"], hl_col="Toplam_Net_Katki_TL")

    ws5 = wb.create_sheet("3Y Tüm Fon İşlemleri")
    write_df(ws5, res_3y["trades_df"], hl_col="Net Kâr/Zarar (%)")

    ws6 = wb.create_sheet("5Y Tüm Fon İşlemleri")
    write_df(ws6, res_5y["trades_df"], hl_col="Net Kâr/Zarar (%)")

    wb.save(out_path)


def export_html_report(res_3y: Dict[str, Any], res_5y: Dict[str, Any], oos_3y: Dict[str, Any], out_path: Path) -> None:
    data_payload = {
        "y3": {
            "summary": res_3y["summary"],
            "nav": res_3y["nav_df"][["date", "nav", "benchmark_nav", "open_slots"]].to_dict(orient="records"),
            "yearly": res_3y["yearly_df"].to_dict(orient="records"),
            "groups": res_3y["group_df"].to_dict(orient="records"),
            "trades": res_3y["trades_df"].to_dict(orient="records"),
        },
        "y5": {
            "summary": res_5y["summary"],
            "nav": res_5y["nav_df"][["date", "nav", "benchmark_nav", "open_slots"]].to_dict(orient="records"),
            "yearly": res_5y["yearly_df"].to_dict(orient="records"),
            "groups": res_5y["group_df"].to_dict(orient="records"),
            "trades": res_5y["trades_df"].to_dict(orient="records"),
        },
        "oos3": oos_3y["summary"],
    }
    json_str = json.dumps(data_payload, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>XK100 Şampiyonlar Fonu — 3 Yıllık &amp; 5 Yıllık Geçmiş Backtest Raporu</title>
<style>
  :root {{
    --bg:#090d16; --card:#111827; --border:rgba(148,163,184,0.18);
    --text:#f8fafc; --muted:#94a3b8; --green:#10b981; --red:#f43f5e; --blue:#38bdf8; --amber:#f59e0b;
  }}
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); padding:24px; line-height:1.5; }}
  .wrap {{ max-width:1380px; margin:0 auto; }}
  header {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:14px; padding-bottom:16px; border-bottom:1px solid var(--border); margin-bottom:20px; }}
  h1 {{ font-size:1.5rem; }}
  .sub {{ color:var(--muted); font-size:0.88rem; margin-top:3px; }}
  .switcher {{ display:flex; gap:8px; background:var(--card); padding:6px; border-radius:12px; border:1px solid var(--border); }}
  .sw-btn {{ background:none; border:none; color:var(--muted); padding:8px 18px; border-radius:8px; font-weight:700; cursor:pointer; font-size:0.9rem; }}
  .sw-btn.active {{ background:var(--blue); color:#090d16; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; margin-bottom:20px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:15px; }}
  .kpi-l {{ font-size:0.75rem; color:var(--muted); text-transform:uppercase; letter-spacing:0.04em; }}
  .kpi-v {{ font-size:1.45rem; font-weight:800; margin-top:5px; }}
  .kpi-s {{ font-size:0.78rem; color:var(--muted); margin-top:3px; }}
  .pos {{ color:var(--green); }} .neg {{ color:var(--red); }}
  .card {{ background:var(--card); border:1px solid var(--border); border-radius:16px; padding:18px; margin-bottom:18px; }}
  .card-h {{ font-size:1rem; font-weight:700; margin-bottom:12px; display:flex; justify-content:space-between; align-items:center; }}
  .grid-2 {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
  @media (max-width:900px) {{ .grid-2 {{ grid-template-columns:1fr; }} }}
  .tbl-wrap {{ overflow-x:auto; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.83rem; white-space:nowrap; }}
  th, td {{ padding:9px 11px; border-bottom:1px solid var(--border); text-align:right; }}
  th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) {{ text-align:left; }}
  th {{ color:var(--muted); background:rgba(15,23,42,0.7); font-weight:600; }}
  .tag {{ background:rgba(56,189,248,0.14); color:var(--blue); padding:2px 8px; border-radius:6px; font-size:0.73rem; font-weight:700; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>XK100 Şampiyonlar Fonu — Geçmiş Dönem Backtest Simülasyonu</h1>
      <div class="sub">1.000.000 ₺ Başlangıç • Maksimum 5 Açık Hisse • %0.1 Komisyon • Canlı Fon Dosyalarından Bağımsız Rapor</div>
    </div>
    <div class="switcher">
      <button class="sw-btn active" id="btn3" onclick="setMode('y3')">Son 3 Yıl</button>
      <button class="sw-btn" id="btn5" onclick="setMode('y5')">Son 5 Yıl</button>
    </div>
  </header>

  <div class="kpi-grid" id="kpis"></div>

  <div class="card">
    <div class="card-h">
      <span>📈 Fon Büyüme Eğrisi vs XK100 Eşit Ağırlık Al-Tut (1.000.000 ₺ Baz)</span>
      <span style="font-size:0.8rem;color:var(--muted);"><span style="color:#10b981;">━━</span> Şampiyonlar Fonu &nbsp;&nbsp; <span style="color:#64748b;">╌╌</span> XK100 Al-Tut</span>
    </div>
    <div id="chartBox"></div>
  </div>

  <div class="grid-2">
    <div class="card">
      <div class="card-h"><span>📅 Takvim Yıllarına Göre Performans</span></div>
      <div class="tbl-wrap"><table id="yearTbl"><thead><tr><th>Yıl</th><th>Yıl Sonu Fon</th><th>Fon (%)</th><th>XK100 Al-Tut (%)</th><th>Alfa (%)</th><th>Max DD</th></tr></thead><tbody></tbody></table></div>
    </div>
    <div class="card">
      <div class="card-h"><span>🧩 Strateji Gruplarının Fona Net Katkısı</span></div>
      <div class="tbl-wrap"><table id="grpTbl"><thead><tr><th>Grup</th><th>Strateji</th><th>İşlem</th><th>Başarı</th><th>Net Katkı (₺)</th><th>Ort. (%)</th></tr></thead><tbody></tbody></table></div>
    </div>
  </div>

  <div class="card">
    <div class="card-h"><span>🧾 Gerçekleşen Tüm Fon İşlemleri</span><span id="trdCnt" style="font-size:0.8rem;color:var(--muted);"></span></div>
    <div class="tbl-wrap">
      <table id="trdTbl">
        <thead><tr><th>Sembol</th><th>Grup</th><th>Giriş Tarihi</th><th>Giriş (₺)</th><th>Çıkış Tarihi</th><th>Çıkış (₺)</th><th>Yatırılan (₺)</th><th>Net K/Z (₺)</th><th>Net K/Z (%)</th><th>Gün</th><th>Durum</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const D = {json_str};
let mode = "y3";
const fmtTL = (v, d=0) => Number(v||0).toLocaleString("tr-TR", {{minimumFractionDigits:d, maximumFractionDigits:d}}) + " ₺";
const fmtP = (v, d=2) => (Number(v||0)>0?"+":"") + Number(v||0).toLocaleString("tr-TR", {{minimumFractionDigits:d, maximumFractionDigits:d}}) + "%";

function setMode(m) {{
  mode = m;
  document.getElementById("btn3").classList.toggle("active", m==="y3");
  document.getElementById("btn5").classList.toggle("active", m==="y5");
  render();
}}

function render() {{
  const cur = D[mode];
  const s = cur.summary;
  document.getElementById("kpis").innerHTML = `
    <div class="kpi"><div class="kpi-l">Dönem Sonu Fon Değeri</div><div class="kpi-v pos">${{fmtTL(s.final_nav)}}</div><div class="kpi-s">${{s.start_date}} → ${{s.end_date}}</div></div>
    <div class="kpi"><div class="kpi-l">Toplam Fon Getirisi</div><div class="kpi-v pos">${{fmtP(s.total_return_pct)}}</div><div class="kpi-s">XK100 Al-Tut: ${{fmtP(s.bench_return_pct)}}</div></div>
    <div class="kpi"><div class="kpi-l">Yıllık Bileşik (CAGR)</div><div class="kpi-v pos">${{fmtP(s.cagr_pct)}}</div><div class="kpi-s">Birim Pay: ${{s.unit_price.toFixed(4)}} ₺</div></div>
    <div class="kpi"><div class="kpi-l">Max Drawdown (Erime)</div><div class="kpi-v neg">${{fmtP(s.max_dd_pct)}}</div><div class="kpi-s">XK100 Al-Tut DD: ${{fmtP(s.bench_max_dd_pct)}}</div></div>
    <div class="kpi"><div class="kpi-l">Sharpe / Profit Factor</div><div class="kpi-v">${{s.sharpe}} / ${{s.profit_factor}}</div><div class="kpi-s">Al-Tut Sharpe: ${{s.bench_sharpe}} | Sortino: ${{s.sortino}}</div></div>
    <div class="kpi"><div class="kpi-l">İşlem &amp; Doluluk</div><div class="kpi-v">${{s.closed_trades}} İşlem</div><div class="kpi-s">Başarı: %${{s.win_rate_pct}} | Ort. ${{s.avg_slots}}/5 Slot</div></div>
  `;

  // SVG Chart
  const nav = cur.nav;
  const w = 1100, h = 280, pad = 34;
  const allV = nav.flatMap(x => [x.nav, x.benchmark_nav]);
  const minV = Math.min(...allV) * 0.95;
  const maxV = Math.max(...allV) * 1.03;
  const span = Math.max(maxV - minV, 1);
  const toPts = key => nav.map((x, i) => {{
    const px = pad + (i / (nav.length - 1)) * (w - pad * 2);
    const py = h - pad - ((x[key] - minV) / span) * (h - pad * 2);
    return `${{px.toFixed(1)}},${{py.toFixed(1)}}`;
  }}).join(" ");

  document.getElementById("chartBox").innerHTML = `<svg viewBox="0 0 ${{w}} ${{h}}" style="width:100%;height:auto;display:block;">
    <polyline fill="none" stroke="#64748b" stroke-width="2" stroke-dasharray="6 5" points="${{toPts('benchmark_nav')}}"/>
    <polyline fill="none" stroke="#10b981" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" points="${{toPts('nav')}}"/>
  </svg>`;

  document.querySelector("#yearTbl tbody").innerHTML = cur.yearly.map(y => `<tr>
    <td><strong>${{y["Yıl"]}}</strong></td>
    <td>${{fmtTL(y["Fon Yıl Sonu Değeri (TL)"])}}</td>
    <td class="${{y["Fon Yıllık Getiri (%)"]>=0?'pos':'neg'}}"><strong>${{fmtP(y["Fon Yıllık Getiri (%)"])}}</strong></td>
    <td>${{fmtP(y["XK100 Eşit Ağırlık Al-Tut (%)"])}}</td>
    <td class="${{y["Fark / Alfa (%)"]>=0?'pos':'neg'}}"><strong>${{fmtP(y["Fark / Alfa (%)"])}}</strong></td>
    <td class="neg">${{fmtP(y["Yıl İçi Max DD (%)"])}}</td>
  </tr>`).join("");

  document.querySelector("#grpTbl tbody").innerHTML = cur.groups.map(g => `<tr>
    <td><span class="tag">${{g.Grup}}</span></td>
    <td style="font-size:0.76rem;color:var(--muted);">${{g.Strateji.slice(3)}}</td>
    <td>${{g.Islem_Sayisi}}</td>
    <td>%${{g.Basari_Yuzde}}</td>
    <td class="${{g.Toplam_Net_Katki_TL>=0?'pos':'neg'}}"><strong>${{g.Toplam_Net_Katki_TL>=0?'+':''}}${{fmtTL(g.Toplam_Net_Katki_TL)}}</strong></td>
    <td class="${{g.Ort_Islem_Getiri_Yuzde>=0?'pos':'neg'}}">${{fmtP(g.Ort_Islem_Getiri_Yuzde)}}</td>
  </tr>`).join("");

  const trds = [...cur.trades].reverse();
  document.getElementById("trdCnt").textContent = `${{trds.length}} Kayıt (Son işlemden ilke sıralı)`;
  document.querySelector("#trdTbl tbody").innerHTML = trds.map(t => `<tr>
    <td><strong>${{t.Sembol}}</strong></td>
    <td><span class="tag">${{t.Grup}}</span></td>
    <td>${{t["Giriş Tarihi"]}}</td>
    <td>${{fmtTL(t["Giriş Fiyatı"], 2)}}</td>
    <td>${{t["Çıkış Tarihi"]}}</td>
    <td>${{fmtTL(t["Çıkış Fiyatı"], 2)}}</td>
    <td>${{fmtTL(t["Yatırılan Tutar (TL)"])}}</td>
    <td class="${{t["Net Kâr/Zarar (TL)"]>=0?'pos':'neg'}}">${{t["Net Kâr/Zarar (TL)"]>=0?'+':''}}${{fmtTL(t["Net Kâr/Zarar (TL)"])}}</td>
    <td class="${{t["Net Kâr/Zarar (%)"]>=0?'pos':'neg'}}"><strong>${{fmtP(t["Net Kâr/Zarar (%)"])}}</strong></td>
    <td>${{t["Tutma Süresi (Gün)"]}}</td>
    <td>${{t.Durum}}</td>
  </tr>`).join("");
}}
render();
</script>
</body>
</html>"""
    out_path.write_text(html, encoding="utf-8")


def main() -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    universe_list = json.loads(UNIVERSE_PATH.read_text(encoding="utf-8"))
    universe_map = {x["sembol"]: x for x in universe_list}
    const_df = pd.read_csv(DATA_DIR / "xk100_constituents.csv")

    all_raw_dfs: Dict[str, pd.DataFrame] = {}
    for row in const_df.itertuples(index=False):
        sym = str(row.Sembol)
        p = PRICES_DIR / f"{sym}.csv"
        if p.exists():
            d = pd.read_csv(p, parse_dates=["Date"], index_col="Date")
            if not d.empty:
                d.index = pd.to_datetime(d.index).tz_localize(None)
                all_raw_dfs[sym] = d.sort_index()

    timelines: Dict[str, pd.DataFrame] = {}
    all_dates_set = set()
    for sym, meta in universe_map.items():
        raw_df = all_raw_dfs.get(sym)
        if raw_df is None or len(raw_df) < 155:
            continue
        ind = analyze_stock_signals(raw_df, int(meta["strateji_no"]))
        timelines[sym] = ind
        all_dates_set.update(ind.index.tolist())

    latest_ts = max(all_dates_set)
    start_3y = pd.Timestamp(year=latest_ts.year - 3, month=latest_ts.month, day=min(latest_ts.day, 28))
    start_5y = pd.Timestamp(year=latest_ts.year - 5, month=latest_ts.month, day=min(latest_ts.day, 28))

    print(f"3 Yıllık Fon Simülasyonu Çalışıyor ({start_3y.strftime('%Y-%m-%d')} -> {latest_ts.strftime('%Y-%m-%d')})...")
    res_3y = run_portfolio_simulation(start_3y, latest_ts, universe_map, timelines, all_raw_dfs)

    print(f"5 Yıllık Fon Simülasyonu Çalışıyor ({start_5y.strftime('%Y-%m-%d')} -> {latest_ts.strftime('%Y-%m-%d')})...")
    res_5y = run_portfolio_simulation(start_5y, latest_ts, universe_map, timelines, all_raw_dfs)

    print("Out-of-Sample (2022-2023 Eğitim -> 2024-2026 Kör Test) Kontrol Simülasyonu Çalışıyor...")
    oos_univ, oos_time = build_walkforward_oos_universe(start_5y, start_3y, all_raw_dfs, const_df)
    oos_3y = run_portfolio_simulation(start_3y, latest_ts, oos_univ, oos_time, all_raw_dfs)

    # Çıktıları yalnızca results/ klasörüne kaydet
    res_3y["trades_df"].to_csv(RESULTS_DIR / "fon_backtest_3y_islemler.csv", index=False, encoding="utf-8-sig")
    res_5y["trades_df"].to_csv(RESULTS_DIR / "fon_backtest_5y_islemler.csv", index=False, encoding="utf-8-sig")
    export_excel_report(res_3y, res_5y, oos_3y, RESULTS_DIR / "fon_backtest_3y_5y_raporu.xlsx")
    export_html_report(res_3y, res_5y, oos_3y, RESULTS_DIR / "fon_backtest_3y_5y_dashboard.html")

    s3, s5, so = res_3y["summary"], res_5y["summary"], oos_3y["summary"]
    print("\n================ FON SİSTEMİ 3 YIL & 5 YIL BACKTEST ÖZETİ ================")
    for label, k in [
        ("Dönem", "start_date"),
        ("Son Fon Değeri (TL)", "final_nav"),
        ("Toplam Getiri (%)", "total_return_pct"),
        ("XK100 Eşit Ağırlık Al-Tut (%)", "bench_return_pct"),
        ("Yıllık Bileşik CAGR (%)", "cagr_pct"),
        ("Fon Max Drawdown (%)", "max_dd_pct"),
        ("XK100 Al-Tut Max DD (%)", "bench_max_dd_pct"),
        ("Sharpe Oranı", "sharpe"),
        ("Al-Tut Sharpe", "bench_sharpe"),
        ("Sortino Oranı", "sortino"),
        ("Profit Factor", "profit_factor"),
        ("Kapalı İşlem (+Açık)", "closed_trades"),
        ("Başarı Oranı (%)", "win_rate_pct"),
        ("Ort. İşlem Getirisi (%)", "avg_trade_pct"),
        ("Ort. Tutma Süresi (Gün)", "avg_hold_days"),
        ("Ort. Dolu Slot (/5)", "avg_slots"),
        ("Ort. Hissede Kalma (%)", "avg_invested_pct"),
        ("5/5 Dolu Pas Geçilen Sinyal", "skipped_signals"),
    ]:
        print(f"{label:<32} | 3Y: {str(s3[k]):<14} | 5Y: {str(s5[k]):<14} | 3Y Kör Test (OOS): {str(so[k]):<14}")

    print("\n--- 5 YILLIK TAKVİM YILI PERFORMANSI ---")
    print(res_5y["yearly_df"].to_string(index=False))

    print("\n--- 3 YILLIK TAKVİM YILI PERFORMANSI ---")
    print(res_3y["yearly_df"].to_string(index=False))

    print("\n--- 5 YILDA STRATEJİ GRUPLARININ FONA NET KATKISI ---")
    print(res_5y["group_df"].to_string(index=False))


if __name__ == "__main__":
    main()

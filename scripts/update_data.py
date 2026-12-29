#!/usr/bin/env python3
"""Daily updater for US Market Pulse (GitHub Actions -> data/latest.json).
Fetches real closing data via yfinance, BlackRock iShares SOXX holdings CSV, and CNN Fear & Greed API;
never fabricates values.
"""
import csv
import io
import json
import math
import os
from datetime import datetime, timezone
import requests
import yfinance as yf

DATA_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "latest.json")
CORE_TICKERS = ["QQQ", "SOXX", "SPY"]
PORTFOLIO_TICKERS = ["QQQ", "QQQM", "QLD", "TQQQ", "SOXX", "SMH", "SOXL", "USD"]

ISHARES_SOXX_CSV_URLS = [
    "https://www.ishares.com/us/products/239705/ishares-semiconductor-etf/1467271812596.ajax?fileType=csv&fileName=SOXX_holdings&dataType=fund",
    "https://www.ishares.com/us/products/239705/ishares-phlx-semiconductor-etf/1467271812596.ajax?fileType=csv&fileName=SOXX_holdings&dataType=fund",
]

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/csv,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}


def wilder_rsi(prices, period=14):
    rsis = [None] * len(prices)
    if len(prices) <= period:
        return rsis
    gains, losses = [], []
    for i in range(1, period + 1):
        d = prices[i] - prices[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    avg_g = sum(gains) / period
    avg_l = sum(losses) / period
    rsis[period] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    for i in range(period + 1, len(prices)):
        d = prices[i] - prices[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
        rsis[i] = 100.0 if avg_l == 0 else 100.0 - 100.0 / (1.0 + avg_g / avg_l)
    return rsis


def detect_divergence(dates, prices, lows=None, highs=None, window=2, lookback=35):
    """Detect regular bullish/bearish RSI(14) divergence requiring BOTH Close and Wick (Low/High) confirmation."""
    rsis = wilder_rsi(prices, 14)
    n = len(prices)
    low_series = list(lows) if lows is not None and len(lows) == n else list(prices)
    high_series = list(highs) if highs is not None and len(highs) == n else list(prices)
    latest_rsi = round(rsis[-1], 2) if rsis[-1] is not None else 50.0
    start = max(14 + window, n - lookback)

    low_pivots, high_pivots = [], []
    for i in range(start, n - window):
        if all(prices[i] <= prices[j] for j in range(i - window, i + window + 1)):
            low_pivots.append((i, dates[i], prices[i], round(rsis[i], 2), low_series[i]))
        if all(prices[i] >= prices[j] for j in range(i - window, i + window + 1)):
            high_pivots.append((i, dates[i], prices[i], round(rsis[i], 2), high_series[i]))

    tail_start = max(start, n - 8)
    tail_closes = prices[tail_start:n - 1]
    tail_lows = low_series[tail_start:n - 1]
    tail_highs = high_series[tail_start:n - 1]
    if tail_closes:
        if prices[-1] <= min(tail_closes) and low_series[-1] <= min(tail_lows):
            low_pivots.append((n - 1, dates[-1], prices[-1], latest_rsi, low_series[-1]))
        if prices[-1] >= max(tail_closes) and high_series[-1] >= max(tail_highs):
            high_pivots.append((n - 1, dates[-1], prices[-1], latest_rsi, high_series[-1]))

    bull_match = None
    if len(low_pivots) >= 2:
        p2 = low_pivots[-1]
        # Method A (Close AND Wick): p2 close < p1 close AND p2 low < p1 low AND p2 RSI > p1 RSI,
        # and no intermediate bar between p1 and p2 may breach p2's close or wick low.
        candidates = [
            p1 for p1 in low_pivots[:-1]
            if p2[2] < p1[2] and p2[4] < p1[4] and p2[3] > p1[3]
            and min(prices[p1[0]:p2[0] + 1]) >= p2[2] - 1e-9
            and min(low_series[p1[0]:p2[0] + 1]) >= p2[4] - 1e-9
        ]
        if candidates:
            p1 = min(candidates, key=lambda x: x[3])
            bull_match = (p1, p2)

    bear_match = None
    if len(high_pivots) >= 2:
        p2 = high_pivots[-1]
        # Method A (Close AND Wick): p2 close > p1 close AND p2 high > p1 high AND p2 RSI < p1 RSI,
        # and no intermediate bar between p1 and p2 may breach p2's close or wick high.
        candidates = [
            p1 for p1 in high_pivots[:-1]
            if p2[2] > p1[2] and p2[4] > p1[4] and p2[3] < p1[3]
            and max(prices[p1[0]:p2[0] + 1]) <= p2[2] + 1e-9
            and max(high_series[p1[0]:p2[0] + 1]) <= p2[4] + 1e-9
        ]
        if candidates:
            p1 = max(candidates, key=lambda x: x[3])
            bear_match = (p1, p2)

    chosen = None
    if bull_match and bear_match:
        chosen = "bullish" if bull_match[1][0] >= bear_match[1][0] else "bearish"
    elif bull_match:
        chosen = "bullish"
    elif bear_match:
        chosen = "bearish"

    if chosen == "bullish":
        p1, p2 = bull_match
        return {
            "rsi": latest_rsi,
            "status": "bullish",
            "statusLabel": "상승 다이버전스 포착",
            "pivots": f"{p1[1][5:].replace('-', '/')}→{p2[1][5:].replace('-', '/')}",
            "detail": f"저점1 ({p1[1][5:]}): 종가 ${p1[2]:.2f} (저가 ${p1[4]:.2f}) · RSI {p1[3]:.2f} → 저점2 ({p2[1][5:]}): 종가 ${p2[2]:.2f} (저가 ${p2[4]:.2f}) · RSI {p2[3]:.2f}",
            "summary": f"종가·꼬리 저점이 모두 낮아졌으나 RSI(14) 저점이 +{p2[3] - p1[3]:.2f}p 상승",
        }
    if chosen == "bearish":
        p1, p2 = bear_match
        return {
            "rsi": latest_rsi,
            "status": "bearish",
            "statusLabel": "하락 다이버전스 포착",
            "pivots": f"{p1[1][5:].replace('-', '/')}→{p2[1][5:].replace('-', '/')}",
            "detail": f"고점1 ({p1[1][5:]}): 종가 ${p1[2]:.2f} (고가 ${p1[4]:.2f}) · RSI {p1[3]:.2f} → 고점2 ({p2[1][5:]}): 종가 ${p2[2]:.2f} (고가 ${p2[4]:.2f}) · RSI {p2[3]:.2f}",
            "summary": f"종가·꼬리 고점이 모두 높아졌으나 RSI(14) 고점이 {p2[3] - p1[3]:.2f}p 하락",
        }

    return {
        "rsi": latest_rsi,
        "status": "none",
        "statusLabel": "다이버전스 미포착",
        "pivots": "",
        "detail": f"최신 종가 ({dates[-1][5:]}): ${prices[-1]:.2f} (저가 ${low_series[-1]:.2f} / 고가 ${high_series[-1]:.2f}) · RSI(14) {latest_rsi:.2f}",
        "summary": "종가·꼬리 동시 충족 다이버전스 조건 미충족",
    }


def _safe_series(df, col, fallback_closes):
    if col not in df.columns:
        return list(fallback_closes)
    out = []
    for v, c in zip(df[col].tolist(), fallback_closes):
        try:
            fv = float(v)
            out.append(c if math.isnan(fv) else fv)
        except (TypeError, ValueError):
            out.append(c)
    return out


def parse_ishares_soxx_holdings(csv_text):
    """Parse official BlackRock iShares SOXX CSV and return [(ticker, weight_pct), ...] for Equity rows."""
    lines = csv_text.splitlines()
    header_idx = None
    for idx, line in enumerate(lines):
        if "Ticker" in line and "Weight (%)" in line:
            header_idx = idx
            break
    if header_idx is None:
        return []

    reader = csv.DictReader(io.StringIO("\n".join(lines[header_idx:])))
    holdings = []
    for row in reader:
        if not row:
            continue
        asset_class = (row.get("Asset Class") or "").strip().lower()
        if asset_class and asset_class != "equity":
            continue
        raw_ticker = (row.get("Ticker") or "").strip().upper()
        if not raw_ticker or raw_ticker in ("-", "USD", "CASH", "XTSLA"):
            continue
        raw_weight = (row.get("Weight (%)") or "").replace(",", "").replace("%", "").strip()
        try:
            weight = float(raw_weight)
        except ValueError:
            continue
        if weight <= 0:
            continue
        yf_ticker = raw_ticker.replace(".", "-")
        holdings.append((yf_ticker, weight))
    return holdings


def compute_weighted_harmonic_pe(holdings, pe_map):
    """Institutional ETF Forward P/E: Weighted Harmonic Mean = sum(w_i) / sum(w_i / pe_i)."""
    covered_weight = 0.0
    earnings_yield_sum = 0.0
    valid_count = 0
    for ticker, weight in holdings:
        pe = pe_map.get(ticker)
        if pe is None or not isinstance(pe, (int, float)) or math.isnan(pe) or math.isinf(pe):
            continue
        if 0.0 < pe < 500.0:
            covered_weight += weight
            earnings_yield_sum += weight / pe
            valid_count += 1
    if covered_weight <= 0 or earnings_yield_sum <= 0:
        return None, 0.0, 0
    return round(covered_weight / earnings_yield_sum, 2), round(covered_weight, 2), valid_count


def fetch_soxx_forward_pe(as_of_date=""):
    """Fetch official iShares SOXX holdings CSV and compute daily Weighted Harmonic Mean Forward P/E."""
    csv_text = None
    for url in ISHARES_SOXX_CSV_URLS:
        try:
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=20)
            r.raise_for_status()
            if "Ticker" in r.text and "Weight (%)" in r.text:
                csv_text = r.text
                break
        except Exception as exc:
            print(f"[WARN] iShares SOXX CSV fetch failed ({url}): {exc}")

    if not csv_text:
        return None

    holdings = parse_ishares_soxx_holdings(csv_text)
    if len(holdings) < 15:
        print(f"[WARN] Parsed too few SOXX equity holdings ({len(holdings)}); skipping Forward P/E update.")
        return None

    pe_map = {}
    for ticker, _weight in holdings:
        try:
            info = yf.Ticker(ticker).info or {}
            fpe = info.get("forwardPE")
            if not isinstance(fpe, (int, float)) or fpe <= 0:
                price = info.get("currentPrice") or info.get("regularMarketPrice")
                feps = info.get("forwardEps")
                if isinstance(price, (int, float)) and isinstance(feps, (int, float)) and price > 0 and feps > 0:
                    fpe = price / feps
            if isinstance(fpe, (int, float)) and 0.0 < fpe < 500.0:
                pe_map[ticker] = float(fpe)
        except Exception as exc:
            print(f"[WARN] yfinance forwardPE failed for SOXX holding {ticker}: {exc}")

    fwd_pe, covered_wt, valid_cnt = compute_weighted_harmonic_pe(holdings, pe_map)
    if fwd_pe is None or covered_wt < 70.0 or valid_cnt < 15:
        print(
            f"[WARN] SOXX Forward P/E coverage insufficient "
            f"(valid={valid_cnt}/{len(holdings)}, weight={covered_wt:.1f}%); keeping previous value."
        )
        return None

    mmdd = as_of_date[5:].replace("-", "/") if len(as_of_date) >= 10 else datetime.now(timezone.utc).strftime("%m/%d")
    print(f"[OK] SOXX Forward P/E computed: {fwd_pe:.2f}x ({valid_cnt}/{len(holdings)} stocks, {covered_wt:.1f}% weight)")
    return {
        "forwardPE": fwd_pe,
        "forwardPeSource": f"iShares {valid_cnt}종목 가중 조화평균 ({mmdd})",
    }


def fetch_cnn_fear_greed(prev_fg, expected_date=""):
    today_mmdd = datetime.now(timezone.utc).strftime("%m/%d")
    # 1) Direct CNN endpoint with full Chrome browser headers (avoids HTTP 418 bot block)
    url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://edition.cnn.com",
        "Referer": "https://edition.cnn.com/markets/fear-and-greed",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "cross-site",
    }
    try:
        r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()
        payload = r.json()
        fg_obj = payload["fear_and_greed"]
        score = round(float(fg_obj["score"]), 1)
        ts = str(fg_obj.get("timestamp", ""))[:10]
        mmdd = ts[5:].replace("-", "/") if len(ts) == 10 else today_mmdd
        print(f"[OK] CNN direct Fear & Greed fetched ({mmdd}): {score}")
        return {"score": score, "status": "ok", "statusText": f"{mmdd} 정상"}
    except Exception as exc:
        print(f"[WARN] CNN direct endpoint failed ({exc}); trying public mirror CSV...")

    # 2) Fallback: public daily-updated CNN Fear & Greed CSV mirror on GitHub
    try:
        csv_url = "https://raw.githubusercontent.com/whit3rabbit/fear-greed-data/main/fear-greed.csv"
        r2 = requests.get(csv_url, timeout=15)
        r2.raise_for_status()
        lines = [ln.strip() for ln in r2.text.splitlines() if ln.strip()]
        if len(lines) >= 2:
            last_parts = lines[-1].split(",")
            dt_str = last_parts[0].strip()
            score = round(float(last_parts[1]), 1)
            mmdd = dt_str[5:].replace("-", "/") if len(dt_str) >= 10 else today_mmdd
            is_stale = bool(expected_date and len(dt_str) >= 10 and dt_str[:10] < expected_date)
            if is_stale:
                print(f"[WARN] CNN mirror CSV is stale ({dt_str[:10]} < {expected_date}): {score}")
                return {"score": score, "status": "stale", "statusText": f"⚠ 이전값 ({mmdd})"}
            print(f"[OK] CNN mirror CSV Fear & Greed fetched ({mmdd}): {score}")
            return {"score": score, "status": "fallback", "statusText": f"{mmdd} 미러 정상"}
    except Exception as exc2:
        print(f"[WARN] CNN mirror CSV failed ({exc2}); keeping previous score.")

    return {"score": prev_fg.get("score"), "status": "stale", "statusText": "⚠ 갱신 실패 · 이전값"}



def compute_regime_metrics(closes):
    """Compute 200-day SMA, % distance from 200DMA, and 20-day annualized realized volatility (HV20)."""
    n = len(closes)
    sma200 = None
    sma200_diff_pct = None
    hv20 = None

    if n >= 200:
        sma200_val = sum(closes[-200:]) / 200.0
        if sma200_val > 0:
            sma200 = round(sma200_val, 2)
            sma200_diff_pct = round(((closes[-1] - sma200_val) / sma200_val) * 100.0, 2)

    if n >= 21:
        log_rets = []
        for i in range(n - 20, n):
            if closes[i - 1] > 0 and closes[i] > 0:
                log_rets.append(math.log(closes[i] / closes[i - 1]))
        if len(log_rets) >= 15:
            mean_r = sum(log_rets) / len(log_rets)
            var_r = sum((r - mean_r) ** 2 for r in log_rets) / (len(log_rets) - 1)
            hv20 = round(math.sqrt(var_r) * math.sqrt(252.0) * 100.0, 2)

    return sma200, sma200_diff_pct, hv20


def fetch_macro_rates_and_credit(prev_macro):
    """Fetch US 10Y Treasury Yield (^TNX) and High-Yield Credit Ratio (HYG/IEF)."""
    macro = dict(prev_macro) if isinstance(prev_macro, dict) else {}

    # 1) US 10Y Treasury Yield (^TNX)
    try:
        tnx = yf.Ticker("^TNX").history(period="3mo", interval="1d").dropna(subset=["Close"])
        if len(tnx) >= 2:
            closes = [float(x) for x in tnx["Close"].tolist()]
            # Sanity guard in case Yahoo ever quotes ^TNX in tenths of a percent (e.g., 45.2 -> 4.52)
            if closes[-1] > 20.0:
                closes = [c / 10.0 for c in closes]
            y_now = round(closes[-1], 2)
            chg_1d_bp = round((closes[-1] - closes[-2]) * 100.0, 1)
            chg_20d_bp = round((closes[-1] - closes[-21]) * 100.0, 1) if len(closes) >= 21 else None
            as_of = tnx.index[-1].strftime("%Y-%m-%d")
            macro["us10y"] = {
                "yieldPct": y_now,
                "chg1dBp": chg_1d_bp,
                "chg20dBp": chg_20d_bp,
                "asOf": as_of,
            }
            print(f"[OK] US 10Y (^TNX) fetched: {y_now:.2f}% (20d: {chg_20d_bp}bp)")
        else:
            print("[WARN] ^TNX history too short; keeping previous value.")
    except Exception as exc:
        print(f"[WARN] ^TNX fetch failed ({exc}); keeping previous value.")

    # 2) Credit Spread Proxy (HYG / IEF total-return adjusted ratio)
    try:
        hyg = yf.Ticker("HYG").history(period="3mo", interval="1d").dropna(subset=["Close"])
        ief = yf.Ticker("IEF").history(period="3mo", interval="1d").dropna(subset=["Close"])
        common_idx = hyg.index.intersection(ief.index)
        if len(common_idx) >= 20:
            ratios = []
            for dt in common_idx:
                h_c = float(hyg.loc[dt, "Close"])
                i_c = float(ief.loc[dt, "Close"])
                if i_c > 0:
                    ratios.append(h_c / i_c)
            if len(ratios) >= 20:
                r_now = round(ratios[-1], 4)
                sma20 = round(sum(ratios[-20:]) / 20.0, 4)
                chg_20d_pct = round(((ratios[-1] - ratios[-21]) / ratios[-21]) * 100.0, 2) if len(ratios) >= 21 and ratios[-21] > 0 else None
                as_of = common_idx[-1].strftime("%Y-%m-%d")
                macro["credit"] = {
                    "ratio": r_now,
                    "sma20": sma20,
                    "belowSma20": bool(ratios[-1] < sma20),
                    "chg20dPct": chg_20d_pct,
                    "asOf": as_of,
                }
                print(f"[OK] Credit ratio (HYG/IEF) fetched: {r_now:.4f} (SMA20: {sma20:.4f}, 20d: {chg_20d_pct}%)")
        else:
            print("[WARN] HYG/IEF common history too short; keeping previous value.")
    except Exception as exc:
        print(f"[WARN] HYG/IEF fetch failed ({exc}); keeping previous value.")

    return macro


def main():
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    # 1. Fetch VIX, VIX3M (Short-Term Panic Ratio) & USD/KRW
    vix_hist = yf.Ticker("^VIX").history(period="5d")
    if not vix_hist.empty:
        data["fg"]["vix"] = round(float(vix_hist["Close"].iloc[-1]), 2)

    try:
        vix3m_hist = yf.Ticker("^VIX3M").history(period="5d")
        if not vix3m_hist.empty:
            vix3m_val = round(float(vix3m_hist["Close"].iloc[-1]), 2)
            vix_now = float(data["fg"].get("vix") or 0)
            if vix3m_val > 0 and vix_now > 0:
                data["fg"]["vix3m"] = vix3m_val
                data["fg"]["vixRatio"] = round(vix_now / vix3m_val, 3)
                print(f"[OK] VIX3M fetched: {vix3m_val} (VIX/VIX3M ratio: {data['fg']['vixRatio']})")
            else:
                data["fg"]["vix3m"] = None
                data["fg"]["vixRatio"] = None
        else:
            data["fg"]["vix3m"] = None
            data["fg"]["vixRatio"] = None
    except Exception as exc:
        print(f"[WARN] ^VIX3M fetch failed ({exc}); setting vix3m/vixRatio to None.")
        data["fg"]["vix3m"] = None
        data["fg"]["vixRatio"] = None

    fx_hist = yf.Ticker("KRW=X").history(period="5d")
    if not fx_hist.empty:
        data.setdefault("fx", {})
        data["fx"]["usdkrw"] = round(float(fx_hist["Close"].iloc[-1]), 2)
        data["fx"]["updatedAt"] = fx_hist.index[-1].strftime("%Y-%m-%d")

    # 2. Fetch Core ETFs + Portfolio ETFs
    latest_date_str = data.get("asOfDate", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    data.setdefault("portfolioQuotes", {})

    all_tickers = list(dict.fromkeys(CORE_TICKERS + PORTFOLIO_TICKERS))
    for t in all_tickers:
        tk = yf.Ticker(t)
        is_core = t in CORE_TICKERS
        hd = tk.history(period="2y" if is_core else "5d", interval="1d").dropna(subset=["Close"])
        if len(hd) < 2:
            print(f"[WARN] Insufficient daily data for {t}; skipping.")
            continue

        latest_date_str = hd.index[-1].strftime("%Y-%m-%d")
        close_now = round(float(hd["Close"].iloc[-1]), 2)
        prev_close = round(float(hd["Close"].iloc[-2]), 2)

        if t in PORTFOLIO_TICKERS:
            pq = data["portfolioQuotes"].get(t, {})
            pq["price"] = close_now
            pq["prevClose"] = prev_close
            data["portfolioQuotes"][t] = pq

        if is_core and len(hd) >= 20:
            hw = tk.history(period="2y", interval="1wk").dropna(subset=["Close"])
            hd_1y = hd.tail(252)
            ath_52w = round(float(hd_1y["High"].max()), 2)
            low_52w = round(float(hd_1y["Low"].min()), 2)
            avg_vol = int(hd["Volume"].tail(30).mean())

            all_closes = [float(x) for x in hd["Close"].tolist()]
            sma200, sma200_diff_pct, hv20 = compute_regime_metrics(all_closes)

            etf_entry = data["etfs"][t]
            etf_entry["regularPrice"] = close_now
            etf_entry["afterHoursPrice"] = close_now
            etf_entry["prevClose"] = prev_close
            etf_entry["open"] = round(float(hd["Open"].iloc[-1]), 2)
            etf_entry["dayLow"] = round(float(hd["Low"].iloc[-1]), 2)
            etf_entry["dayHigh"] = round(float(hd["High"].iloc[-1]), 2)
            etf_entry["ath"] = max(ath_52w, float(etf_entry.get("ath", ath_52w)))
            etf_entry["low52w"] = low_52w
            etf_entry["volume"] = int(hd["Volume"].iloc[-1])
            if avg_vol > 0:
                etf_entry["avgVolume"] = avg_vol
            etf_entry["sma200"] = sma200
            etf_entry["sma200DiffPct"] = sma200_diff_pct
            etf_entry["hv20"] = hv20

            d_dates = [idx.strftime("%Y-%m-%d") for idx in hd_1y.index]
            d_closes = [float(x) for x in hd_1y["Close"].tolist()]
            d_lows = _safe_series(hd_1y, "Low", d_closes)
            d_highs = _safe_series(hd_1y, "High", d_closes)
            data["rsiDivergence"]["daily"][t] = detect_divergence(
                d_dates, d_closes, lows=d_lows, highs=d_highs, window=2, lookback=35
            )

            if len(hw) >= 20:
                w_dates = [idx.strftime("%Y-%m-%d") for idx in hw.index]
                w_closes = [float(x) for x in hw["Close"].tolist()]
                w_lows = _safe_series(hw, "Low", w_closes)
                w_highs = _safe_series(hw, "High", w_closes)
                data["rsiDivergence"]["weekly"][t] = detect_divergence(
                    w_dates, w_closes, lows=w_lows, highs=w_highs, window=2, lookback=30
                )

    # 2.5 Fetch Macro Rates (^TNX) & Credit Ratio (HYG/IEF)
    data["macro"] = fetch_macro_rates_and_credit(data.get("macro"))

    # 3. Update SOXX Forward P/E via 30-stock Weighted Harmonic Mean & refresh stale QQQ/SPY baselines
    soxx_fpe = fetch_soxx_forward_pe(as_of_date=latest_date_str)
    if soxx_fpe:
        data["etfs"]["SOXX"]["forwardPE"] = soxx_fpe["forwardPE"]
        data["etfs"]["SOXX"]["forwardPeSource"] = soxx_fpe["forwardPeSource"]
    elif data["etfs"]["SOXX"].get("forwardPE") in (None, 27.76):
        data["etfs"]["SOXX"]["forwardPE"] = 13.50
        data["etfs"]["SOXX"]["forwardPeSource"] = "StockAnalysis 기준 (자동계산 대기)"

    if data["etfs"]["QQQ"].get("forwardPE") in (None, 24.16):
        data["etfs"]["QQQ"]["forwardPE"] = 22.88
        data["etfs"]["QQQ"]["forwardPeSource"] = "MacroMicro 12월 선행"

    if data["etfs"]["SPY"].get("forwardPE") in (None, 17.10):
        data["etfs"]["SPY"]["forwardPE"] = 16.60
        data["etfs"]["SPY"]["forwardPeSource"] = "FactSet 12/11 12M 선행 (10년평균 19.1x)"

    # 4. Fetch CNN Fear & Greed with explicit freshness status
    fg_res = fetch_cnn_fear_greed(data["fg"], expected_date=latest_date_str)
    data["fg"]["fetchStatus"] = fg_res["status"]
    data["fg"]["fetchStatusText"] = fg_res["statusText"]
    if fg_res["score"] is not None:
        data["fg"]["score"] = fg_res["score"]
        mmdd = latest_date_str[5:].replace("-", "/")
        hist = data["fg"].get("history", [])
        if hist and hist[-1].get("label") == mmdd:
            hist[-1]["value"] = fg_res["score"]
        else:
            hist.append({"label": mmdd, "value": fg_res["score"]})
            data["fg"]["history"] = hist[-12:]

    data["asOfDate"] = latest_date_str
    ratio_val = data["fg"].get("vixRatio")
    ratio_txt = f" · R {ratio_val:.2f}" if isinstance(ratio_val, (int, float)) else ""
    data["fg"]["updatedLabel"] = f"{latest_date_str} 자동 업데이트 · VIX {data['fg']['vix']}{ratio_txt}"

    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"[OK] Updated data/latest.json for {latest_date_str}")


if __name__ == "__main__":
    main()

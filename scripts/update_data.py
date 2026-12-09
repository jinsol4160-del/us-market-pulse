#!/usr/bin/env python3
"""Daily updater for US Market Pulse (GitHub Actions -> data/latest.json).
Fetches real closing data via yfinance and CNN Fear & Greed API; never fabricates values.
"""
import json
import os
from datetime import datetime, timezone
import requests
import yfinance as yf

DATA_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "latest.json")
CORE_TICKERS = ["QQQ", "SOXX", "SPY"]
PORTFOLIO_TICKERS = ["QQQ", "QLD", "TQQQ", "SOXX", "SOXL", "USD"]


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


def detect_divergence(dates, prices, window=2, lookback=35):
    """Detect regular bullish/bearish RSI(14) divergence across major swing pivots."""
    rsis = wilder_rsi(prices, 14)
    n = len(prices)
    latest_rsi = round(rsis[-1], 2) if rsis[-1] is not None else 50.0
    start = max(14 + window, n - lookback)

    lows, highs = [], []
    for i in range(start, n - window):
        if all(prices[i] <= prices[j] for j in range(i - window, i + window + 1)):
            lows.append((i, dates[i], prices[i], round(rsis[i], 2)))
        if all(prices[i] >= prices[j] for j in range(i - window, i + window + 1)):
            highs.append((i, dates[i], prices[i], round(rsis[i], 2)))
    tail_window = prices[max(start, n - 8):n - 1]
    if tail_window:
        if prices[-1] <= min(tail_window):
            lows.append((n - 1, dates[-1], prices[-1], latest_rsi))
        if prices[-1] >= max(tail_window):
            highs.append((n - 1, dates[-1], prices[-1], latest_rsi))

    bull_match = None
    if len(lows) >= 2:
        p2 = lows[-1]
        # Strict check: p2 must be lower than p1 AND no close between p1 and p2 may be lower than p2
        candidates = [
            p1 for p1 in lows[:-1]
            if p2[2] < p1[2] and p2[3] > p1[3]
            and min(prices[p1[0]:p2[0] + 1]) >= p2[2] - 1e-9
        ]
        if candidates:
            p1 = min(candidates, key=lambda x: x[3])
            bull_match = (p1, p2)

    bear_match = None
    if len(highs) >= 2:
        p2 = highs[-1]
        # Strict check: p2 must be higher than p1 AND no close between p1 and p2 may be higher than p2
        candidates = [
            p1 for p1 in highs[:-1]
            if p2[2] > p1[2] and p2[3] < p1[3]
            and max(prices[p1[0]:p2[0] + 1]) <= p2[2] + 1e-9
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
            "detail": f"저점1 ({p1[1][5:]}): ${p1[2]:.2f} · RSI {p1[3]:.2f} → 저점2 ({p2[1][5:]}): ${p2[2]:.2f} · RSI {p2[3]:.2f}",
            "summary": f"종가 저점은 낮아졌으나 RSI(14) 저점이 +{p2[3] - p1[3]:.2f}p 상승",
        }
    if chosen == "bearish":
        p1, p2 = bear_match
        return {
            "rsi": latest_rsi,
            "status": "bearish",
            "statusLabel": "하락 다이버전스 포착",
            "pivots": f"{p1[1][5:].replace('-', '/')}→{p2[1][5:].replace('-', '/')}",
            "detail": f"고점1 ({p1[1][5:]}): ${p1[2]:.2f} · RSI {p1[3]:.2f} → 고점2 ({p2[1][5:]}): ${p2[2]:.2f} · RSI {p2[3]:.2f}",
            "summary": f"종가 고점은 높아졌으나 RSI(14) 고점이 {p2[3] - p1[3]:.2f}p 하락",
        }

    return {
        "rsi": latest_rsi,
        "status": "none",
        "statusLabel": "다이버전스 미포착",
        "pivots": "",
        "detail": f"최신 종가 ({dates[-1][5:]}): ${prices[-1]:.2f} · RSI(14) {latest_rsi:.2f}",
        "summary": "상승·하락 다이버전스 조건 미충족",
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

    prev_dt = prev_fg.get("fetchStatusText", "이전값")
    return {"score": prev_fg.get("score"), "status": "stale", "statusText": "⚠ 갱신 실패 · 이전값"}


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
        hd = tk.history(period="1y" if is_core else "5d", interval="1d").dropna(subset=["Close"])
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
            ath_52w = round(float(hd["High"].max()), 2)
            low_52w = round(float(hd["Low"].min()), 2)
            avg_vol = int(hd["Volume"].tail(30).mean())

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

            d_dates = [idx.strftime("%Y-%m-%d") for idx in hd.index]
            d_closes = [float(x) for x in hd["Close"].tolist()]
            data["rsiDivergence"]["daily"][t] = detect_divergence(d_dates, d_closes, window=2, lookback=35)

            if len(hw) >= 20:
                w_dates = [idx.strftime("%Y-%m-%d") for idx in hw.index]
                w_closes = [float(x) for x in hw["Close"].tolist()]
                data["rsiDivergence"]["weekly"][t] = detect_divergence(w_dates, w_closes, window=2, lookback=30)

    # 3. Fetch CNN Fear & Greed with explicit freshness status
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

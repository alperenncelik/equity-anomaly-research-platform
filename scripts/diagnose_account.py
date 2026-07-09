#!/usr/bin/env python3
"""
scripts/diagnose_account.py -- READ-ONLY Alpaca account diagnostic.

Hicbir emir gonderMEZ, pozisyon kapatMAZ. Sadece okur ve rapor eder.
Sorulara cevap verir:
  - Hesap simdi ne durumda? Gunluk P&L ne? (yuzde kac?)
  - Hangi pozisyonlar acik? long mu short mu? her biri ne kadar kar/zarar?
  - Son 10 gun hangi emirler gitti / doldu / iptal oldu?
  - Tum gerceklesen islemler (FILL activities) + pozisyon tutarlilik kontrolu.
  - Equity egrisi (dusus ne zaman oldu?).

Kullanim (repo kokunden, venv aktifken):
    PYTHONPATH=. python scripts/diagnose_account.py

.env dosyasindaki ALPACA_API_KEY / ALPACA_SECRET_KEY / ALPACA_PAPER kullanilir.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

# .env'i yukle (repo koku)
try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    # dotenv yoksa ortam degiskenleri zaten set edilmis varsayilir
    pass

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderStatus, QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest, GetPortfolioHistoryRequest


def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def main() -> None:
    paper = os.getenv("ALPACA_PAPER", "true").lower() != "false"
    client = TradingClient(
        api_key=os.environ["ALPACA_API_KEY"],
        secret_key=os.environ["ALPACA_SECRET_KEY"],
        paper=paper,
    )

    mode = "PAPER (sanal para)" if paper else "LIVE (GERCEK PARA)"
    print(f"\n=== ALPACA HESAP TESHIS  |  mod: {mode} ===\n")

    # ---- Hesap ozeti ----
    a = client.get_account()
    eq = _f(a.equity)
    le = _f(a.last_equity)  # onceki islem gunu kapanis
    pnl = eq - le
    pct = (eq / le - 1) * 100 if le else 0.0
    print("--- HESAP ---")
    print(f"  equity (simdi)     : ${eq:,.2f}")
    print(f"  last_equity (dun)  : ${le:,.2f}")
    print(f"  gunluk P&L         : ${pnl:,.2f}   ({pct:+.2f}%)")
    print(f"  cash               : ${_f(a.cash):,.2f}")
    print(f"  long market value  : ${_f(a.long_market_value):,.2f}")
    print(f"  short market value : ${_f(a.short_market_value):,.2f}")
    print(f"  buying power       : ${_f(a.buying_power):,.2f}")
    print(f"  hesap durumu       : {a.status}  "
          f"trading_blocked={a.trading_blocked}  account_blocked={a.account_blocked}")
    print()

    # ---- Acik pozisyonlar ----
    print("--- ACIK POZISYONLAR ---")
    positions = client.get_all_positions()
    if not positions:
        print("  (acik pozisyon YOK)")
    else:
        total_upl = 0.0
        print(f"  {'sym':6} {'yon':5} {'qty':>9} {'giris':>9} {'son':>9} "
              f"{'deger':>11} {'gerceklesmemis P&L':>18}")
        for p in sorted(positions, key=lambda x: _f(x.unrealized_pl)):
            upl = _f(p.unrealized_pl)
            total_upl += upl
            print(f"  {p.symbol:6} {p.side.value:5} {p.qty:>9} "
                  f"${_f(p.avg_entry_price):>8.2f} ${_f(p.current_price):>8.2f} "
                  f"${_f(p.market_value):>10.2f} "
                  f"${upl:>9.2f} ({_f(p.unrealized_plpc)*100:+6.1f}%)")
        print(f"\n  TOPLAM gerceklesmemis P&L: ${total_upl:,.2f}")
    print()

    # ---- Son 10 gunun DOLAN emirleri + realized nakit akisi ----
    print("--- DOLAN EMIRLER (son 10 gun) + nakit akisi ---")
    after = datetime.now(timezone.utc) - timedelta(days=10)
    all_orders = []
    page_after = after
    for _ in range(20):  # guvenlik ust siniri
        batch = client.get_orders(
            filter=GetOrdersRequest(
                status=QueryOrderStatus.CLOSED,
                after=page_after,
                limit=500,
                direction="asc",
                nested=False,
            )
        )
        if not batch:
            break
        all_orders.extend(batch)
        if len(batch) < 500:
            break
        page_after = batch[-1].submitted_at or batch[-1].created_at

    filled = [o for o in all_orders if str(getattr(o.status, "value", o.status)) ==
              str(getattr(OrderStatus.FILLED, "value", "filled"))]
    filled.sort(key=lambda o: (o.filled_at or o.submitted_at or o.created_at))

    cash_by_sym: dict[str, float] = {}
    net_cash = 0.0
    if not filled:
        print("  (son 10 gunde dolan emir yok)")
    else:
        print(f"  {'zaman':11} {'sym':6} {'yon':5} {'dolan':>7} {'fiyat':>10} "
              f"{'nakit etkisi':>14}")
        for o in filled:
            side = str(getattr(o.side, "value", o.side))
            fq = _f(o.filled_qty)
            price = _f(o.filled_avg_price)
            cash = fq * price * (1 if side == "sell" else -1)
            net_cash += cash
            cash_by_sym[o.symbol] = cash_by_sym.get(o.symbol, 0.0) + cash
            t = o.filled_at or o.submitted_at or o.created_at
            t_s = t.astimezone(timezone.utc).strftime("%m-%d %H:%M") if t else "-"
            print(f"  {t_s:11} {o.symbol:6} {side:5} {fq:>7.0f} "
                  f"${price:>8.2f} ${cash:>+12.2f}")
        print("\n  --- sembol basina net nakit (+ girdi / - cikti) ---")
        for sym, c in sorted(cash_by_sym.items(), key=lambda kv: kv[1]):
            print(f"    {sym:6} ${c:>+12.2f}")
        print(f"\n  NET NAKIT AKISI (son 10 gun): ${net_cash:>+,.2f}")
        canceled = [o for o in all_orders if "cancel" in
                    str(getattr(o.status, "value", o.status)).lower()]
        print(f"  Iptal olan emir sayisi (son 10 gun): {len(canceled)}  "
              f"<-- yuksekse dongu/bug isareti")
    print()

    # ---- GERCEK gerceklesen islemler (FILL activities, REST) ----
    print("--- TUM GERCEKLESEN ISLEMLER (FILL activities, ground truth) ---")
    import json
    import ssl
    import urllib.parse
    import urllib.request

    try:
        import certifi

        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ssl_ctx = ssl.create_default_context()

    base = "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets"
    q = urllib.parse.urlencode({
        "after": after.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "page_size": 100,
        "direction": "desc",
    })
    req = urllib.request.Request(
        f"{base}/v2/account/activities/FILL?{q}",
        headers={
            "APCA-API-KEY-ID": os.environ["ALPACA_API_KEY"],
            "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"],
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20, context=ssl_ctx) as r:
            acts = json.loads(r.read().decode())
    except Exception as e:
        acts = []
        print(f"  (activities REST okunamadi: {e})")

    if acts:
        acts.sort(key=lambda a: a.get("transaction_time", ""))  # eskiden yeniye
        realized_cash: dict[str, float] = {}
        print(f"  {'zaman':16} {'sym':6} {'yon':11} {'qty':>7} {'fiyat':>9} "
              f"{'nakit':>13}")
        for act in acts:
            sym = act.get("symbol", "?")
            side = act.get("side", "?")          # buy / sell / sell_short
            qty = _f(act.get("qty"))
            price = _f(act.get("price"))
            cash = qty * price * (1 if side.startswith("sell") else -1)
            realized_cash[sym] = realized_cash.get(sym, 0.0) + cash
            t = act.get("transaction_time", "")[:16].replace("T", " ")
            print(f"  {t:16} {sym:6} {side:11} {qty:>7.0f} ${price:>7.2f} "
                  f"${cash:>+11.2f}")

        # RECONCILIATION: islemlerden cikan pozisyon vs GERCEK pozisyon
        print("\n  --- POZISYON TUTARLILIK KONTROLU (islem kaydi vs gercek) ---")
        implied_qty: dict[str, float] = {}
        for act in acts:
            sym = act.get("symbol", "?")
            side = act.get("side", "")
            qty = _f(act.get("qty"))
            implied_qty[sym] = implied_qty.get(sym, 0.0) + (
                qty if side == "buy" else -qty
            )
        actual_qty = {p.symbol: _f(p.qty) for p in positions}
        mismatch = False
        print(f"    {'sym':6} {'islemlerden':>12} {'gercek':>9} {'FARK':>9}")
        for sym in sorted(set(list(implied_qty) + list(actual_qty))):
            imp = implied_qty.get(sym, 0.0)
            act_q = actual_qty.get(sym, 0.0)
            diff = act_q - imp
            flag = "  <-- ACIKLANAMAYAN" if abs(diff) > 0.5 else ""
            if abs(diff) > 0.5:
                mismatch = True
            print(f"    {sym:6} {imp:>12.0f} {act_q:>9.0f} {diff:>+9.0f}{flag}")
        if mismatch:
            print("\n    ==> Islem kaydiyla aciklanamayan pozisyon farki var.")
            print("        Bu, hesabin RESET edildigini ya da islem-disi likidasyon")
            print("        (close_all_positions) oldugunu gosterir.")
    print()

    # ---- Equity egrisi: dusus ne zaman oldu? ----
    print("--- EQUITY EGRISI (son 1 hafta, gunluk) ---")
    try:
        hist = client.get_portfolio_history(
            GetPortfolioHistoryRequest(period="1W", timeframe="1D")
        )
        ts_list = getattr(hist, "timestamp", None) or []
        eq_list = getattr(hist, "equity", None) or []
        pl_list = getattr(hist, "profit_loss", None) or []
        for i, t in enumerate(ts_list):
            e = _f(eq_list[i]) if i < len(eq_list) else 0.0
            pl = _f(pl_list[i]) if i < len(pl_list) else 0.0
            day = datetime.fromtimestamp(int(t), tz=timezone.utc).strftime("%m-%d")
            print(f"  {day}  equity=${e:>12,.2f}  gun P&L=${pl:>+11,.2f}")
    except Exception as e:
        print(f"  (portfolio history okunamadi: {e})")
    print()

    # ---- Bugunun saatlik equity egrisi: dusus ne zaman? ----
    print("--- BUGUN ICI EQUITY (5 dakikalik) ---")
    try:
        hist2 = client.get_portfolio_history(
            GetPortfolioHistoryRequest(period="1D", timeframe="5Min")
        )
        ts_list = getattr(hist2, "timestamp", None) or []
        eq_list = getattr(hist2, "equity", None) or []
        prev = None
        biggest_drop = (0.0, None)  # (delta, time)
        shown = 0
        for i, t in enumerate(ts_list):
            e = _f(eq_list[i]) if i < len(eq_list) else None
            if e is None or e == 0.0:
                continue
            tm = datetime.fromtimestamp(int(t), tz=timezone.utc).strftime("%H:%M")
            delta = (e - prev) if prev is not None else 0.0
            if delta < biggest_drop[0]:
                biggest_drop = (delta, tm)
            if prev is None or abs(delta) >= 500:
                print(f"  {tm}  equity=${e:>12,.2f}  degisim=${delta:>+11,.2f}")
                shown += 1
            prev = e
        if biggest_drop[1]:
            print(f"\n  EN BUYUK TEK DUSUS: ${biggest_drop[0]:>+,.2f} @ {biggest_drop[1]} UTC")
        if shown == 0:
            print("  (bugun icin intraday veri yok)")
    except Exception as e:
        print(f"  (intraday history okunamadi: {e})")
    print()

    print(f"Rapor zamani (UTC): {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}")
    print("NOT: Bu script sadece OKUR. Hicbir emir gonderilmedi, hicbir pozisyon kapatilmadi.\n")


if __name__ == "__main__":
    main()

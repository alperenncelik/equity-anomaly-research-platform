import os
import asyncio
import requests
from dotenv import load_dotenv

load_dotenv()
results = []

def check(name, ok, detail=""):
    mark = "BASARILI" if ok else "BASARISIZ"
    results.append((name, ok, detail))
    print(f"[{mark}] {name}: {detail}")

# 1. ALPACA
try:
    from alpaca.trading.client import TradingClient
    c = TradingClient(api_key=os.getenv("ALPACA_API_KEY"),
                      secret_key=os.getenv("ALPACA_SECRET_KEY"), paper=True)
    acct = c.get_account()
    check("Alpaca", True, f"equity ${float(acct.equity):,.0f}")
except Exception as e:
    check("Alpaca", False, str(e)[:120])

# 2. DEEPSEEK
try:
    from openai import OpenAI
    client = OpenAI(base_url="https://api.deepseek.com/v1",
                    api_key=os.getenv("DEEPSEEK_API_KEY"))
    r = client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "reply with just: ok"}],
        max_tokens=5)
    check("DeepSeek", True, "model responded")
except Exception as e:
    check("DeepSeek", False, str(e)[:120])

# 3. FRED
try:
    k = os.getenv("FRED_API_KEY")
    r = requests.get("https://api.stlouisfed.org/fred/series/observations",
        params={"series_id":"VIXCLS","api_key":k,"file_type":"json",
                "sort_order":"desc","limit":1}, timeout=10)
    r.raise_for_status()
    v = r.json()["observations"][0]["value"]
    check("FRED", True, f"VIX={v}")
except Exception as e:
    check("FRED", False, str(e)[:120])

# 4. POLYGON
try:
    k = os.getenv("POLYGON_API_KEY")
    r = requests.get(f"https://api.polygon.io/v2/aggs/ticker/AAPL/prev",
                     params={"apiKey":k}, timeout=10)
    r.raise_for_status()
    data = r.json()
    if data.get("results"):
        check("Polygon", True, f"AAPL close ${data['results'][0]['c']}")
    else:
        check("Polygon", False, f"no data: {data.get('status')}")
except Exception as e:
    check("Polygon", False, str(e)[:120])

# 5. EODHD — test the endpoint the PIPELINE actually uses (calendar/earnings),
#    not the EOD price endpoint (which is a different EODHD add-on/plan).
try:
    from datetime import date, timedelta
    k = os.getenv("EODHD_API_KEY")
    frm = (date.today() - timedelta(days=5)).isoformat()
    to  = date.today().isoformat()
    r = requests.get("https://eodhd.com/api/calendar/earnings",
                     params={"api_token":k,"fmt":"json","from":frm,"to":to}, timeout=15)
    if r.status_code == 200:
        n = len(r.json().get("earnings", []))
        check("EODHD", True, f"earnings calendar OK ({n} rows)")
    elif r.status_code in (402, 403):
        check("EODHD", False, f"HTTP {r.status_code} — calendar/earnings not in your plan")
    elif r.status_code == 401:
        check("EODHD", False, "HTTP 401 — invalid/expired api_token")
    elif r.status_code == 429:
        check("EODHD", False, "HTTP 429 — daily API-call limit reached")
    else:
        check("EODHD", False, f"HTTP {r.status_code}: {r.text[:100]}")
except Exception as e:
    check("EODHD", False, str(e)[:120])

# 6. TELEGRAM
async def test_telegram():
    try:
        from telegram import Bot
        bot = Bot(token=os.getenv("TELEGRAM_BOT_TOKEN"))
        await bot.send_message(chat_id=int(os.getenv("TELEGRAM_CHAT_ID")),
                               text="Test mesaji: baglanti calisiyor!")
        check("Telegram", True, "test message sent - check your phone")
    except Exception as e:
        check("Telegram", False, str(e)[:120])

asyncio.run(test_telegram())

# OZET
print("\n" + "="*40)
ok_count = sum(1 for _,ok,_ in results if ok)
print(f"SONUC: {ok_count}/{len(results)} baglanti calisiyor")
for name, ok, _ in results:
    print(f"  {'OK ' if ok else 'X  '} {name}")

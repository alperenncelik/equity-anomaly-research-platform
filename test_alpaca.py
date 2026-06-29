import os
from dotenv import load_dotenv
from alpaca.trading.client import TradingClient

load_dotenv()

key = os.getenv("ALPACA_API_KEY")
secret = os.getenv("ALPACA_SECRET_KEY")

if not key or not secret:
    print("HATA: .env dosyasinda ALPACA_API_KEY veya ALPACA_SECRET_KEY bulunamadi.")
    exit()

try:
    client = TradingClient(api_key=key, secret_key=secret, paper=True)
    account = client.get_account()
    print("BAGLANTI BASARILI")
    print(f"Hesap durumu: {account.status}")
    print(f"Bakiye (equity): ${float(account.equity):,.2f}")
    print(f"Nakit: ${float(account.cash):,.2f}")
except Exception as e:
    print("BAGLANTI BASARISIZ")
    print(f"Hata: {e}")

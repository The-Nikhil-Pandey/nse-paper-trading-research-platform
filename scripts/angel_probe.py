import pyotp
from SmartApi import SmartConnect

from pt.config import get_secrets

s = get_secrets()
api = SmartConnect(api_key=s.angel_api_key.get_secret_value())
resp = api.generateSession(clientCode=s.angel_client_code,
                           password=s.angel_pin.get_secret_value(),
                           totp=pyotp.TOTP(s.angel_totp_secret.get_secret_value()).now())
print("login status:", resp.get("status"))

try:
    prof = api.getProfile(api.refresh_token)
    print("profile:", prof.get("status"), prof.get("data", {}).get("name", ""))
except Exception as e:
    print("profile EXC:", e)

try:
    ltp = api.ltpData("NSE", "HDFCBANK-EQ", "1333")
    print("ltp:", ltp)
except Exception as e:
    print("ltp EXC:", e)

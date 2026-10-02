r"""One-time phone setup: creates the phone link's secret key and your private
notification topic, then shows QR codes to scan with your phone.

Run it with:  .venv\Scripts\python phone_setup.py
Add --new-key to lock out old links (e.g. if your phone was lost).
"""
import os
import re
import secrets
import sys

import qrcode
from dotenv import load_dotenv
from PIL import Image, ImageDraw

import notify
import remote

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, ".env")
QR_FILE = os.path.join(HERE, "phone_setup.png")


def ensure_setting(key: str, make_value, replace: bool = False) -> str:
    """Return the setting from .env, creating it (or replacing it) if needed."""
    with open(ENV_FILE, encoding="utf-8") as f:
        text = f.read()
    match = re.search(rf"^{key}=(.+)$", text, flags=re.M)
    if match and not replace:
        return match.group(1).strip()
    value = make_value()
    if match:
        text = text.replace(match.group(0), f"{key}={value}")
    else:
        if "# Phone link" not in text:
            text = text.rstrip("\n") + "\n\n# Phone link (made by phone_setup.py) - keep these secret\n"
        text = text.rstrip("\n") + f"\n{key}={value}\n"
    with open(ENV_FILE, "w", encoding="utf-8") as f:
        f.write(text)
    return value


def qr_card(data: str, caption: str) -> Image.Image:
    code = qrcode.make(data, box_size=8, border=3).convert("RGB")
    card = Image.new("RGB", (code.width, code.height + 50), "white")
    card.paste(code, (0, 0))
    ImageDraw.Draw(card).text((20, code.height + 12), caption, fill="black", font_size=22)
    return card


def main() -> None:
    key = ensure_setting("REMOTE_KEY", lambda: secrets.token_urlsafe(24), replace="--new-key" in sys.argv)
    topic = ensure_setting("NTFY_TOPIC", lambda: "jarvis-" + secrets.token_hex(10))
    load_dotenv(ENV_FILE, override=True)

    ip = remote.tailscale_ip()
    if not ip:
        print("Tailscale isn't running on this PC. Open Tailscale, sign in, then run this again.")
        return
    link = f"http://{ip}:{remote.PORT}/?key={key}"

    cards = [qr_card(f"ntfy://ntfy.sh/{topic}", "1. Scan to subscribe in ntfy"),
             qr_card(link, "2. Scan to open Jarvis")]
    sheet = Image.new("RGB", (sum(c.width for c in cards) + 40, max(c.height for c in cards) + 20), "white")
    x = 10
    for card in cards:
        sheet.paste(card, (x, 10))
        x += card.width + 20
    sheet.save(QR_FILE)

    sent = notify.push("Jarvis is linked", "Notifications from your PC will appear here.", tags=["robot"])
    print("Phone setup\n-----------")
    print("1. In the ntfy app: tap +, and subscribe to this topic (or scan the left QR code):")
    print(f"      {topic}")
    print("2. On your phone (with Tailscale on), open this link or scan the right QR code:")
    print(f"      {link}")
    print("   Then tap the browser menu -> 'Add to Home screen' to make it an app icon.")
    print(f"\nA test notification was {'sent' if sent else 'NOT sent (check your internet)'}.")
    print("Restart Jarvis afterwards so the phone link turns on.")
    print(f"\nQR codes: {QR_FILE}")
    os.startfile(QR_FILE)


if __name__ == "__main__":
    main()

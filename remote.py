"""Phase 4: control Jarvis from your phone.

Jarvis serves a small web page on your private Tailscale network (never the open
internet), protected by a secret key. From the phone you can chat with Jarvis and
approve or deny risky actions; approval requests also arrive as ntfy notifications.
"""
import hmac
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import memory
import messaging
import notify
import pc_notify
import permissions
import phone_life

PORT = 8765
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "assets", "phone.html")
# The Jarvis Link phone app (phase 5), built from the android folder. It holds no secrets.
APP_APK = os.path.join(HERE, "android", "app", "build", "outputs", "apk", "debug", "app-debug.apk")
APPROVAL_TIMEOUT = 180  # seconds to wait for an answer from the phone before saying no
TAILSCALE = r"C:\Program Files\Tailscale\tailscale.exe"

PHONE_PROMPT = """

The user is messaging you from their phone and may be away from the computer, so
they can't see the PC screen - describe results instead of pointing at the screen.
Keep replies short, like a text message. Risky actions are approved on the phone.
To look things up, use web_search (and read_webpage for details) - they run in the
background. Never open a browser for this: the user wants the answer, not a window."""

LOCKED_PROMPT = """

The phone is LOCKED. General questions (weather, news, facts, the time) are fine: answer
them with web_search and read_webpage only - not run_command or other PC tools.
Anything personal (messages, files, photos, calendar, location, memory, the PC) is locked,
but don't refuse on your own: call the tool that would do it. It reports that the phone is
locked, and the phone then asks the user to unlock and runs the request again."""


def tailscale_ip() -> str | None:
    """This PC's private Tailscale address (100.x.x.x), or None if Tailscale isn't running."""
    try:
        result = subprocess.run([TAILSCALE, "ip", "-4"], capture_output=True, text=True, timeout=10,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    ip = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
    return ip if ip.startswith("100.") else None


class Remote:
    def __init__(self, brain, locked_brain, handle_turn, system_prompt: str) -> None:
        self.brain = brain  # the phone gets its own conversation, separate from voice
        self.locked_brain = locked_brain  # "Hey Jarvis" on a locked phone: no history, no private tools
        self.handle_turn = handle_turn
        self.system = system_prompt + PHONE_PROMPT
        self.key = os.getenv("REMOTE_KEY", "")
        self.host = tailscale_ip()
        self.chat: list[dict] = []  # what the phone page shows
        self.pending: dict[str, dict] = {}  # approval requests waiting for an answer
        self.busy = False

    def start(self) -> bool:
        if not self.key:
            print("  (phone link off: run phone_setup.py first)")
            return False
        if not self.host:
            print("  (phone link off: Tailscale isn't running on this PC)")
            return False
        remote = self

        class Handler(_Handler):
            owner = remote

        server = ThreadingHTTPServer((self.host, PORT), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"  (phone link on: http://{self.host}:{PORT})")
        return True

    # ------------------------------------------------------------ chat

    def ask(self, text: str, locked: bool = False) -> tuple[str, bool]:
        """Returns Jarvis's reply, and whether it needs the phone unlocked to go further."""
        self._add("you", text)
        self.busy = True
        try:
            permissions.set_asker_for_this_thread(self.approve_on_phone)
            permissions.set_phone_locked(locked)
            if locked:
                self.locked_brain.reset()  # never carries anything over
                reply = self.handle_turn(self.locked_brain, text, self.system + LOCKED_PROMPT)
            else:
                reply = self.handle_turn(self.brain, text, self.system)
            needs_unlock = permissions.blocked_while_locked()
        finally:
            permissions.set_phone_locked(False)
            self.busy = False
        self._add("jarvis", reply)
        return reply, needs_unlock

    def new_conversation(self) -> None:
        self.brain.reset()
        self.chat.clear()

    def _add(self, who: str, text: str) -> None:
        self.chat.append({"who": who, "text": text, "time": time.time()})
        del self.chat[:-60]

    # ------------------------------------------------------------ approvals

    def approve_on_phone(self, question: str, spoken: str) -> bool:
        """Ask on the phone (page + notification with Allow/Deny buttons) and wait."""
        request_id = secrets.token_hex(4)
        token = secrets.token_urlsafe(16)  # one-time token, so the notification never carries the main key
        entry = {"question": question, "token": token, "answer": None, "event": threading.Event()}
        self.pending[request_id] = entry

        def button(label: str, allow: int) -> dict:
            url = f"http://{self.host}:{PORT}/api/approve?id={request_id}&allow={allow}&token={token}"
            return {"action": "http", "label": label, "url": url, "method": "POST", "clear": True}

        notify.push("Jarvis needs your OK", question.replace("Jarvis wants to", "Wants to"),
                    priority="high", tags=["warning"],
                    actions=[button("Allow", 1), button("Deny", 0)])
        entry["event"].wait(APPROVAL_TIMEOUT)
        self.pending.pop(request_id, None)
        return bool(entry["answer"])

    def answer(self, request_id: str, allow: bool, token: str | None = None) -> bool:
        entry = self.pending.get(request_id)
        if not entry or (token is not None and not hmac.compare_digest(token, entry["token"])):
            return False
        entry["answer"] = allow
        entry["event"].set()
        return True

    def state(self) -> dict:
        return {
            "chat": self.chat,
            "busy": self.busy,
            "pending": [{"id": i, "question": e["question"]} for i, e in self.pending.items()],
            "app_connected": messaging.phone_connected(),
        }


class _Handler(BaseHTTPRequestHandler):
    owner: Remote

    def log_message(self, *_args) -> None:  # keep the log quiet
        pass

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data).encode())

    def _authorised(self) -> bool:
        key = self.headers.get("X-Jarvis-Key", "")
        return bool(key) and hmac.compare_digest(key, self.owner.key)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return {}

    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if path == "/":
            with open(PAGE, "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif path == "/jarvis-link.apk":
            if not os.path.exists(APP_APK):
                return self._json(404, {"error": "app not built yet"})
            with open(APP_APK, "rb") as f:
                self._send(200, f.read(), "application/vnd.android.package-archive")
        elif not self._authorised():
            self._json(401, {"error": "wrong key"})
        elif path == "/api/state":
            self._json(200, self.owner.state())
        elif path == "/api/phone/config":  # lets the phone ask Gemini itself when the PC is off
            self._json(200, {"gemini_key": os.getenv("GEMINI_API_KEY", ""),
                             "gemini_model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
                             "memory": memory.facts()})
        elif path == "/api/phone/poll":  # the Jarvis Link app waiting for replies to send
            self._json(200, {"commands": messaging.next_commands()})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        url = urllib.parse.urlparse(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        # Approve/Deny buttons in the notification use a one-time token instead of the key
        if url.path == "/api/approve" and "token" in query:
            ok = self.owner.answer(query.get("id", ""), query.get("allow") == "1", query["token"])
            return self._json(200 if ok else 404, {"ok": ok})
        if not self._authorised():
            return self._json(401, {"error": "wrong key"})
        if url.path == "/api/phone/transcribe":  # the phone's recorded question (16 kHz int16)
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= 60 * 16_000 * 2:  # up to a minute
                return self._json(400, {"error": "bad recording"})
            import numpy as np
            import voice  # Whisper lives there; loaded once, shared with the PC's voice
            audio = np.frombuffer(self.rfile.read(length), dtype=np.int16)
            return self._json(200, {"text": voice.transcribe(audio)})
        if url.path == "/api/phone/file":  # a file Jarvis asked the phone for (raw bytes)
            length = int(self.headers.get("Content-Length") or 0)
            ok = phone_life.save_upload(query.get("id", ""), query.get("name", "file"), self.rfile, length)
            return self._json(200 if ok else 400, {"ok": ok})
        body = self._body()
        if url.path == "/api/ask":
            text = str(body.get("text", "")).strip()[:2000]
            if not text:
                return self._json(400, {"error": "empty message"})
            if self.owner.busy:
                return self._json(409, {"error": "Jarvis is still working on your last message"})
            reply, needs_unlock = self.owner.ask(text, locked=bool(body.get("locked")))
            self._json(200, {"reply": reply, "needs_unlock": needs_unlock})
        elif url.path == "/api/approve":
            ok = self.owner.answer(str(body.get("id", "")), bool(body.get("allow")))
            self._json(200 if ok else 404, {"ok": ok})
        elif url.path == "/api/new":
            self.owner.new_conversation()
            self._json(200, {"ok": True})
        elif url.path == "/api/phone/messages":  # a message notification arrived on the phone
            messaging.receive(body)
            self._json(200, {"ok": True})
        elif url.path == "/api/phone/call":  # the phone is ringing, or a call was missed
            pc_notify.call(str(body.get("caller", "Someone"))[:80], str(body.get("state", "ringing")))
            self._json(200, {"ok": True})
        elif url.path == "/api/phone/result":  # whether a reply or text was sent
            messaging.report(body)
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not found"})

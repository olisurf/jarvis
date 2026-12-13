"""Playing songs and videos in one step: find the top YouTube result in the background,
then open it straight on its own page, where it starts playing. No clicking around the
screen, so no "control your mouse" permission and no wait while the AI drives the browser.
"""
import asyncio
import contextlib
import difflib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import urllib.parse

import httpx
from anthropic import beta_tool

from messaging import send_to_phone

_VIDEO = re.compile(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"')



def run_quick(make_coro, default=None, seconds=2.0):
    """Run a Windows media call in a side thread and give up after `seconds`.
    The media API sometimes never answers; that froze Jarvis right after "Hey Jarvis"."""
    import threading
    box = [default]

    def work():
        try:
            box[0] = asyncio.run(make_coro())
        except Exception:
            pass
    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    return box[0]

def youtube_top(query: str) -> tuple[str, str] | None:
    """(video id, title) of the first YouTube result, or None."""
    page = httpx.get("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query),
                     headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                            "(KHTML, like Gecko) Chrome/130 Safari/537.36",
                              "Accept-Language": "en"},
                     cookies={"CONSENT": "YES+"}, timeout=15, follow_redirects=True).text
    found = _VIDEO.search(page)
    return (found.group(1), json.loads('"' + found.group(2) + '"')) if found else None


# Friendly names for the apps Windows reports as playing
_APP_NAMES = {"Chrome": "Chrome", "MSEdge": "Edge", "Spotify": "Spotify", "ZuneMusic": "Media Player"}


def _app_name(app_id: str) -> str:
    return next((name for key, name in _APP_NAMES.items() if key in app_id), app_id.split("!")[0])


def _sessions(pause: bool = False) -> list[tuple[str, str, bool]]:
    """Everything with a media player on the PC: (app, title, playing). Optionally pause the
    ones that are playing - used before starting a new song, so tabs don't play over each other."""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Media
    except ImportError:
        return []

    async def check():
        found = []
        for session in (await Media.request_async()).get_sessions():
            info = await session.try_get_media_properties_async()
            playing = session.get_playback_info().playback_status == 4  # 4 = playing
            if playing and pause:
                await session.try_pause_async()
            found.append((_app_name(session.source_app_user_model_id), info.title, playing))
        return found

    return run_quick(check, [])


def _youtube_window():
    """A Chrome or Edge window whose visible tab is YouTube, or None."""
    import pygetwindow as gw
    return next((w for w in gw.getAllWindows()
                 if "YouTube" in w.title and ("Google Chrome" in w.title or "Edge" in w.title)), None)


def _focus(window) -> None:
    if window.isMinimized:
        window.restore()
    try:
        window.activate()
    except Exception:
        import pyautogui
        pyautogui.click(window.left + window.width // 2, window.top + 10)  # its title bar
    time.sleep(0.3)


def _play_in_existing_tab(url: str) -> bool:
    """Load the song in the YouTube tab that's already open (so there's never a second one).
    Puts you back in the window you were using. False if there's no YouTube tab to reuse."""
    import pyautogui
    import pygetwindow as gw
    import pyperclip

    window = _youtube_window()
    you_were_in = gw.getActiveWindow()
    if window is None:
        # A YouTube tab may be open behind another tab: Chrome's tab search can jump to it
        chrome = next((w for w in gw.getAllWindows() if w.title.endswith("Google Chrome")), None)
        if chrome is None or not any(app == "Chrome" for app, _, _ in _sessions()):
            return False
        _focus(chrome)
        pyautogui.hotkey("ctrl", "shift", "a")
        time.sleep(0.7)
        pyautogui.write("youtube.com/watch", interval=0.01)
        time.sleep(0.5)
        pyautogui.press("enter")
        time.sleep(0.8)
        window = _youtube_window()
        if window is None:
            pyautogui.press("escape")
            return False
    _focus(window)
    clipboard = pyperclip.paste()
    pyperclip.copy(url)
    pyautogui.hotkey("ctrl", "l")  # the address bar of that same tab
    pyautogui.hotkey("ctrl", "v")
    pyautogui.press("enter")
    time.sleep(0.3)
    pyperclip.copy(clipboard)  # give the user their clipboard back
    if you_were_in is not None and you_were_in.title != window.title:
        try:
            you_were_in.activate()
        except Exception:
            pass
    return True


_stopped_on_purpose = False  # set by stop_music, so we don't resume what the user stopped


def pause_for_listening() -> list[tuple[str, str]]:
    """Pause whatever's playing so Jarvis can hear you (music drowns out your voice).
    Returns what was paused, for resume_after_listening()."""
    global _stopped_on_purpose
    _stopped_on_purpose = False
    return [(app, title) for app, title, on in _sessions(pause=True) if on]


def resume_after_listening(paused: list[tuple[str, str]]) -> None:
    """Carry on playing - unless the user stopped the music or asked for something else
    (then the paused song is no longer there, or a new one is already playing)."""
    if not paused or _stopped_on_purpose or any(on for _, _, on in _sessions()):
        return
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Media
    except ImportError:
        return

    async def resume():
        for session in (await Media.request_async()).get_sessions():
            info = await session.try_get_media_properties_async()
            if (_app_name(session.source_app_user_model_id), info.title) in paused:
                await session.try_play_async()

    run_quick(resume)


@beta_tool
def whats_playing() -> str:
    """What music or video is playing on the PC, and in which app."""
    sessions = _sessions()
    playing = [f'"{title}" in {app}' for app, title, on in sessions if on]
    if playing:
        return "Playing: " + "; ".join(playing)
    return "Nothing is playing." + (f" (Paused: {sessions[0][1]} in {sessions[0][0]})" if sessions else "")


@beta_tool
def stop_music() -> str:
    """Pause everything playing on the PC (Chrome, Edge, Spotify, Media Player...)."""
    global _stopped_on_purpose
    _stopped_on_purpose = True
    stopped = [f'"{title}" in {app}' for app, title, on in _sessions(pause=True) if on]
    return "Paused " + "; ".join(stopped) if stopped else "Nothing was playing."


# ---------------------------------------------------------------- your YouTube history
# Read from Chrome's and Edge's own history files on this PC (nothing leaves the computer).

_BROWSER_HISTORY = [r"%LOCALAPPDATA%\Google\Chrome\User Data\Default\History",
                    r"%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\History"]
_history_cache: tuple[float, list[dict]] = (0.0, [])


def _clean_title(title: str) -> str:
    title = re.sub(r"^\(\d+\)\s*", "", title)  # "(317) " = unread notifications count
    return re.sub(r"\s*-\s*YouTube$", "", title).strip()


def history(limit: int = 400) -> list[dict]:
    """YouTube videos watched in Chrome and Edge, most recent first (cached 10 minutes):
    [{"title", "id", "visits", "last"}]."""
    global _history_cache
    if time.time() - _history_cache[0] < 600:
        return _history_cache[1]
    videos: dict[str, dict] = {}
    for path in _BROWSER_HISTORY:
        source = os.path.expandvars(path)
        if not os.path.exists(source):
            continue
        copy = os.path.join(tempfile.gettempdir(), "jarvis_history_copy")
        try:
            shutil.copy2(source, copy)  # the browser keeps the original locked
            with contextlib.closing(sqlite3.connect(copy)) as db:
                rows = db.execute("SELECT title, url, visit_count, last_visit_time FROM urls "
                                  "WHERE url LIKE '%youtube.com/watch%' ORDER BY last_visit_time DESC LIMIT ?",
                                  (limit,)).fetchall()
        except (OSError, sqlite3.Error):
            continue
        for title, url, visits, last in rows:
            found = re.search(r"[?&]v=([\w-]{11})", url)
            title = _clean_title(title or "")
            if not found or not title:
                continue
            video = videos.setdefault(found.group(1), {"title": title, "id": found.group(1), "visits": 0, "last": 0})
            video["visits"] += visits or 1
            video["last"] = max(video["last"], last or 0)
    result = sorted(videos.values(), key=lambda v: v["last"], reverse=True)
    _history_cache = (time.time(), result)
    return result


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _artists_and_song(title: str) -> tuple[list[str], str] | None:
    """"Lithe & Don Toliver - Cannonball (Official...)" -> (["Lithe", "Don Toliver"], "Cannonball")."""
    main = re.sub(r"\(.*?\)|\[.*?\]|\|.*$", "", title).strip()
    if " - " not in main:
        return None
    artists, song = main.split(" - ", 1)
    names = [a.strip(" -") for a in re.split(r"\s*&\s*|,\s*|\s+x\s+|\s+ft\.?\s+|\s+feat\.?\s+", artists) if a.strip(" -")]
    song = re.split(r"\s+ft\.?\s+|\s+feat\.?\s+", song)[0].strip(" -")
    return names, song


def _sounds_like(said: str, name: str) -> float:
    """How closely some words of the request match a name, e.g. "don toliva" vs "Don Toliver"."""
    said_words = re.findall(r"[a-z0-9']+", said.lower())
    n = len(re.findall(r"[a-z0-9']+", name.lower())) or 1
    best = 0.0
    for i in range(len(said_words)):
        for size in (n - 1, n, n + 1):
            if size < 1 or i + size > len(said_words):
                continue
            chunk = "".join(said_words[i:i + size])
            best = max(best, difflib.SequenceMatcher(None, chunk, _squash(name)).ratio())
    return best


def _by_artist(query: str) -> dict | None:
    """If the request names an artist you watch (even misheard: "Don Toliva", "Don't Oliver"),
    pick that artist's song that best matches the rest of the request."""
    songs: dict[str, list[tuple[str, dict]]] = {}
    for video in history():
        parsed = _artists_and_song(video["title"])
        if parsed:
            for artist in parsed[0]:
                if len(artist) > 3:
                    songs.setdefault(artist, []).append((parsed[1], video))
    artist, closeness = max(((a, _sounds_like(query, a)) for a in songs), key=lambda p: p[1], default=(None, 0))
    if not artist or closeness < 0.8:
        return None
    rest = re.sub(r"[^a-z0-9 ]", "", query.lower())
    ranked = sorted(songs[artist], key=lambda sv: _sounds_like(rest, sv[0]), reverse=True)
    best_song, video = ranked[0]
    # One song by them in your history, or one that clearly sounds like what was said
    if len({v["id"] for _, v in ranked}) == 1 or _sounds_like(rest, best_song) >= 0.6:
        return video
    return None


def from_history(query: str) -> dict | None:
    """The watched video that best matches a (possibly misheard) request, if any is close.
    Compares how the words sound-alike on paper: "canon bo don't swallow" ~ "Cannonball Don Toliver"."""
    by_artist = _by_artist(query)
    if by_artist:
        return by_artist
    words = [w for w in re.findall(r"[a-z0-9']+", query.lower()) if len(w) > 2
             and w not in {"play", "search", "song", "the", "by", "for", "me", "please", "put", "on", "since"}]
    if not words:
        return None
    scored = []
    for video in history():
        title = re.sub(r"\(.*?\)|\[.*?\]|official|music|video|lyrics?|audio|ft\.?|feat\.?", " ", video["title"].lower())
        title_words = re.findall(r"[a-z0-9']+", title)
        if not title_words:
            continue
        # each spoken word vs its closest title word, plus the whole thing squashed together
        per_word = sum(max(difflib.SequenceMatcher(None, w, t).ratio() for t in title_words) for w in words) / len(words)
        whole = difflib.SequenceMatcher(None, _squash(" ".join(words)), _squash(title)).ratio()
        scored.append((0.6 * per_word + 0.4 * whole + min(video["visits"], 10) * 0.005, video))
    if not scored:
        return None
    scored.sort(key=lambda pair: pair[0], reverse=True)
    best_score, best = scored[0]
    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    # Only trust a clear match: a wrong song is worse than a fresh search (measured on real
    # history: right names score 0.78+, while "since canon bo don't swallow" scored 0.65 for the
    # wrong song and "what's the weather" 0.64)
    if not (best_score >= 0.70 or (best_score >= 0.62 and best_score - runner_up >= 0.10)):
        return None
    # "something by Drake" must be by Drake - not just any song called "Something"
    named = re.search(r"\bby\s+(.+)$", query.lower())
    parsed = _artists_and_song(best["title"])
    if named and parsed and max((_sounds_like(named.group(1), a) for a in parsed[0]), default=0) < 0.7:
        return None
    return best


def hint_words(count: int = 30) -> list[str]:
    """Artists and songs you watch, to help speech-to-text spell them ("Don Toliver", not "don't swallow")."""
    hints = []
    music = [v for v in history()[:150] if " - " in v["title"]]  # "Artist - Song" titles only
    recent, favourite = music[:15], sorted(music, key=lambda v: v["visits"], reverse=True)[:15]
    artists, songs = [], []
    for video in recent + favourite:
        parsed = _artists_and_song(video["title"])
        if parsed:
            artists += [a for a in parsed[0] if 2 < len(a) < 30]
            songs.append(parsed[1])
    for part in artists + songs:
        if 2 < len(part) < 30 and part not in hints:
            hints.append(part)
    return hints[:count]


@beta_tool
def youtube_history(search: str = "") -> str:
    """Videos and songs the user has watched on YouTube (from Chrome and Edge on this PC).

    Args:
        search: Words to look for; empty for the most recent.
    """
    videos = history()
    if search:
        videos = [v for v in videos if all(w in v["title"].lower() for w in search.lower().split())]
    if not videos:
        return "Nothing in your YouTube history" + (f' matches "{search}".' if search else ".")
    return "\n".join(f'{v["title"]} (watched {v["visits"]}x)' for v in videos[:25])


@beta_tool
def play_song(query: str, device: str = "pc") -> str:
    """Play a song, music video or any YouTube video straight away. Always use this to
    play something - never search YouTube by controlling the screen.

    Args:
        query: What to play, e.g. "Jesus Be The Name Elevation Worship" or "lofi beats".
        device: "pc" (the browser on this computer) or "phone" (the YouTube app on the phone).
    """
    # Something you've watched before beats a fresh search - and copes with misheard words
    known = from_history(query)
    if known:
        video, title = known["id"], known["title"]
    else:
        try:
            found = youtube_top(query)
        except httpx.HTTPError as e:
            return f"Couldn't reach YouTube: {e}"
        if not found:
            return f"Nothing on YouTube matched \"{query}\"."
        video, title = found
    url = f"https://www.youtube.com/watch?v={video}"
    if device.lower().startswith("phone"):
        ok, result = send_to_phone({"type": "open_url", "url": url})
        return f"Playing on the phone: {title}" if ok else result
    _sessions(pause=True)  # stop whatever was playing first
    if not _play_in_existing_tab(url):
        os.startfile(url)  # no YouTube tab yet: the default browser opens one and plays it
    return f"Playing: {title}"


MEDIA_TOOLS = [play_song, whats_playing, stop_music, youtube_history]

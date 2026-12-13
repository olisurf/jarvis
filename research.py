"""Live research for the workspace: "research <topic>".

  1. Planning queries   - Groq writes a few different searches for the topic
  2. Searching the web  - Google search (through Gemini), several searches at once
  3. Reading sources    - downloads the top pages and pulls out their text
  4. Analysing          - Groq (or Gemini) turns it all into findings that cite the sources
  5. Complete           - findings + numbered sources on the HUD, a short summary spoken

Every step shows on the HUD as it happens. If a service is down, the steps it can't do are
skipped and the panel says so - it never just hangs.
"""
import concurrent.futures
import html
import json
import re
import urllib.parse

import httpx

import modes

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Jarvis/1.0"}
MAX_SOURCES = 8
READ_PAGES = 4


def run(topic: str, brain, say) -> str:
    """Research a topic, showing progress on the HUD. Returns the spoken summary."""
    gemini = getattr(brain, "deep", brain) if hasattr(getattr(brain, "deep", brain), "_generate") else None
    fast = getattr(brain, "fast", None)
    who = modes.address()
    panel = {"title": topic, "status": f"ON IT, {who.upper()}.", "queries": [], "stage": 0,
             "pct": 4, "sources": [], "findings": [], "note": "", "read": 0}
    modes.state["overlay"] = "workspace"
    _show(panel)
    say(f"On it, {who}.")

    # 1. a few different searches
    queries = _plan_queries(topic, fast)
    panel.update(queries=queries, stage=1, pct=12)
    _show(panel)

    # 2. search them all at once
    answers, found = [], []
    if gemini is not None and gemini.search_available():
        with concurrent.futures.ThreadPoolExecutor(len(queries)) as pool:
            for done, (answer, links) in enumerate(pool.map(lambda q: _google(gemini, q), queries), 1):
                if answer:
                    answers.append(answer)
                for uri, title in links:
                    if len(found) < MAX_SOURCES and all(title != t for _, t in found):
                        found.append((uri, title))
                panel.update(pct=12 + 33 * done // len(queries),
                             sources=[{"n": i + 1, "title": t, "site": t} for i, (_, t) in enumerate(found)])
                _show(panel)
    if not answers:
        panel["note"] = "Live search is unavailable right now, so this is from what I already know."

    # 3. read the top pages
    panel.update(stage=2, pct=48)
    _show(panel)
    pages = []
    if found:
        with concurrent.futures.ThreadPoolExecutor(READ_PAGES) as pool:
            for i, page in enumerate(pool.map(_read, [u for u, _ in found[:READ_PAGES]])):
                if page:
                    pages.append((i + 1, page["text"]))
                    panel["sources"][i].update(title=page["title"] or found[i][1], site=page["site"],
                                               read=True)
                panel.update(read=len(pages), pct=48 + 27 * (i + 1) // READ_PAGES)
                _show(panel)

    # 4. make sense of it
    panel.update(stage=3, pct=80)
    _show(panel)
    result = _analyse(topic, answers, pages, panel["sources"], fast, gemini)

    # 5. done
    panel.update(stage=4, pct=100, status=f"DONE, {who.upper()}.", findings=result["findings"])
    _show(panel)
    say(result["spoken"])
    return result["spoken"]


def _show(panel: dict) -> None:
    modes._ui("showResearch", panel)


# ---------------------------------------------------------------- the steps

def _plan_queries(topic: str, fast) -> list[str]:
    """Three different angles on the topic (Groq, ~1 s). Falls back to simple variations."""
    fallback = [topic, f"{topic} explained", f"{topic} latest news"]
    if fast is None or not fast.available():
        return fallback
    try:
        reply = fast.client.chat.completions.create(
            model=fast.model, max_completion_tokens=400,
            **({"reasoning_effort": "low"} if "gpt-oss" in fast.model else {}),
            messages=[{"role": "user", "content":
                       f"Write 3 different, specific Google search queries to research: {topic}\n"
                       "Reply with only a JSON list of 3 strings."}])
        found = json.loads(re.search(r"\[.*\]", reply.choices[0].message.content, re.S).group(0))
        queries = [str(q).strip() for q in found if str(q).strip()][:3]
        return queries or fallback
    except Exception as e:
        print(f"  (research: query planning skipped - {type(e).__name__})")
        return fallback


def _google(gemini, query: str) -> tuple[str, list]:
    """One Google search through Gemini: its short answer, and the pages it used."""
    try:
        gemini.deep = False  # quick searches; the thinking happens in the analysis step
        response = gemini.google_search(
            f"Search the web and summarise the key facts, with numbers and dates: {query}")
    except Exception as e:
        print(f"  (research: search failed - {type(e).__name__})")
        return "", []
    if response is None:
        return "", []
    meta = response.candidates[0].grounding_metadata if response.candidates else None
    links = [(c.web.uri, c.web.title or "source") for c in (meta.grounding_chunks or []) if c.web] if meta else []
    return response.text or "", links


def _read(url: str) -> dict | None:
    """Download a page and pull out its readable text."""
    try:
        page = httpx.get(url, headers=UA, timeout=8, follow_redirects=True)
    except httpx.HTTPError:
        return None
    if page.status_code >= 400 or "html" not in page.headers.get("content-type", "html"):
        return None
    body = page.text
    title = re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I)
    body = re.sub(r"(?is)<(script|style|nav|header|footer|svg|form|noscript)[^>]*>.*?</\1>", " ", body)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body))).strip()
    site = urllib.parse.urlparse(str(page.url)).netloc.removeprefix("www.")
    return {"title": html.unescape(title.group(1)).strip()[:90] if title else "",
            "site": site, "text": text[:2500]}


def _analyse(topic: str, answers: list, pages: list, sources: list, fast, gemini) -> dict:
    """Findings (citing sources as [1], [2]...) plus a short spoken summary."""
    material = "\n\n".join(f"Search summary: {a[:1200]}" for a in answers)
    material += "".join(f"\n\nSource [{n}] ({sources[n - 1]['site']}): {text}" for n, text in pages)
    tone = modes.prompt() or "\nTone: calm and clear, like JARVIS. Call the user \"sir\"."
    ask = (f"Research topic: {topic}\n\n{material or '(No live sources were available.)'}\n\n"
           "Using the material above (and your own knowledge where it's missing), reply with only JSON:\n"
           '{"findings": ["4 to 6 short, specific findings, each ending with the source numbers it '
           'came from like [1][3] when it came from a source"], '
           '"spoken": "a 2-3 sentence spoken summary with the bottom line, no source numbers"}'
           + tone)
    for attempt in (_groq_json, _gemini_json):
        result = attempt(ask, fast if attempt is _groq_json else gemini)
        if result:
            return result
    # Nothing could analyse it: show what the searches said
    if answers:
        sentences = re.split(r"(?<=[.!?])\s+", " ".join(answers))
        return {"findings": sentences[:5], "spoken": " ".join(sentences[:2])}
    return {"findings": ["I couldn't reach any of my research tools just now. Try again in a minute."],
            "spoken": f"Sorry, {modes.address()}, my research tools are all busy right now."}


def _groq_json(ask: str, fast) -> dict | None:
    if fast is None or not fast.available():
        return None
    try:
        reply = fast.client.chat.completions.create(
            model=fast.model, max_completion_tokens=2500, messages=[{"role": "user", "content": ask}],
            **({"reasoning_effort": "medium"} if "gpt-oss" in fast.model else {}))
        return _parse(reply.choices[0].message.content)
    except Exception as e:
        print(f"  (research: Groq analysis failed - {type(e).__name__})")
        return None


def _gemini_json(ask: str, gemini) -> dict | None:
    if gemini is None or not gemini.available():
        return None
    from google.genai import types
    try:
        gemini.deep = True
        return _parse(gemini._generate(types.GenerateContentConfig(), contents=ask).text)
    except Exception as e:
        print(f"  (research: Gemini analysis failed - {type(e).__name__})")
        return None


def _parse(text: str | None) -> dict | None:
    try:
        data = json.loads(re.search(r"\{.*\}", text or "", re.S).group(0))
        findings = [str(f).strip() for f in data.get("findings", []) if str(f).strip()]
        spoken = str(data.get("spoken", "")).strip()
        return {"findings": findings[:6], "spoken": spoken} if findings and spoken else None
    except (AttributeError, ValueError, TypeError):
        return None

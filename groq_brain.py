"""Jarvis's fast brain: Groq (free tier). Groq runs open models on special chips, so replies
start almost instantly. It handles quick requests; hard questions go to Gemini (see
hybrid_brain.py). Uses the same tools as the other brains.
"""
import json
import os
import re
import time

import groq
import pyautogui
from anthropic import beta_tool

import thinking

KEEP_TURNS = 4  # conversation turns remembered (kept small: free Groq allows 8,000 tokens a minute)
MAX_STEPS = 8  # max tool uses per request

# Free Groq allows ~8,000 tokens a minute, and the full Jarvis (56 tools + long instructions)
# is ~7,600 per message. So the fast brain gets the everyday tools and a short brief, and
# hands anything bigger to Gemini.
FAST_TOOLS = {
    "get_current_time", "open_thing", "list_folder", "search_files", "media_control",
    "play_song", "whats_playing", "stop_music", "remember", "forget", "phone_control",
    "set_reminder", "phone_status", "send_to_my_phone", "web_search",
}

FAST_PROMPT = """You are JARVIS, a personal AI assistant on the user's Windows 11 PC, like JARVIS
from Iron Man: quick, helpful, a little witty. Call the user "sir". Keep replies short.
Use tools instead of guessing when the answer depends on the computer or current facts
(web_search for news, weather, prices, scores). Only say something is done if a tool did it.
"play/put on/search <song>" means play_song with your best guess at the title, even if misheard.
"remember..." means remember. Never send messages or payments.

You are the FAST half of Jarvis. If a request needs anything you have no tool for (reading or
replying to messages, the screen, typing or clicking, files' contents, coding, the calendar,
sleep, study plans, projects, phone photos or files) or needs careful reasoning, call
hand_to_deep_brain straight away, without saying anything first."""

# Errors that mean "Groq can't answer right now" - the other brain takes over
UNAVAILABLE = (groq.RateLimitError, groq.APIConnectionError, groq.APITimeoutError,
               groq.InternalServerError, groq.AuthenticationError, groq.PermissionDeniedError)


NO_SEARCH = ("Live web search is unavailable right now. Answer from your own knowledge, "
             "and say briefly that you couldn't check the latest information.")


class _HandOff(Exception):
    """The fast brain decided this request is a job for the deep brain."""


@beta_tool
def hand_to_deep_brain() -> str:
    """Pass this request to Jarvis's deep brain, which has every tool and thinks carefully."""
    raise _HandOff


class GroqBrain:
    def __init__(self, tools: list, extra_tools: tuple = (), long_prompt: str = "",
                 search_available=lambda: True) -> None:
        self.client = groq.Groq(api_key=os.getenv("GROQ_API_KEY"), timeout=20, max_retries=0)
        # web_search borrows Gemini's Google search, which is useless while Gemini is down
        self.search_available = search_available
        self.model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        self.name = f"Groq {self.model}"
        self.long_prompt = long_prompt  # swapped for the short FAST_PROMPT
        self.rest_until = 0.0  # after hitting the free limit, leave Groq alone until then
        usable = [t for t in list(tools) + list(extra_tools)
                  if hasattr(t, "to_dict") and t.to_dict()["name"] in FAST_TOOLS]
        usable.append(hand_to_deep_brain)
        self.tools = {t.to_dict()["name"]: t for t in usable}
        self.schemas = [{"type": "function",
                         "function": {"name": d["name"], "description": _short(d["description"]),
                                      "parameters": d["input_schema"]}}
                        for d in (t.to_dict() for t in usable)]
        self.history: list[dict] = []
        self.failed = False  # True when the last request failed because Groq was unavailable
        self.handed_off = False  # True when it passed the last request to the deep brain
        self.tools_used: list[str] = []
        # Set by HybridBrain per request:
        self.allow_handoff = True  # False when the deep brain is down: Groq must answer itself
        self.effort = "low"  # how hard gpt-oss reasons: "low" for speed, "high" for hard questions

    def reset(self) -> None:
        self.history.clear()

    def available(self) -> bool:
        return time.time() >= self.rest_until

    def ask(self, user_input: str, system: str, on_sentence=None) -> str:
        """Answer one request, using tools as needed. Returns the final reply text.
        Sets self.failed when it couldn't (Groq down, or the request needs the deep brain)."""
        self._trim()
        start = len(self.history)
        self.failed, self.handed_off, self.tools_used = False, False, []
        if self.long_prompt:
            system = system.replace(self.long_prompt, FAST_PROMPT)
        if not self.allow_handoff:
            system += ("\n\nThe deep brain is unavailable right now, so hand_to_deep_brain is gone: "
                       "answer yourself as well as you can, and say plainly if something "
                       "needs a tool you don't have.")
        self.history.append({"role": "user", "content": user_input})
        try:
            return self._run(system, on_sentence)
        except _HandOff:
            del self.history[start:]
            self.failed = self.handed_off = True
            print("  (fast brain handing this to the deep brain)")
            return ""
        except UNAVAILABLE as e:
            del self.history[start:]
            self.failed = True
            if isinstance(e, groq.RateLimitError):
                wait = _retry_after(e)
                self.rest_until = time.time() + wait
                print(f"  (Groq free limit reached, resting it for {wait:.0f}s)")
            else:
                print(f"  (Groq unavailable: {type(e).__name__})")
            if self.tools_used:  # the action happened; only the spoken reply couldn't be written
                return "Done, sir."
            return "Sorry, sir, I've hit my free usage limit. Give me a minute and ask again."
        except Exception:
            del self.history[start:]  # keep the conversation valid, then report the error
            raise

    # ------------------------------------------------------------ internals

    def _run(self, system: str, on_sentence) -> str:
        spoken: list[str] = []

        def say(sentence: str) -> None:
            spoken.append(sentence)
            if on_sentence:
                on_sentence(sentence)

        extra = {"reasoning_effort": self.effort} if "gpt-oss" in self.model else {}
        # Without a cap Groq reserves a huge reply size against the free per-minute limit;
        # spoken replies are short (deep ones need room to reason first)
        extra["max_completion_tokens"] = 3000 if self.effort == "high" else 1024
        schemas = [s for s in self.schemas
                   if self.allow_handoff or s["function"]["name"] != "hand_to_deep_brain"]
        for _ in range(MAX_STEPS):
            splitter = thinking.SentenceSplitter(say)
            stream = self.client.chat.completions.create(
                model=self.model, stream=True, tools=schemas,
                messages=[{"role": "system", "content": system}] + self.history, **extra)
            text, calls = "", {}
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    text += delta.content
                    splitter.feed(delta.content)
                for tc in delta.tool_calls or []:  # tool calls can arrive in pieces
                    call = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    call["id"] = tc.id or call["id"]
                    if tc.function:
                        call["name"] += tc.function.name or ""
                        call["args"] += tc.function.arguments or ""
            splitter.flush()
            message = {"role": "assistant", "content": text or None}
            if calls:
                message["tool_calls"] = [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": c["args"] or "{}"}}
                    for c in calls.values()]
            self.history.append(message)
            if text.strip():
                print(f"\nJarvis: {text.strip()}")
            if not calls:
                return " ".join(spoken) if on_sentence and spoken else text.strip()
            for c in calls.values():
                self.history.append({"role": "tool", "tool_call_id": c["id"],
                                     "content": self._call_tool(c["name"], c["args"])})
        return "That took too many steps, so I stopped. Try breaking it into smaller requests."

    def _call_tool(self, name: str, raw_args: str) -> str:
        print(f"  [using {name}]")
        self.tools_used.append(name)
        tool = self.tools.get(name)
        if tool is None:
            return f"Error: no tool called {name}."
        if name == "hand_to_deep_brain":
            self.tools_used.remove(name)  # not an action: the deep brain starts fresh
            raise _HandOff
        if name == "web_search" and not self.search_available():
            return NO_SEARCH  # don't wait on an overloaded Gemini
        try:
            output = tool.call(json.loads(raw_args or "{}"))
        except pyautogui.FailSafeException:
            raise  # emergency stop must stop everything
        except Exception as e:  # tell the model what went wrong so it can adapt
            return NO_SEARCH if name == "web_search" else f"Error: {e}"
        if isinstance(output, str):
            return output
        # Screenshots come back as images, which this brain can't see
        texts = [b["text"] for b in output if b.get("type") == "text"]
        if any(b.get("type") == "image" for b in output):
            texts.append("(A screenshot was taken, but the fast brain can't see images.)")
        return "\n".join(texts) or "(done)"

    def _trim(self) -> None:
        """Forget old turns so requests stay small and fast."""
        turn_starts = [i for i, m in enumerate(self.history) if m["role"] == "user"]
        if len(turn_starts) > KEEP_TURNS:
            del self.history[:turn_starts[-KEEP_TURNS]]


def _retry_after(error: "groq.RateLimitError") -> float:
    """How long Groq asked us to wait (it says so in a header), between 10 s and 2 minutes."""
    try:
        wait = float(error.response.headers.get("retry-after", 60))
    except (AttributeError, TypeError, ValueError):
        wait = 60.0
    return min(max(wait, 10.0), 120.0)


def _short(description: str) -> str:
    """Tool descriptions with the docstring's line breaks and indents squeezed out:
    every character is re-sent with each request, against the per-minute limit."""
    return re.sub(r"\s+", " ", description).strip()

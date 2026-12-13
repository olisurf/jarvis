"""Jarvis's free brain: Google Gemini (free tier), using the same tools as the Claude brain.

Note: on Gemini's free tier, Google may use your conversations to improve its products.
"""
import base64
import os
import time

import httpx
import pyautogui
from anthropic import beta_tool
from google import genai
from google.genai import errors, types

import thinking

KEEP_TURNS = 6  # conversation turns remembered (older ones are forgotten)
MAX_STEPS = 25  # max tool uses per request, so a confused model can't loop forever
SKIP_BUSY_MODEL_FOR = 300  # seconds to avoid a model after it was overloaded
SKIP_EXHAUSTED_MODEL_FOR = 3600  # after a model's daily quota runs out, retry it hourly
DEEP_TIMEOUT_MS = 45_000  # hard questions: time to think before the first word
SEARCH_REST = 600  # after Google search's free quota runs out, skip searching for 10 minutes
FAST_TIMEOUT_MS = 12_000  # quick replies start in a few seconds; longer = overloaded, switch


class GeminiBrain:
    def __init__(self, tools: list) -> None:
        # Fail fast (12 s, no silent retries) so we can switch to a less busy model instead
        self.client = genai.Client(
            api_key=os.getenv("GEMINI_API_KEY"),
            http_options=types.HttpOptions(timeout=FAST_TIMEOUT_MS,
                                           retry_options=types.HttpRetryOptions(attempts=1)),
        )
        # Free models get overloaded or run out of daily quota (each model has its own);
        # when one does, the next in line is used
        backups = os.getenv("GEMINI_BACKUP_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite")
        self.models = [os.getenv("GEMINI_MODEL", "gemini-3.5-flash")]
        self.models += [m.strip() for m in backups.split(",") if m.strip() and m.strip() not in self.models]
        # Hard questions can use a stronger model first (optional; same models otherwise)
        self.deep_model = os.getenv("GEMINI_DEEP_MODEL", "").strip()
        self.deep = False  # set per request: think hard, or answer fast
        self.on_sentence = None  # set per request: called with each sentence as it's written
        self.busy_until: dict[str, float] = {}
        self.search_down_until = 0.0  # Google search has its own quota (see google_search)
        self.name = " / ".join(self.models)
        # Reuse Jarvis's tools. Claude's server-side web search is swapped for a Google one.
        usable = [t for t in tools if hasattr(t, "to_dict")] + [self._make_web_search()]
        self.tools = {t.to_dict()["name"]: t for t in usable}
        self.declarations = [
            types.FunctionDeclaration(name=d["name"], description=d["description"],
                                      parameters_json_schema=d["input_schema"])
            for d in (t.to_dict() for t in usable)
        ]
        self.history: list[types.Content] = []

    def reset(self) -> None:
        self.history.clear()

    def available(self) -> bool:
        """False while every model is marked overloaded or out of quota."""
        return any(self.busy_until.get(m, 0) < time.time() for m in self.models)

    def ask(self, user_input: str, system: str, on_sentence=None) -> str:
        """Answer one request, using tools as needed. Returns the final reply text.
        `on_sentence`, if given, receives each sentence as soon as it's written (for the voice)."""
        self._trim()
        start = len(self.history)
        self.tools_used: list[str] = []
        self.failed = False  # True when Gemini couldn't answer (overloaded / out of quota)
        self.deep = thinking.needs_deep_thinking(user_input)
        self.on_sentence = on_sentence
        self.history.append(types.Content(role="user", parts=[types.Part(text=user_input)]))
        try:
            return self._run(system)
        except errors.ClientError as e:
            del self.history[start:]
            if e.code == 429:
                self.failed = True
                if self.tools_used:  # the actions happened; only the final reply failed
                    return _say(f"Done ({', '.join(self.tools_used)}), but I hit Gemini's free "
                                "usage limit before I could reply properly.")
                return _say("I've hit Gemini's free usage limit. Give it a minute, or try again later.")
            if e.code in (400, 403) and "API key" in str(e):
                return _say("My Gemini API key was rejected. Please check the .env file.")
            print(f"  ({e})")
            return _say(f"Gemini returned an error, code {e.code}.")
        except errors.ServerError:
            del self.history[start:]
            self.failed = True
            return _say("All the free Gemini models are overloaded right now. Try again in a minute.")
        except Exception:
            del self.history[start:]  # keep the conversation valid, then report the error
            raise

    # ------------------------------------------------------------ internals

    def _run(self, system: str) -> str:
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=self.declarations)],
        )
        spoken = []
        for _ in range(MAX_STEPS):
            content = self._stream(config, spoken)
            if content is None:
                return _say("Sorry, I couldn't come up with an answer to that.")
            # Keep the full reply (it carries hidden "thought signatures" Gemini needs)
            self.history.append(content)
            text = " ".join(p.text for p in content.parts or [] if p.text and not p.thought).strip()
            if text:
                print(f"\nJarvis: {text}")
            calls = [p.function_call for p in content.parts or [] if p.function_call]
            if not calls:
                # The whole reply, including any "let me check" said before using tools
                return " ".join(spoken) if self.on_sentence and spoken else text
            results = [self._call_tool(call) for call in calls]
            self.history.append(types.Content(role="user", parts=results))
        return _say("That took too many steps, so I stopped. Try breaking it into smaller requests.")

    def _stream(self, config: types.GenerateContentConfig, spoken: list) -> types.Content | None:
        """One step of the reply, streamed: each finished sentence goes to the voice at once,
        so Jarvis starts talking while Gemini is still writing the rest."""
        def say(sentence: str) -> None:
            spoken.append(sentence)
            if self.on_sentence:
                self.on_sentence(sentence)

        splitter = thinking.SentenceSplitter(say)
        chunks = self._with_backup_models(
            lambda model, tuned: _started(self.client.models.generate_content_stream(
                model=model, contents=self.history, config=tuned)),
            config)
        parts: list[types.Part] = []
        for chunk in chunks:
            if not chunk.candidates or not chunk.candidates[0].content:
                continue
            for part in chunk.candidates[0].content.parts or []:
                parts.append(part)
                if part.text and not part.thought:
                    splitter.feed(part.text)
        splitter.flush()
        return types.Content(role="model", parts=parts) if parts else None

    def _generate(self, config: types.GenerateContentConfig, contents=None):
        """One whole (not streamed) reply - used by the web search tool."""
        return self._with_backup_models(
            lambda model, tuned: self.client.models.generate_content(
                model=model, contents=contents or self.history, config=tuned),
            config)

    def _tuned(self, config: types.GenerateContentConfig, model: str) -> types.GenerateContentConfig:
        """Fast requests think a little ("low" measured ~0.65 s vs ~0.8 s on 3.5);
        hard questions think properly ("high"). The older 3.1 model keeps its default."""
        update = {}
        if self.deep:  # deep thought can take a while before the first word
            update["http_options"] = types.HttpOptions(
                timeout=DEEP_TIMEOUT_MS, retry_options=types.HttpRetryOptions(attempts=1))
        if model.startswith("gemini-3.5") or model == self.deep_model:
            update["thinking_config"] = types.ThinkingConfig(thinking_level="high" if self.deep else "low")
        return config.model_copy(update=update) if update else config

    def _with_backup_models(self, request, config: types.GenerateContentConfig):
        """Ask the first model that isn't overloaded; move down the list if one fails."""
        models = self.models
        if self.deep and self.deep_model:
            models = [self.deep_model] + [m for m in models if m != self.deep_model]
        available = [m for m in models if self.busy_until.get(m, 0) < time.time()]
        out_of_quota = None
        for model in available or models:
            try:
                return request(model, self._tuned(config, model))
            except errors.ClientError as e:
                if e.code != 429:
                    raise
                # Out of free quota: per-minute limits clear quickly, daily ones take hours
                daily = "PerDay" in str(e)
                print(f"  ({model} used up its free {'daily' if daily else 'per-minute'} "
                      "limit, switching model...)")
                self.busy_until[model] = time.time() + (SKIP_EXHAUSTED_MODEL_FOR if daily else 60)
                out_of_quota = e
            except (errors.ServerError, httpx.TimeoutException) as e:
                if isinstance(e, errors.ServerError) and e.code not in (500, 503, 504):
                    raise
                print(f"  ({model} is busy, switching model...)")
                self.busy_until[model] = time.time() + SKIP_BUSY_MODEL_FOR
        if out_of_quota:
            raise out_of_quota  # every model is out of quota
        raise errors.ServerError(503, {"error": {"message": "all Gemini models are busy"}})

    def _call_tool(self, call: types.FunctionCall) -> types.Part:
        print(f"  [using {call.name}]")
        self.tools_used.append(call.name)
        tool = self.tools.get(call.name)
        if tool is None:
            output = f"Error: no tool called {call.name}."
        else:
            try:
                output = tool.call(dict(call.args or {}))
            except pyautogui.FailSafeException:
                raise  # emergency stop must stop everything
            except Exception as e:  # tell Gemini what went wrong so it can adapt
                output = f"Error: {e}"
        # Tools return text, or (for screenshots) a list of text + image blocks
        texts, images = [], []
        if isinstance(output, str):
            texts.append(output)
        else:
            for block in output:
                if block["type"] == "text":
                    texts.append(block["text"])
                elif block["type"] == "image":
                    images.append(types.FunctionResponsePart(inline_data=types.FunctionResponseBlob(
                        mime_type=block["source"]["media_type"],
                        data=base64.b64decode(block["source"]["data"]))))
        return types.Part(function_response=types.FunctionResponse(
            id=call.id, name=call.name,
            response={"result": "\n".join(texts) or "(done)"},
            parts=images or None,
        ))

    def _make_web_search(self):
        brain = self

        @beta_tool
        def web_search(query: str) -> str:
            """Search the web for current information: news, weather, prices, scores, facts.

            Args:
                query: What to search for.
            """
            response = brain.google_search(
                f"Search the web and answer concisely with the key facts: {query}")
            if response is None:
                return ("Live web search is unavailable right now. Answer from your own knowledge, "
                        "and say briefly that you couldn't check the latest information.")
            return response.text or "No results found."

        return web_search

    def search_available(self) -> bool:
        return self.available() and time.time() >= self.search_down_until

    def google_search(self, prompt: str):
        """A Google-grounded answer (with its sources), or None if search is unavailable.
        Search has its own, smaller free quota: running out of it must not stop Gemini
        answering normally, so it's tracked separately and never marks models as busy."""
        if not self.search_available():
            return None
        config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())])
        for model in [m for m in self.models if self.busy_until.get(m, 0) < time.time()]:
            try:
                return self.client.models.generate_content(
                    model=model, contents=prompt, config=self._tuned(config, model))
            except errors.ClientError as e:
                if e.code != 429:
                    raise
            except (errors.ServerError, httpx.TimeoutException):
                pass
        self.search_down_until = time.time() + SEARCH_REST
        print(f"  (Google search quota used up - skipping searches for {SEARCH_REST // 60} minutes)")
        return None

    def _trim(self) -> None:
        """Forget old turns so requests stay small and fast."""
        turn_starts = [i for i, c in enumerate(self.history)
                       if c.role == "user" and c.parts and c.parts[0].text]
        if len(turn_starts) > KEEP_TURNS:
            del self.history[:turn_starts[-KEEP_TURNS]]


def _started(stream):
    """Pull the first chunk now, so an overloaded or out-of-quota model fails here (and the
    next model is tried) instead of halfway through the reply."""
    stream = iter(stream)
    first = next(stream, None)

    def chunks():
        if first is not None:
            yield first
        yield from stream
    return chunks()


def _say(text: str) -> str:
    """Print a message from Jarvis and return it (so voice mode can speak it too)."""
    print(f"\nJarvis: {text}")
    return text

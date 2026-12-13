"""How hard Jarvis should think, answers that need no AI at all, and splitting a reply
into sentences so the voice can start speaking before the whole answer is written."""
import datetime
import re

# ---------------------------------------------------------------- fast or deep?

# Words that mean "this needs real thought", not a quick command
DEEP_WORDS = (
    "think", "why", "explain", "compare", "difference", "versus", " vs ", "should i",
    "should we", "decide", "advice", "advise", "plan ", "strategy", "analy", "research",
    "pros and cons", "what if", "how does", "how do", "how would", "how can i", "best way",
    "recommend", "opinion", "evaluate", "solve", "calculate", "prove", "debug", "deep",
)


def needs_deep_thinking(request: str) -> bool:
    """Quick commands ("open Spotify", "play Burna Boy") stay fast; questions that need
    reasoning ("why…", "compare…", "help me decide…", "think hard about…") get deep thought."""
    text = f" {request.lower()} "
    if any(word in text for word in DEEP_WORDS):
        return True
    return len(request.split()) > 25  # long, detailed requests are rarely simple commands


EYES_WORDS = ("screen", "screenshot", "click", "scroll", "this page", "this window",
              "what do you see", "look at", "on my laptop", "type ")


def needs_eyes(request: str) -> bool:
    """Requests that need to see the screen go to a brain that can read screenshots."""
    text = f" {request.lower()} "
    return any(word in text for word in EYES_WORDS)


# ---------------------------------------------------------------- instant answers

# Only plain questions, ending right there: "what time is it in London" or "what's the date
# of the exam" must go to the brain. ("watch"/"wat" = how speech-to-text hears "what's".)
_WHAT = r"(what'?s|what is|whats|watch|wat|tell me|give me)"
_TIME = re.compile(rf"^(hey )?({_WHAT} (the )?time|(what )?time is it)( now| right now| please)?$")
_DATE = re.compile(rf"^(hey )?({_WHAT} (the |today'?s )?date|what day is (it|today))( today)?( please)?$")


def quick_answer(request: str) -> str | None:
    """Things the computer already knows answer instantly, with no AI call.
    Only short, plain questions - anything more goes to the brain."""
    text = re.sub(r"[^a-z' ]", " ", request.lower().replace("jarvis", ""))
    text = re.sub(r"\s+", " ", text).strip()
    now = datetime.datetime.now()
    if _TIME.match(text):
        return f"It's {now.strftime('%I:%M %p').lstrip('0')}."
    if _DATE.match(text):
        return f"It's {now.strftime('%A, %d %B %Y').replace(' 0', ' ')}."
    return None


# ---------------------------------------------------------------- speaking while writing

_SENTENCE_END = re.compile(r"[.!?:](?=\s)|\n")


class SentenceSplitter:
    """Collects streamed text and hands out whole sentences as soon as each one is complete."""

    def __init__(self, on_sentence) -> None:
        self.on_sentence = on_sentence
        self.buffer = ""

    def feed(self, text: str) -> None:
        self.buffer += text
        while True:
            # Skip tiny fragments ("Mr.", "1.") so the voice doesn't stutter
            match = next((m for m in _SENTENCE_END.finditer(self.buffer) if m.end() >= 12), None)
            if not match:
                return
            sentence, self.buffer = self.buffer[:match.end()], self.buffer[match.end():]
            if sentence.strip():
                self.on_sentence(sentence.strip())

    def flush(self) -> None:
        if self.buffer.strip():
            self.on_sentence(self.buffer.strip())
        self.buffer = ""

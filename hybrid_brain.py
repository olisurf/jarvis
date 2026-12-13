"""Two brains working as one: Groq answers quick requests almost instantly, Gemini takes
the hard questions (and anything that needs to see the screen). If one is down or out of
free quota, the other answers instead - so Jarvis keeps working when Gemini is overloaded.
"""
import time

import thinking

KEEP_RECENT = 6  # exchanges shared between the two brains
MAX_WAIT = 20  # seconds worth waiting for Groq's per-minute limit when Gemini is down too


class HybridBrain:
    def __init__(self, fast, deep) -> None:
        self.fast, self.deep = fast, deep
        self.name = f"{fast.name} (fast) + {deep.name} (deep)"
        # Each brain remembers its own turns; this tells it what the OTHER one discussed
        self.recent: list[tuple] = []  # (brain, what the user said, what Jarvis replied)

    def reset(self) -> None:
        self.fast.reset()
        self.deep.reset()
        self.recent.clear()

    def ask(self, user_input: str, system: str, on_sentence=None) -> str:
        hard = thinking.needs_deep_thinking(user_input) or thinking.needs_eyes(user_input)
        fast_ok = self.fast.available()  # False while resting after its free limit
        deep_ok = self.deep.available()  # False while every Gemini model is overloaded

        # (Both resting? The else branch asks Groq as the last resort, which waits out its break.)
        if (hard or not fast_ok) and deep_ok:
            brain, reply = self.deep, self.deep.ask(user_input, system + self._context(self.deep),
                                                    on_sentence)
            # Gemini failed before doing anything: Groq answers, thinking hard if needed
            if self.deep.failed and not self.deep.tools_used and self._fast_soon():
                print(f"  (passing to {self.fast.name})")
                brain, reply = self.fast, self._ask_fast(user_input, system, on_sentence,
                                                         last_resort=True, hard=hard)
        else:
            brain, reply = self.fast, self._ask_fast(user_input, system, on_sentence,
                                                     last_resort=not deep_ok, hard=hard)
            handed_off = self.fast.handed_off
            if handed_off or (self.fast.failed and not self.fast.tools_used):
                done = self.fast.tools_used
                note = (f"\n\n(Your fast half already did this for this request: "
                        f"{', '.join(done)}. Don't repeat those actions.)") if done else ""
                if self.deep.available():
                    print(f"  (passing to {self.deep.name})")
                    brain = self.deep
                    reply = self.deep.ask(user_input, system + self._context(self.deep) + note,
                                          on_sentence)
                    deep_failed = self.deep.failed and not self.deep.tools_used
                else:
                    deep_failed = True  # Gemini went down meanwhile (e.g. during a search)
                # Gemini can't take it after all: Groq answers itself rather than give up
                if deep_failed and handed_off and self._fast_soon():
                    print("  (deep brain unavailable, fast brain answering itself)")
                    brain = self.fast
                    reply = self._ask_fast(user_input, system + note, on_sentence,
                                           last_resort=True, hard=True)

        self.recent = (self.recent + [(brain, user_input, reply)])[-KEEP_RECENT:]
        return reply

    def _ask_fast(self, user_input: str, system: str, on_sentence, last_resort: bool,
                  hard: bool) -> str:
        """Groq: normally quick and allowed to pass hard jobs on. As the last resort
        (Gemini down) it can't pass anything on, and reasons hard on hard questions."""
        self.fast.allow_handoff = not last_resort
        self.fast.effort = "high" if hard else "low"
        if last_resort:
            self._wait_for_fast(on_sentence)
        reply = self.fast.ask(user_input, system + self._context(self.fast), on_sentence)
        # Hit the per-minute limit mid-request with nobody else to ask: wait it out once
        if last_resort and self.fast.failed and not self.fast.tools_used and not self.fast.handed_off:
            if self._wait_for_fast(on_sentence):
                reply = self.fast.ask(user_input, system + self._context(self.fast), on_sentence)
        return reply

    def _fast_soon(self) -> bool:
        """Groq is free now, or will be within a short wait."""
        return self.fast.rest_until - time.time() <= MAX_WAIT

    def _wait_for_fast(self, on_sentence) -> bool:
        """Groq's free limit resets every minute. If it's only a short wait, say so and wait,
        rather than fail. Returns True if Groq is ready now."""
        wait = self.fast.rest_until - time.time()
        if wait <= 0:
            return True
        if wait > MAX_WAIT:
            return False
        if on_sentence:
            on_sentence("One moment, sir.")
        print(f"  (waiting {wait:.0f}s for Groq's free limit to reset)")
        time.sleep(wait)
        return True

    def _context(self, brain) -> str:
        """The recent exchanges this brain didn't handle itself, so a follow-up like
        "why did that fail?" still makes sense after the other brain answered."""
        missed = [(u, r) for b, u, r in self.recent if b is not brain]
        if not missed:
            return ""
        lines = "\n".join(f"User: {u}\nJarvis: {r}" for u, r in missed)
        return f"\n\nEarlier in this conversation (answered by your other half):\n{lines}"

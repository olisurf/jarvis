r"""Checks Jarvis's speakers, microphone and wake word, and tunes MIC_GAIN.

Run it with:  .venv\Scripts\python mic_test.py
"""
import os
import queue
import re
import sys
import time

import numpy as np
import sounddevice as sd
from dotenv import load_dotenv
from openwakeword.model import Model as WakeWordModel

sys.stdout.reconfigure(encoding="utf-8")
ENV_FILE = os.path.join(os.path.dirname(__file__), ".env")
load_dotenv(ENV_FILE, override=True)

import voice  # noqa: E402  (after load_dotenv so it sees the .env settings)

GAINS = [1, 4, 10, 25]  # try the wake word at several boost levels side by side
SECONDS = 20


def main() -> None:
    print(f"Microphone: {sd.query_devices(kind='input')['name']}")
    print(f"Speakers:   {sd.query_devices(kind='output')['name']}\n")

    print("1) Speaker test - you should hear Jarvis speak...")
    voice.Voice.say(_FakeVoice(), "Speaker test. If you can hear me, the voice is working.")
    heard = input("   Did you hear it? (y/n) ").strip().lower()
    if heard not in ("y", "yes"):
        print("   → Check your volume and that 'Speaker (Realtek)' is the output device\n"
              "     (click the speaker icon on the taskbar).")

    print(f"\n2) Microphone test - for the next {SECONDS} seconds, say \"Hey Jarvis\" a few times")
    print("   at normal volume, from where you normally sit.\n")
    input("   Press Enter to start...")

    frames: queue.Queue = queue.Queue()
    models = {g: WakeWordModel(wakeword_models=["hey_jarvis"], inference_framework="onnx")
              for g in GAINS}
    best_score = {g: 0.0 for g in GAINS}
    levels = []

    def on_audio(data, *_):
        frames.put(data[:, 0].copy())

    with sd.InputStream(samplerate=voice.RATE, channels=1, dtype="int16",
                        blocksize=voice.FRAME, callback=on_audio):
        end = time.time() + SECONDS
        while time.time() < end:
            frame = frames.get()
            level = voice._loudness(frame)
            levels.append(level)
            for g in GAINS:
                score = models[g].predict(voice.boost(frame, g))["hey_jarvis"]
                best_score[g] = max(best_score[g], score)
            bar = "█" * min(40, int(level / 25))
            print(f"\r   level {level:6.0f} {bar:<40}  wake {max(best_score.values()):.2f}  "
                  f"{int(end - time.time()):2d}s ", end="", flush=True)

    levels = np.array(levels)
    background = float(np.percentile(levels, 20))
    speaking = float(np.percentile(levels, 97))
    print(f"\n\n   Background noise level: {background:.0f}")
    print(f"   Your speaking level:    {speaking:.0f}   (good is roughly 1500-5000)")
    print("   Best \"Hey Jarvis\" score at each boost:")
    for g in GAINS:
        mark = "✓" if best_score[g] > voice.WAKE_THRESHOLD else " "
        print(f"     {mark} MIC_GAIN={g:<3} score {best_score[g]:.2f}")

    if speaking < 30:
        print("\n   ✗ The mic is picking up almost nothing. Check:")
        print("     - Settings → Privacy & security → Microphone → allow desktop apps")
        print("     - Settings → System → Sound → Input: pick the right mic, raise its volume")
        print("     - Any mic mute key/light on the laptop keyboard")
        return

    # Aim for a speaking level around 3000, and prefer a gain that woke up in the test
    suggested = max(1, min(40, round(3000 / speaking)))
    working = [g for g in GAINS if best_score[g] > voice.WAKE_THRESHOLD]
    if working and not any(abs(g - suggested) < suggested * 0.5 for g in working):
        suggested = min(working, key=lambda g: abs(g - suggested))
    if not working:
        print("\n   ⚠  The wake word never triggered. Try again speaking a little louder/closer,")
        print("     or lower WAKE_THRESHOLD in .env (e.g. 0.3).")

    print(f"\n   Suggested setting: MIC_GAIN={suggested}")
    if input("   Save it to .env? (y/n) ").strip().lower() in ("y", "yes"):
        _save_setting("MIC_GAIN", str(suggested))
        print("   Saved. Now run:  .venv\\Scripts\\python jarvis.py --voice")


def _save_setting(key: str, value: str) -> None:
    with open(ENV_FILE, encoding="utf-8") as f:
        text = f.read()
    if re.search(rf"^{key}=.*$", text, flags=re.M):
        text = re.sub(rf"^{key}=.*$", f"{key}={value}", text, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\n\n# Microphone boost (set by mic_test.py)\n{key}={value}\n"
    with open(ENV_FILE, "w", encoding="utf-8") as f:
        f.write(text)


class _FakeVoice:
    """Lets us call Voice.say without loading the speech-recognition model."""
    def _clear_mic(self) -> None:
        pass


if __name__ == "__main__":
    main()

"""Jarvis - Phase 3: wake word, speech-to-text and a speaking voice.

The wake word always runs offline on this PC. What you say AFTER "Hey Jarvis" is turned
into text by Groq's Whisper (STT_ENGINE=groq, the default when GROQ_API_KEY is set - much
better with a Ghanaian accent), so that one recording is sent to Groq. With STT_ENGINE=local,
or when Groq is down or rate-limited, it's done offline here and audio never leaves the PC.
"""
import asyncio
import os
import queue
import re
import subprocess
import threading
import time

import edge_tts
import miniaudio
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel
from openwakeword.model import Model as WakeWordModel
from piper import PiperVoice

RATE = 16_000        # microphone sample rate the models expect
FRAME = 1280         # 80 ms chunks, the size the wake-word model wants
VOICE = os.getenv("JARVIS_VOICE", "en-GB-RyanNeural")  # online (Edge) voice
PIPER_VOICE = os.path.join(os.path.dirname(__file__), "voices", "en_GB-alan-medium.onnx")
WAKE_THRESHOLD = float(os.getenv("WAKE_THRESHOLD", "0.5"))
# Boosts a quiet microphone. Run mic_test.py to find the right value for your mic.
MIC_GAIN = float(os.getenv("MIC_GAIN", "1"))
# Seconds of quiet that mean "finished talking". 1.1 cut him off mid-thought; this HP mic
# also drops to pure zeros between words, so pauses look like silence straight away.
END_SILENCE = float(os.getenv("END_SILENCE", "1.1"))

YES_WORDS = {"yes", "yeah", "yep", "yup", "sure", "okay", "ok", "allow", "proceed",
             "affirmative", "correct", "confirm", "absolutely", "please"}
UNCLEAR = "<unclear>"  # listen(): someone spoke, but it wasn't words Whisper could trust

YES_PHRASES = ("go ahead", "do it", "of course", "send it", "go on", "carry on", "fire away")
# "No" always wins, so "no, stop" or "don't do it" can never be heard as a yes
NO_WORDS = {"no", "nope", "nah", "stop", "cancel", "deny", "don't", "dont", "wait", "never",
            "negative", "abort", "hold"}


# What Whisper should expect to hear, written like normal speech (Whisper reads it as "the
# text that came just before"). Jarvis's commands, so it writes "devil mode" rather than
# "the phone mode", plus Ghanaian names, places and words. Keep it short and label-free:
# a long list with headings made Groq's model write the hint itself into the transcript.
COMMAND_HINT = (" Devil mode, back to normal, let's get to work, workspace, research, change the"
                " background, Nebula, show the commands, shut down. Find me songs with party vibes,"
                " some Afrobeats.")
GHANA_HINT = (" Kofi, Kwame, Ama, Akosua, Yaw, Kwabena, Efua, Nana, Abena, Kojo. Accra, Legon,"
              " Kumasi, Tema, Madina, East Legon. Cedis, MoMo, chale, trotro.")

STT_ENGINE = os.getenv("STT_ENGINE", "groq" if os.getenv("GROQ_API_KEY") else "local").lower()
GROQ_STT_MODEL = os.getenv("GROQ_STT_MODEL", "whisper-large-v3")  # beat -turbo on his samples
GROQ_STT_TIMEOUT = 5.0   # seconds; after that, transcribe offline instead
GROQ_STT_REST = 60.0     # after a rate limit / outage, stay offline this long (if Groq gives no time)

_stt = None              # the offline Whisper model, loaded once
_stt_lock = threading.Lock()  # one transcription at a time (PC voice and phone share the model)
_groq = None
_groq_rest_until = 0.0


def _name_hints() -> str:
    """Names Jarvis knows (chats, memory), so Whisper writes "Kofi" rather than "coffee"."""
    import memory
    import messaging
    names = memory.names() + [c["title"] for c in list(messaging.conversations.values())[-30:]]
    names = [n for n in dict.fromkeys(names) if len(n) < 30][:30]
    try:
        import media
        music = media.hint_words(25)  # artists and songs from your YouTube history
    except Exception:
        music = []
    return ((f" {', '.join(names)}." if names else "")
            + (f" {', '.join(music)}." if music else ""))


def _hint() -> str:
    # Whisper only uses the last ~220 tokens of a prompt; keep the fixed part first
    try:
        extra = _name_hints()
    except Exception:
        extra = ""
    return ("Hey Jarvis." + COMMAND_HINT + GHANA_HINT + extra)[:850]


def _trusted(segments) -> str:
    """Keep only what Whisper is fairly sure of: music and noise come out as low-confidence,
    repetitive or emoji-filled text ("Lea of Hannon Ball 🔥📨", "dip dip dip dip")."""
    kept = [s["text"] for s in segments
            if s["no_speech_prob"] < 0.6 and s["avg_logprob"] > -1.0 and s["compression_ratio"] < 2.4]
    text = " ".join(t.strip() for t in kept).strip()
    letters = sum(c.isascii() and (c.isalnum() or c in " .,'?!-") for c in text)
    return text if text and letters / len(text) > 0.85 else ""


def _wav_bytes(audio: np.ndarray) -> bytes:
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(audio.astype(np.int16).tobytes())
    return buf.getvalue()


def _groq_transcribe(audio: np.ndarray) -> str | None:
    """Groq's Whisper large-v3 (~0.5 s). None = couldn't (offline, rate-limited, error)."""
    global _groq, _groq_rest_until
    if STT_ENGINE != "groq" or time.time() < _groq_rest_until or not os.getenv("GROQ_API_KEY"):
        return None
    try:
        import groq
        if _groq is None:
            _groq = groq.Groq(timeout=GROQ_STT_TIMEOUT, max_retries=0)
        reply = _groq.audio.transcriptions.create(
            file=("speech.wav", _wav_bytes(audio)), model=GROQ_STT_MODEL, language="en",
            prompt=_hint(), response_format="verbose_json", temperature=0)
    except Exception as e:
        wait = GROQ_STT_REST
        try:  # a rate limit says how long to wait
            wait = float(e.response.headers.get("retry-after", wait))
        except Exception:
            pass
        _groq_rest_until = time.time() + min(max(wait, 5), 3600)
        print(f"  (speech: Groq unavailable - {type(e).__name__}; using offline Whisper for a while)")
        return None
    segments = getattr(reply, "segments", None) or (reply.model_extra or {}).get("segments") or []
    return _trusted(segments)


def _local_model():
    global _stt
    if _stt is None:
        _stt = WhisperModel(os.getenv("WHISPER_MODEL", "base.en"), device="cpu", compute_type="int8")
    return _stt


def _local_transcribe(audio: np.ndarray) -> str:
    segments, _ = _local_model().transcribe(audio.astype(np.float32) / 32768, beam_size=1,
                                            vad_filter=True, initial_prompt=_hint())
    return _trusted([{"text": s.text, "no_speech_prob": s.no_speech_prob,
                      "avg_logprob": s.avg_logprob, "compression_ratio": s.compression_ratio}
                     for s in segments])


def transcribe(audio: np.ndarray) -> str:
    """16 kHz int16 speech -> text. Groq's Whisper large-v3 when available (far better with his
    Ghanaian accent: "Afrobeats" instead of "a few bits"), otherwise offline faster-whisper.
    Used by the PC's voice and by the phone app (remote.py), which sends its recordings here."""
    if not np.abs(audio).max() > 50:  # pure silence (this HP mic sends zeros when quiet)
        return ""
    with _stt_lock:
        text = _groq_transcribe(audio)
        return text if text is not None else _local_transcribe(audio)


SAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice_samples")
KEEP_SAMPLES = 30


def _keep_sample(audio: np.ndarray, text: str) -> None:
    """Save this request (audio + what Whisper heard) so speech-to-text changes can be tested
    on the user's real voice. Only on this PC, only the last 30."""
    import wave
    try:
        os.makedirs(SAMPLES, exist_ok=True)
        name = os.path.join(SAMPLES, time.strftime("%Y%m%d-%H%M%S"))
        with wave.open(name + ".wav", "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(RATE)
            f.writeframes(audio.astype(np.int16).tobytes())
        with open(name + ".txt", "w", encoding="utf-8") as f:
            f.write(text)
        for old in sorted(os.listdir(SAMPLES))[:-2 * KEEP_SAMPLES]:
            os.remove(os.path.join(SAMPLES, old))
    except OSError:
        pass


class Voice:
    def __init__(self) -> None:
        print("Loading voice models...")
        self.wake = WakeWordModel(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        _local_model()  # load offline Whisper now (the backup), not on first use
        self.frames: queue.Queue = queue.Queue()
        self.mic = sd.InputStream(samplerate=RATE, channels=1, dtype="int16",
                                  blocksize=FRAME, callback=self._on_audio)
        self.mic.start()
        self.noise_floor = 50.0  # adapts to the room while waiting for the wake word
        # JARVIS_TTS=piper (fast, offline - default) or edge (online, more natural, slower)
        self.piper = None
        if os.getenv("JARVIS_TTS", "piper") == "piper" and os.path.exists(PIPER_VOICE):
            self.piper = PiperVoice.load(PIPER_VOICE)

    def _on_audio(self, data, _frames, _time, _status) -> None:
        self.frames.put(boost(data[:, 0]))

    def _clear_mic(self) -> None:
        """Throw away audio captured while Jarvis was talking or thinking."""
        while not self.frames.empty():
            self.frames.get_nowait()

    # ------------------------------------------------------------ listening

    def wait_for_wake_word(self, while_waiting=None) -> None:
        """Block until "Hey Jarvis". `while_waiting` is called regularly (e.g. to make announcements)."""
        self._clear_mic()
        self.wake.reset()
        silent_frames = 0
        while True:
            if while_waiting and while_waiting():
                self._clear_mic()  # it spoke, so skip audio that included Jarvis's own voice
                self.wake.reset()
            frame = self.frames.get()
            self.noise_floor = 0.95 * self.noise_floor + 0.05 * _loudness(frame)
            # A real mic always hears a little room noise; pure zeros means it's muted
            silent_frames = silent_frames + 1 if np.abs(frame).max() < 5 else 0
            # ~4 seconds of digital silence; say so at most once a minute, not every time
            if silent_frames == 50 and time.time() - getattr(self, "_warned_mute", 0) > 60:
                self._warned_mute = time.time()
                # This HP's mic sends zeros whenever the room is quiet, so this is only a hint
                print("  (mic is quiet - if Jarvis doesn't wake when you talk, press F8 to unmute)")
            score = self.wake.predict(frame)["hey_jarvis"]
            if os.getenv("JARVIS_MIC_DEBUG"):  # every ~4 s: loudest sound + best wake score
                self._dbg = getattr(self, "_dbg", [0, 0, 0.0])
                self._dbg = [self._dbg[0] + 1, max(self._dbg[1], int(np.abs(frame).max())),
                             max(self._dbg[2], float(score))]
                if self._dbg[0] >= 50:
                    print(f"  (mic: loudest {self._dbg[1]}, best wake score {self._dbg[2]:.2f})", flush=True)
                    self._dbg = [0, 0, 0.0]
            if score > WAKE_THRESHOLD:
                return

    def listen(self, wait_for_speech: float = 6.0, max_length: float = 20.0) -> str:
        """Record until the user stops talking, then return what they said ("" if nothing)."""
        self._clear_mic()
        _beep()
        # "Speech" = clearly louder than the room's background noise
        speech_level = max(self.noise_floor * 3, 150)
        recorded, heard_speech, quiet_frames = [], False, 0
        frames_per_second = RATE / FRAME
        for i in range(int(max_length * frames_per_second)):
            frame = self.frames.get()
            recorded.append(frame)
            if _loudness(frame) > speech_level:
                heard_speech, quiet_frames = True, 0
            else:
                quiet_frames += 1
            if not heard_speech and i > wait_for_speech * frames_per_second:
                return ""  # nobody spoke
            if heard_speech and quiet_frames > END_SILENCE * frames_per_second:
                break  # a short silence after speaking = done (long enough for a mid-sentence pause)
        if not heard_speech:
            return ""
        audio = np.concatenate(recorded)
        text = transcribe(audio)
        _keep_sample(audio, text)
        return text or UNCLEAR

    def confirm(self, question: str, spoken: str) -> bool:
        """Ask a yes/no question out loud (used for risky actions in voice mode)."""
        print(f"\n  ⚠  {question}")
        self.say(f"{spoken}. Say go ahead, or stop.")
        for attempt in range(2):  # one retry if it didn't catch a clear answer
            answer = self.listen(wait_for_speech=6.0, max_length=6.0).lower()
            print(f"  You said: {answer or '(nothing)'}")
            words = set(re.findall(r"[a-z']+", answer))
            if words & NO_WORDS:
                self.say("Understood, I won't.")
                return False
            if words & YES_WORDS or any(p in answer for p in YES_PHRASES):
                self.say("On it.")
                return True
            if attempt == 0:
                self.say("Sorry, was that go ahead, or stop?")
        self.say("I didn't catch that, so I won't.")
        return False

    # ------------------------------------------------------------ speaking

    def say(self, text: str) -> None:
        text = _clean_for_speech(text)
        if not text:
            return
        piper = getattr(self, "piper", None)
        try:
            if piper:
                _say_offline(piper, text)
            else:
                _say_online(text)
        except Exception:
            _windows_voice(text)  # last resort: the built-in Windows voice
        self._clear_mic()  # don't let Jarvis hear itself


# ---------------------------------------------------------------- helpers

def _say_offline(piper: "PiperVoice", text: str) -> None:
    """Piper voice: runs on this PC, starts talking in well under a second."""
    with sd.OutputStream(samplerate=piper.config.sample_rate, channels=1, dtype="int16") as out:
        for chunk in piper.synthesize(text):  # one sentence at a time, so speech starts early
            out.write(chunk.audio_int16_array)


def _say_online(text: str) -> None:
    """Microsoft Edge voice: very natural, but needs internet and takes ~2 s to start."""
    mp3 = asyncio.run(_edge_tts(text))
    pcm = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16,
                           nchannels=1, sample_rate=24_000)
    sd.play(np.frombuffer(pcm.samples, dtype=np.int16), 24_000)
    sd.wait()


async def _edge_tts(text: str) -> bytes:
    audio = b""
    async for chunk in edge_tts.Communicate(text, VOICE).stream():
        if chunk["type"] == "audio":
            audio += chunk["data"]
    return audio


def _windows_voice(text: str) -> None:
    safe = text.replace("'", "''")
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Speech; "
                    f"(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('{safe}')"],
                   creationflags=subprocess.CREATE_NO_WINDOW)


def boost(frame: np.ndarray, gain: float = MIC_GAIN) -> np.ndarray:
    """Turn up a quiet microphone (without distorting past the max volume)."""
    if gain == 1:
        return frame.copy()
    return np.clip(frame.astype(np.float32) * gain, -32768, 32767).astype(np.int16)


def _loudness(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))


def _beep() -> None:
    t = np.linspace(0, 0.12, int(24_000 * 0.12), False)
    tone = 0.25 * np.sin(2 * np.pi * 880 * t) * np.linspace(1, 0, t.size)
    sd.play(tone.astype(np.float32), 24_000)
    sd.wait()


def _clean_for_speech(text: str) -> str:
    """Strip markdown so the voice doesn't read out asterisks and hashes."""
    text = re.sub(r"```.*?```", " (I've put the code on screen.) ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "the link on screen", text)
    text = re.sub(r"[*_#`>|]", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()

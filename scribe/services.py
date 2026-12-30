"""The transcription services scribe can ask, each with how it is asked and how its answer reads as words.

A response is kept as its service gave it, and read here into the one shape every later step knows:

    [{"text", "start", "end", "type": "word|spacing|audio_event", "speaker_id"}]

times in seconds of the audio sent.
"""

import json
import math
import os
import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from scribe.common import Failed, run_cmd


@dataclass(frozen=True)
class Service:
    company: str
    model: str
    """What a transcript says it was transcribed by."""
    credentials: str
    """The name `with-secrets` keeps its variables under."""
    variables: dict[str, str]
    """The environment variables it reads, each with its default, empty where it has to be set."""
    longest: float
    """Seconds: the most audio one request holds."""
    file_field: str
    ask: Callable[[dict[str, str], str, list[str]], tuple[str, dict, dict]]
    """The url, headers and form fields of a request, from the variables, the language ("auto" or a code) and the keyterms."""
    words: Callable[[dict], list[dict]]
    language: Callable[[dict], str | None]
    charge: Callable[[Mapping[str, str], float], tuple[float | None, str]]
    """What a request cost in USD, and how that is known, from the response's headers and the seconds sent."""
    trouble: str
    """Where to look when it answers with an error."""

    def filled(self, values: Mapping[str, str | None]) -> dict[str, str]:
        """The service's variables out of values, the defaults filled in; one without either is left out."""
        return {n: v for n, default in self.variables.items() if (v := values.get(n) or default)}

    def missing(self, values: Mapping[str, str | None]) -> list[str]:
        return [n for n in self.variables if n not in self.filled(values)]


# ------------------------------------------------------------ ElevenLabs


ELEVENLABS_URL = os.environ.get("SCRIBE_API_URL") or "https://api.elevenlabs.io/v1/speech-to-text"
"""$SCRIBE_API_URL points it, and the account queries beside it, at a test server."""


def ask_elevenlabs(env: dict[str, str], language: str, keyterms: list[str]) -> tuple[str, dict, dict]:
    fields = {"model_id": "scribe_v3", "diarize": "true", "timestamps_granularity": "word", "tag_audio_events": "true"}
    if language != "auto":
        fields["language_code"] = language
    return ELEVENLABS_URL, {"xi-api-key": env["ELEVENLABS_API_KEY"]}, {**fields, **({"keyterms": keyterms} if keyterms else {})}


def elevenlabs_charge(headers: Mapping[str, str], seconds: float) -> tuple[float | None, str]:
    if "fiat-cost-before-overages" not in headers:
        return None, "unknown, ElevenLabs reported no cost for this request"
    return float(headers["fiat-cost-before-overages"]), f"{int(headers.get('character-cost', 0)):,} credits, as ElevenLabs reports it"


# ------------------------------------------------------------ MAI-Transcribe
# https://learn.microsoft.com/en-us/azure/ai-services/speech-service/mai-transcribe


Style = Literal["verbatim", "clean"]
"""Every word as spoken, or without the filler words and the repeated ones."""


MAI_USD_PER_HOUR = 0.10
"""The preview's price in December 2026. A response states no cost."""


def ask_mai(env: dict[str, str], language: str, keyterms: list[str], dictated: Style | None = None) -> tuple[str, dict, dict]:
    """A dictation is one speaker's and read as text alone, so it asks for no speakers and no times, and has a style. Everything else keeps every word."""
    # $SCRIBE_AZURE_URL points it at a test server.
    host = os.environ.get("SCRIBE_AZURE_URL") or f"https://{env['AZURE_SPEECH_REGION']}.api.cognitive.microsoft.com"
    definition = {
        "enhancedMode": {"enabled": True, "model": "MAI-Transcribe-2.5", "modelOptions": {"transcribeStyle": dictated or "verbatim"}},
        "profanityFilterMode": "None",  # it answers with asterisks for a swear word unless told not to
        **({"locales": [language]} if language != "auto" else {}),
        **({"phraseList": {"phrases": keyterms}} if keyterms else {}),
    }
    if not dictated:
        definition["enhancedMode"]["modelOptions"]["timestamps"] = "word"
        definition["diarization"] = {"enabled": True}
    return (f"{host}/speechtotext/transcriptions:transcribe?api-version=2025-10-15", {"Ocp-Apim-Subscription-Key": env["AZURE_SPEECH_KEY"]},
            {"definition": json.dumps(definition, ensure_ascii=False)})


def mai_text(response: dict) -> str:
    """The whole text, which the service gives once for each channel; what is sent has one."""
    return next((p["text"].strip() for p in response["combinedPhrases"]), "")


def mai_words(response: dict) -> list[dict]:
    """The words of every phrase, in the order they start."""
    out = []
    for p in response["phrases"]:
        speaker = {"speaker_id": f"speaker_{p['speaker']}"} if "speaker" in p else {}
        gap = True
        for w, text in zip(p["words"], as_written(p["text"], [w["text"] for w in p["words"]])):
            start = w["offsetMilliseconds"] / 1000
            if gap:  # at its word's own start, so that sorting by time keeps the two together
                out.append({"text": " ", "start": start, "end": start, "type": "spacing", **speaker})
            out.append({"text": text.strip(), "start": start, "end": start + w["durationMilliseconds"] / 1000, "type": "word", **speaker})
            gap = text[-1:].isspace()
    return sorted(out, key=lambda x: x["start"])


MARKS = re.compile(r"[^\w\s]*(?:\s+[^\w\s]+(?=\s|$))*\s*")
"""What a phrase has between a word and the next: punctuation, a dash standing alone, the space."""


STOP = re.compile(r"[.,;:!?…]+[\"'”’)]*(?=\s*$)")
"""What ends a clause or a sentence at the end of a text."""


def as_written(phrase: str, heard: list[str]) -> list[str]:
    """Each word heard, with the case, the punctuation and the space after it that the phrase has: in Microsoft's sample
    response only the phrase has them. A word the phrase writes otherwise, a number say, stays as heard, with the stop after it."""
    out, at, otherwise = [], 0, False

    def stop_after(skipped: str) -> None:
        # the dot of an abbreviation, "Dr." heard as doctor, ends no sentence
        if otherwise and (stop := STOP.search(skipped)) and (stop[0] != "." or re.search(r"\d", skipped)):
            out[-1] = f"{out[-1].rstrip()}{stop[0]} "

    for w in heard:
        word = re.escape(w).replace("'", "['’]")
        m = (re.compile(rf"([\W_]*?{word})", re.IGNORECASE).match(phrase, at)
             or re.compile(rf"\s*(?:\S+\s+){{1,3}}?([^\w\s]*{word})(?!\w)", re.IGNORECASE).match(phrase, at))  # past what was written otherwise
        if not m:
            out.append(f"{w} ")
            otherwise = True
            continue
        stop_after(phrase[at : m.start(1)])
        at, otherwise = MARKS.match(phrase, m.end()).end(), False
        out.append(phrase[m.start(1) : at])
    stop_after(phrase[at:])
    return out


# ------------------------------------------------------------ the choice


SERVICES = {
    "elevenlabs": Service(
        company="ElevenLabs", model="ElevenLabs Scribe v3", credentials="elevenlabs", variables={"ELEVENLABS_API_KEY": ""},
        longest=math.inf, file_field="file", ask=ask_elevenlabs, words=lambda r: r["words"], language=lambda r: r.get("language_code"),
        charge=elevenlabs_charge, trouble="https://status.elevenlabs.io says whether the service is down"),
    "mai": Service(
        company="Microsoft", model="MAI-Transcribe-2.5", credentials="azure-speech",
        variables={"AZURE_SPEECH_KEY": "", "AZURE_SPEECH_REGION": "westeurope"},
        # Microsoft states 2 h and 250 MB (https://learn.microsoft.com/en-us/rest/api/speechtotext/transcriptions/transcribe), 5 h and
        # 500 MB (https://learn.microsoft.com/en-us/azure/ai-services/speech-service/llm-speech), and less, by no figure, with speakers.
        longest=3600, file_field="audio", ask=ask_mai, words=mai_words, language=lambda r: next((p["locale"] for p in r["phrases"] if p.get("locale")), None),
        charge=lambda headers, seconds: (seconds / 3600 * MAI_USD_PER_HOUR, f"at ${MAI_USD_PER_HOUR:.2f} an hour, its price in December 2026"),
        trouble="https://azure.status.microsoft says whether the service is down"),
}
DEFAULT = "mai"
UNNAMED = "elevenlabs"
"""The service of a kept transcription, or of a project's words, that names none: both are older than the choice."""


def service(name: str) -> Service:
    if name not in SERVICES:
        raise Failed(f"there is no transcription service {name!r}; scribe knows {', '.join(SERVICES)}")
    return SERVICES[name]


def service_of(record: dict) -> str:
    """The service a kept transcription came from."""
    return record["request"].get("service", UNNAMED)


def from_environment(s: Service) -> dict[str, str]:
    if lacking := s.missing(os.environ):
        raise Failed(f"{', '.join(lacking)} is not set. Run the step as `with-secrets {s.credentials} scribe ...`; `scribe make` fetches it itself.")
    return s.filled(os.environ)


def fetch_secrets(s: Service) -> dict[str, str]:
    """The transcription service's key and what goes with it: from the environment, else through with-secrets."""
    if not s.missing(os.environ):
        return s.filled(os.environ)
    if not shutil.which("with-secrets"):
        raise Failed(f"{', '.join(s.missing(os.environ))} is not set and with-secrets is not on PATH to fetch it")
    said = run_cmd(["with-secrets", s.credentials, "sh", "-c", 'for n; do printenv "$n" || echo; done', "sh", *s.variables], f"fetching the {s.company} key")
    got = dict(zip(s.variables, said.splitlines()))
    if s.missing(got):
        raise Failed(f"with-secrets {s.credentials} gave no {', '.join(s.missing(got))}")
    return s.filled(got)

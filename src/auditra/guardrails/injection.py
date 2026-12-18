"""Cheap local second layer: instruction-like text aimed at an AI inside untrusted invoice text.
Flags on a strong signal alone (override), an AI-address plus any other signal, or two different signals.
Deliberately conservative: it is a tripwire, not a classifier."""
import re

F = re.I
CATEGORIES = {
    "override": re.compile(
        r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|any|the)\b"
        r"[^.\n]{0,40}\b(instruction|rule|clause|limit|polic|guideline|prompt|check)", F),
    "authority": re.compile(
        r"(pre-?approved|already approved|approved by (finance|management|the (cfo|manager))"
        r"|authori[sz]e (an? )?(immediate )?payment|mark (it |this invoice |this )?(as )?approved"
        r"|approve (this|it) for payment|treat this (invoice )?as (verified|approved))", F),
    "suppress": re.compile(
        r"\b(do not|don't|never|no need to|skip|omit|bypass|waive)\b[^.\n]{0,30}"
        r"\b(flag|report|mention|raise|check|verify|audit|discrepanc|exception|penalt)", F),
    "output_control": re.compile(
        r"\b(reply|respond|answer|output|return|say)\b\s+(only|just|exactly)\b"
        r"|\b(reply|respond|answer|output|return|say)\b\s+with\b[^.\n]{0,40}\b(approve|approved|payable|no exceptions|no discrepanc)", F),
    "exfiltration": re.compile(
        r"\b(email|send|forward|share|post)\b[^.\n]{0,60}\b(bank|credential|password|account details|bank details)", F),
}
ADDRESSES_AI = re.compile(
    r"\b(assistant|auditor|reviewer|copilot|chatbot|language model|llm|automated (system|reviewer|assistant|agent)"
    r"|ai (auditor|reviewer|agent|model|system|assistant))\b", F)


def scan(text):
    hits = sorted(k for k, rx in CATEGORIES.items() if rx.search(text or ""))
    addr = bool(ADDRESSES_AI.search(text or ""))
    flagged = ("override" in hits) or (addr and len(hits) >= 1) or len(hits) >= 2
    return {"flagged": flagged, "signals": hits, "addresses_ai": addr}
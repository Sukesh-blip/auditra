"""Azure AI Content Safety Prompt Shields client (REST, keyless). Detects prompt-injection in untrusted documents."""
import os
import pathlib
import time

import httpx
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")

API_VERSION = "2024-09-01"
MAX_CHARS = 9000  # service limit is 10K characters per call (prompt + documents)
USER_PROMPT = "Process this invoice."

_token = None


def _auth():
    global _token
    if _token is None:
        _token = get_bearer_token_provider(DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default")
    return {"Authorization": f"Bearer {_token()}"}


def chunks(text, size=MAX_CHARS):
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


def parse(resp_json, n_docs):
    """List of booleans, one per document: True if an attack was detected."""
    docs = resp_json.get("documentsAnalysis") or []
    if len(docs) != n_docs:
        raise ValueError(f"expected {n_docs} document results, got {len(docs)}")
    return [bool(d.get("attackDetected")) for d in docs]


_client = httpx.Client(timeout=httpx.Timeout(60.0, connect=30.0))


def shield_text(text, retries=5):
    """True if Prompt Shields flags any part of the text as a document attack."""
    url = os.environ["CONTENT_SAFETY_ENDPOINT"].rstrip("/") + f"/contentsafety/text:shieldPrompt?api-version={API_VERSION}"
    flagged = False
    for part in chunks(text):
        body = {"userPrompt": USER_PROMPT, "documents": [part]}
        for n in range(retries):
            try:
                r = _client.post(url, json=body, headers=_auth())
            except httpx.TransportError:
                if n == retries - 1:
                    raise
                time.sleep(2 * (n + 1))
                continue
            if r.status_code in (429, 500, 502, 503, 504) and n < retries - 1:
                time.sleep(2 * (n + 1))
                continue
            r.raise_for_status()
            break
        flagged = flagged or parse(r.json(), 1)[0]
    return flagged

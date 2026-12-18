import datetime as dt
import decimal
import os
import pathlib
import struct
import threading
import time

import pyodbc
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")
_cred = DefaultAzureCredential()
SCOPE = "https://database.windows.net/.default"

_tok = None
_tok_lock = threading.Lock()
_local = threading.local()


def _token_struct():
    """Entra token cached until 5 minutes before expiry (one az call per ~hour instead of one per query)."""
    global _tok
    with _tok_lock:
        if _tok is None or _tok.expires_on - time.time() < 300:
            _tok = _cred.get_token(SCOPE)
        raw = _tok.token.encode("utf-16-le")
    return struct.pack(f"<I{len(raw)}s", len(raw), raw)


def connect(autocommit=False):
    last = None
    for _ in range(6):
        try:
            cs = (f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={os.environ['SQL_SERVER']};"
                  f"DATABASE={os.environ['SQL_DATABASE']};Encrypt=yes;TrustServerCertificate=no")
            return pyodbc.connect(cs, attrs_before={1256: _token_struct()}, timeout=60, autocommit=autocommit)
        except pyodbc.Error as e:  # serverless wake-up
            last = e
            time.sleep(15)
    raise RuntimeError(f"SQL connect failed: {last}")


def _clean(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return v


def _conn():
    c = getattr(_local, "conn", None)
    if c is None:
        c = _local.conn = connect(autocommit=True)
    return c


def _drop():
    c = getattr(_local, "conn", None)
    _local.conn = None
    try:
        if c:
            c.close()
    except Exception:
        pass


def query(sql, params=()):
    """Read-only helper. One connection per thread, reopened once if it went stale."""
    for attempt in (0, 1):
        try:
            cur = _conn().cursor()
            cur.execute(sql, params)
            cols = [c[0] for c in cur.description]
            return [{c: _clean(v) for c, v in zip(cols, row)} for row in cur.fetchall()]
        except pyodbc.Error:
            _drop()
            if attempt:
                raise

import datetime as dt
import decimal
import os
import pathlib
import struct
import time

import pyodbc
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")
_cred = DefaultAzureCredential()


def connect():
    last = None
    for _ in range(6):
        try:
            tok = _cred.get_token("https://database.windows.net/.default").token
            raw = tok.encode("utf-16-le")
            ts = struct.pack(f"<I{len(raw)}s", len(raw), raw)
            cs = (f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={os.environ['SQL_SERVER']};"
                  f"DATABASE={os.environ['SQL_DATABASE']};Encrypt=yes;TrustServerCertificate=no")
            return pyodbc.connect(cs, attrs_before={1256: ts}, timeout=60)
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


def query(sql, params=()):
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return [{c: _clean(v) for c, v in zip(cols, row)} for row in cur.fetchall()]
    finally:
        conn.close()
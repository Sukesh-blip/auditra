import os, sys, time, struct
from dotenv import load_dotenv
from openai import OpenAI
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from azure.ai.projects import AIProjectClient
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    SearchIndex, SimpleField, SearchableField, SearchFieldDataType,
)
import pyodbc

load_dotenv()
cred = DefaultAzureCredential()


def check_chat():
    with AIProjectClient(endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=cred) as pc:
        with pc.get_openai_client() as oc:
            r = oc.responses.create(model=os.environ["FOUNDRY_MODEL_NAME"],
                                    input="Reply with exactly: pong")
            print("chat:", r.output_text.strip())


def check_embed():
    token_provider = get_bearer_token_provider(
        cred, "https://cognitiveservices.azure.com/.default")
    client = OpenAI(base_url=os.environ["FOUNDRY_OPENAI_ENDPOINT"],
                    api_key=token_provider)
    e = client.embeddings.create(model=os.environ["FOUNDRY_EMBED_NAME"], input="invoice")
    print("embed dims:", len(e.data[0].embedding))


def check_search():
    ep = os.environ["SEARCH_ENDPOINT"]
    name = "smoke-test"
    idx = SearchIndexClient(ep, cred)
    idx.create_or_update_index(SearchIndex(name=name, fields=[
        SimpleField(name="id", type=SearchFieldDataType.String, key=True),
        SearchableField(name="content"),
    ]))
    sc = SearchClient(ep, name, cred)
    sc.upload_documents([{"id": "1", "content": "late delivery penalty clause"}])
    time.sleep(3)
    hits = list(sc.search("penalty"))
    print("search hits:", len(hits))
    idx.delete_index(name)


def check_sql():
    cs = (f"Driver={{ODBC Driver 18 for SQL Server}};Server={os.environ['SQL_SERVER']};"
          f"Database={os.environ['SQL_DATABASE']};Encrypt=yes;TrustServerCertificate=no;")
    for attempt in range(4):
        try:
            tok = cred.get_token("https://database.windows.net/.default").token
            raw = tok.encode("utf-16-le")
            token_struct = struct.pack(f"<I{len(raw)}s", len(raw), raw)
            with pyodbc.connect(cs, attrs_before={1256: token_struct}, timeout=60) as c:
                print("sql:", c.execute("SELECT 1").fetchone()[0])
                return
        except pyodbc.Error as ex:
            print(f"sql attempt {attempt + 1} failed: {ex}")
            time.sleep(20)
    raise RuntimeError("sql failed")


if __name__ == "__main__":
    for fn in (check_chat, check_embed, check_search, check_sql):
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as ex:
            print(f"FAIL {fn.__name__}: {ex}")
            sys.exit(1)
    print("PHASE 0 SMOKE TEST PASSED")
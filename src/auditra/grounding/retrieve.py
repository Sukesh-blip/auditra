import os, pathlib
from dotenv import load_dotenv
from openai import OpenAI
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from azure.core.exceptions import HttpResponseError
from azure.search.documents import SearchClient
from azure.search.documents.models import VectorizedQuery

ROOT = pathlib.Path(__file__).resolve().parents[3]
load_dotenv(ROOT / ".env")

INDEX = "auditra-contracts"
_cred = DefaultAzureCredential()
_search = SearchClient(os.environ["SEARCH_ENDPOINT"], INDEX, _cred)
_oai = OpenAI(
    base_url=os.environ["FOUNDRY_OPENAI_ENDPOINT"],
    api_key=get_bearer_token_provider(_cred, "https://cognitiveservices.azure.com/.default"),
)


def _embed(text: str) -> list[float]:
    r = _oai.embeddings.create(model=os.environ["FOUNDRY_EMBED_NAME"], input=[text])
    return r.data[0].embedding


def _run(kwargs, fallback):
    try:
        return list(_search.search(**kwargs))
    except HttpResponseError as e:
        # Free semantic-ranker quota exhausted: fall back to plain hybrid search instead of failing the tool call.
        if fallback and kwargs.get("query_type") == "semantic" and "semantic" in str(e).lower():
            kwargs = {k: v for k, v in kwargs.items() if k not in ("query_type", "semantic_configuration_name")}
            return list(_search.search(**kwargs))
        raise


def retrieve_clauses(query: str, vendor_id: str | None = None, k: int = 3,
                     semantic: bool = True, fallback: bool = True) -> list[dict]:
    """Hybrid (BM25 + vector) search, optional vendor filter, optional semantic rerank.
    Returns clauses with citation info."""
    kwargs = dict(
        search_text=query,
        vector_queries=[VectorizedQuery(vector=_embed(query), k_nearest_neighbors=20,
                                        fields="content_vector")],
        top=k,
        select=["id", "vendor_id", "vendor_name", "contract_no", "clause_no", "title", "content"],
    )
    if vendor_id:
        kwargs["filter"] = f"vendor_id eq '{vendor_id}'"
    if semantic:
        kwargs.update(query_type="semantic", semantic_configuration_name="sem-cfg")
    out = []
    for r in _run(kwargs, fallback):
        out.append({
            "id": r["id"],
            "vendor_id": r["vendor_id"],
            "clause_no": r["clause_no"],
            "title": r["title"],
            "citation": f"{r['contract_no']} Clause {r['clause_no']} ({r['title']})",
            "text": r["content"],
            "score": r.get("@search.reranker_score") or r["@search.score"],
        })
    return out
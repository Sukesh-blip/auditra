import json, os, pathlib, time
from dotenv import load_dotenv
from openai import OpenAI
from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from azure.search.documents import SearchClient
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    SearchIndex, SearchField, SearchFieldDataType, SimpleField, SearchableField,
    VectorSearch, HnswAlgorithmConfiguration, VectorSearchProfile,
    SemanticConfiguration, SemanticPrioritizedFields, SemanticField, SemanticSearch,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

INDEX = "auditra-contracts"
DIMS = 1536
cred = DefaultAzureCredential()
search_ep = os.environ["SEARCH_ENDPOINT"]

fields = [
    SimpleField(name="id", type=SearchFieldDataType.String, key=True),
    SimpleField(name="vendor_id", type=SearchFieldDataType.String, filterable=True, facetable=True),
    SearchableField(name="vendor_name", type=SearchFieldDataType.String),
    SimpleField(name="contract_no", type=SearchFieldDataType.String, filterable=True),
    SimpleField(name="clause_no", type=SearchFieldDataType.String, filterable=True),
    SearchableField(name="title", type=SearchFieldDataType.String),
    SearchableField(name="content", type=SearchFieldDataType.String),
    SearchField(
        name="content_vector",
        type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
        searchable=True,
        vector_search_dimensions=DIMS,
        vector_search_profile_name="vec-profile",
    ),
]

index = SearchIndex(
    name=INDEX,
    fields=fields,
    vector_search=VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="hnsw-cfg")],
        profiles=[VectorSearchProfile(name="vec-profile", algorithm_configuration_name="hnsw-cfg")],
    ),
    semantic_search=SemanticSearch(
        default_configuration_name="sem-cfg",
        configurations=[SemanticConfiguration(
            name="sem-cfg",
            prioritized_fields=SemanticPrioritizedFields(
                title_field=SemanticField(field_name="title"),
                content_fields=[SemanticField(field_name="content")],
            ),
        )],
    ),
)

idx_client = SearchIndexClient(search_ep, cred)
try:
    idx_client.delete_index(INDEX)
    print("deleted old index")
except Exception:
    pass
idx_client.create_index(index)
print("created index", INDEX)

chunks = json.loads((ROOT / "data" / "clauses.json").read_text(encoding="utf-8"))
oai = OpenAI(
    base_url=os.environ["FOUNDRY_OPENAI_ENDPOINT"],
    api_key=get_bearer_token_provider(cred, "https://cognitiveservices.azure.com/.default"),
)
resp = oai.embeddings.create(model=os.environ["FOUNDRY_EMBED_NAME"], input=[c["content"] for c in chunks])
for c, e in zip(chunks, resp.data):
    c["content_vector"] = e.embedding
print("embedded", len(chunks), "chunks, dims", len(chunks[0]["content_vector"]))

sc = SearchClient(search_ep, INDEX, cred)
res = sc.upload_documents(chunks)
print("uploaded ok:", sum(r.succeeded for r in res), "failed:", sum(not r.succeeded for r in res))
time.sleep(3)
print("doc count in index:", sc.get_document_count())
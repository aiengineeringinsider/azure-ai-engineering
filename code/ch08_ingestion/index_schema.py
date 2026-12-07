"""The chunk index used by Chapters 8 and 9: hybrid (text + vector) with semantic ranking
and a security-trimming field. Run:  python -m ch08_ingestion.index_schema"""
from azure.search.documents.indexes import SearchIndexClient
from azure.search.documents.indexes.models import (
    AzureOpenAIVectorizer, AzureOpenAIVectorizerParameters, HnswAlgorithmConfiguration,
    HnswParameters, SearchableField, SearchField, SearchFieldDataType, SearchIndex,
    SemanticConfiguration, SemanticField, SemanticPrioritizedFields, SemanticSearch,
    SimpleField, VectorSearch, VectorSearchProfile,
)

from common.clients import credential
from common.settings import get_settings


def build_index(name: str, dims: int, foundry_resource: str, embed_deployment: str,
                embed_model: str = "text-embedding-3-large") -> SearchIndex:
    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True),
        SimpleField(name="doc_id", type=SearchFieldDataType.String, filterable=True),
        SimpleField(name="version", type=SearchFieldDataType.String, filterable=True),
        SearchableField(name="title", type=SearchFieldDataType.String),
        SimpleField(name="source", type=SearchFieldDataType.String, filterable=True),
        SearchableField(name="section", type=SearchFieldDataType.String, filterable=True),
        SearchableField(name="content", type=SearchFieldDataType.String, analyzer_name="en.microsoft"),
        SimpleField(name="parent_content", type=SearchFieldDataType.String),   # returned, not searched
        SimpleField(name="chunk_index", type=SearchFieldDataType.Int32, sortable=True),
        SimpleField(name="groups", type=SearchFieldDataType.Collection(SearchFieldDataType.String),
                    filterable=True),                                         # security trimming
        SearchField(name="content_vector", type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                    searchable=True, vector_search_dimensions=dims,
                    vector_search_profile_name="hnsw-aoai", hidden=True, stored=False),  # saves storage
    ]
    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="hnsw", parameters=HnswParameters(
            m=4, ef_construction=400, ef_search=500, metric="cosine"))],
        vectorizers=[AzureOpenAIVectorizer(vectorizer_name="aoai", parameters=AzureOpenAIVectorizerParameters(
            resource_url=f"https://{foundry_resource}.openai.azure.com",
            deployment_name=embed_deployment, model_name=embed_model))],      # search service MI calls it
        profiles=[VectorSearchProfile(name="hnsw-aoai", algorithm_configuration_name="hnsw",
                                      vectorizer_name="aoai")],
    )
    semantic = SemanticSearch(configurations=[SemanticConfiguration(
        name="default",
        prioritized_fields=SemanticPrioritizedFields(
            title_field=SemanticField(field_name="title"),
            content_fields=[SemanticField(field_name="content")],
            keywords_fields=[SemanticField(field_name="section")]))])
    return SearchIndex(name=name, fields=fields, vector_search=vector_search, semantic_search=semantic)


if __name__ == "__main__":
    s = get_settings()
    idx = build_index(s.search_index, s.embed_dimensions, s.foundry_resource, s.embed_deployment)
    SearchIndexClient(s.search_endpoint, credential()).create_or_update_index(idx)
    print(f"index {s.search_index} ready ({s.embed_dimensions}-d vectors)")

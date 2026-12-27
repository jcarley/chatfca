"""The Qdrant index of document chunks. Rebuild it from Postgres if it is lost."""

from uuid import uuid5

from django.conf import settings
from qdrant_client import QdrantClient, models

COLLECTION = "document_chunks"
VECTOR_SIZE = 4096  # what qwen3-embedding:8b returns


def get_client():
    return QdrantClient(url=settings.QDRANT_URL, timeout=30)


def create_collection():
    """Create the collection and its indexes. Safe to repeat."""
    client = get_client()
    if not client.collection_exists(COLLECTION):
        client.create_collection(
            COLLECTION,
            vectors_config=models.VectorParams(
                size=VECTOR_SIZE, distance=models.Distance.COSINE
            ),
        )
    client.create_payload_index(
        COLLECTION, "document_id", models.PayloadSchemaType.KEYWORD
    )
    # Keyword search, for exact citations such as "§ 614.4245".
    client.create_payload_index(
        COLLECTION,
        "text",
        models.TextIndexParams(
            type=models.TextIndexType.TEXT,
            stemmer=models.SnowballParams(
                type=models.Snowball.SNOWBALL,
                language=models.SnowballLanguage.ENGLISH,
            ),
            stopwords=models.Language.ENGLISH,
            scoring=True,  # ranks matches with BM25
        ),
    )


def save_chunks(document_id, chunks, vectors):
    """Replace a document's chunks."""
    points = [
        models.PointStruct(
            # A fixed ID per position, so overlapping runs can't store duplicates.
            id=str(uuid5(document_id, str(number))),
            vector=vector,
            payload={**chunk.metadata, "chunk": number, "text": chunk.page_content},
        )
        for number, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
    ]
    delete_chunks(document_id)
    get_client().upload_points(COLLECTION, points, batch_size=64, wait=True)


def delete_chunks(document_id):
    get_client().delete(
        COLLECTION,
        models.Filter(
            must=[
                models.FieldCondition(
                    key="document_id", match=models.MatchValue(value=str(document_id))
                )
            ]
        ),
    )

"""The Qdrant index of document chunks. Rebuild it from Postgres if it is lost."""

import re
from uuid import UUID, uuid5

from django.conf import settings
from qdrant_client import QdrantClient, models

COLLECTION = "document_chunks"
VECTOR_SIZE = 4096  # what qwen3-embedding:8b returns

# Chunks holding nothing but the page headers and footers printed in the CFR.
PAGE_FURNITURE = re.compile(
    r"""(?:(?:
        §§?\ [\d.–-]+                     # § 630.20
        | Pt\.\ \d+
        | Farm\ Credit\ Administration
        | \d+\ CFR\ Ch\.\ [IVX]+\ \([^)]*Edition\)
        | \*
        | (?:\d+\ )?VerDate\ .{0,160}\ with\ CFR(?:\ \S+</MATH>)?
    )(?:\ |$))+""",
    re.VERBOSE,
)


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


def _point_id(document_id, number):
    """A fixed ID per position, so overlapping runs can't store duplicates."""
    return str(uuid5(UUID(str(document_id)), str(number)))


def save_chunks(document_id, chunks, vectors):
    """Replace a document's chunks."""
    points = [
        models.PointStruct(
            id=_point_id(document_id, number),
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


def search_chunks(question, vector, limit=8, extended=4):
    """Return the payloads of the best chunks, by meaning and by keyword (BM25).

    The first few are followed by the next chunk with real text, because sections often
    continue there, for example across a page break.
    """
    client = get_client()
    result = client.query_points(
        COLLECTION,
        prefetch=[
            models.Prefetch(query=vector, limit=100),
            models.Prefetch(
                query=models.TextQuery(text=question), using="text", limit=100
            ),
        ],
        query=models.FusionQuery(fusion=models.Fusion.RRF),
        limit=100,
        with_payload=True,
    )
    # Several files can repeat a passage, so group the matches by their text.
    matches = {}
    for point in result.points:
        text = _normalized(point.payload)
        if not PAGE_FURNITURE.fullmatch(text):
            matches.setdefault(text, []).append(point.payload)
    best = list(matches.values())[:limit]

    # Up to two chunks of page footer and header can come before the real text.
    next_ids = {
        _point_id(chunk["document_id"], chunk["chunk"] + step)
        for copies in best[:extended]
        for chunk in copies
        for step in (1, 2, 3)
    }
    found = client.retrieve(COLLECTION, list(next_ids))
    following = {point.id: point.payload for point in found}

    chunks = {}
    for number, copies in enumerate(best):
        chunks.setdefault(_normalized(copies[0]), copies[0])
        for chunk in copies if number < extended else []:
            after = _next_real_chunk(chunk, following)
            if after:
                chunks.setdefault(_normalized(after), after)
    return list(chunks.values())


def _next_real_chunk(chunk, following):
    for step in (1, 2, 3):
        after = following.get(_point_id(chunk["document_id"], chunk["chunk"] + step))
        if after and not PAGE_FURNITURE.fullmatch(_normalized(after)):
            return after


def _normalized(chunk):
    return " ".join(chunk["text"].split())

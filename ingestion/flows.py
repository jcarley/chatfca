"""The Prefect worker. Start it with `make worker`; Django itself never imports this."""

import os
from uuid import UUID

import django

# Prefect loads this file in a new process for every run, so set Django up first.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from prefect import flow, get_run_logger  # noqa: E402

from ingestion.models import Document  # noqa: E402
from ingestion.services import embed_chunks, load_document, split_docs  # noqa: E402
from ingestion.vectors import (  # noqa: E402
    create_collection,
    delete_chunks,
    save_chunks,
)


@flow
def process_document(document_id: UUID):
    logger = get_run_logger()
    document = Document.objects.filter(pk=document_id).first()
    if document is None:
        logger.warning("Document %s was deleted before it was processed", document_id)
        return

    document.set_status(Document.Status.PROCESSING)
    try:
        docs = load_document(document)
        document.content = "\f".join(doc.page_content for doc in docs)
        # As in set_status(), update_fields keeps a deleted document from being re-created.
        document.save(update_fields=["content", "updated_at"])
        chunks = split_docs(docs)
        save_chunks(document.pk, chunks, embed_chunks(chunks))
        logger.info("Stored %d chunks of %s", len(chunks), document.original_name)
        if not Document.objects.filter(pk=document.pk).exists():
            # Deleted during this run, so its chunks were saved after the cleanup.
            delete_chunks(document.pk)
            logger.warning("%s was deleted during processing", document.original_name)
            return
    except Exception as error:
        document.set_status(Document.Status.FAILED, str(error) or repr(error))
        raise
    document.set_status(Document.Status.DONE)


if __name__ == "__main__":
    create_collection()
    process_document.serve(name="default")

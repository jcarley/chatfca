"""The Prefect worker. Start it with `make worker`; Django itself never imports this."""

import os
from uuid import UUID

import django

# Prefect loads this file in a new process for every run, so set Django up first.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from prefect import flow, get_run_logger  # noqa: E402

from ingestion.models import Document  # noqa: E402
from ingestion.services import load_document, split_docs  # noqa: E402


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
        # Postgres text can't hold NUL characters, which some files contain.
        document.content = "\f".join(doc.page_content for doc in docs).replace("\x00", "")
        # As in set_status(), update_fields keeps a deleted document from being re-created.
        document.save(update_fields=["content", "updated_at"])
        chunks = split_docs(docs)
        # The chunks aren't stored yet, so only their count is recorded.
        logger.info("Split %s into %d chunks", document.original_name, len(chunks))
    except Exception as error:
        document.set_status(Document.Status.FAILED, str(error) or repr(error))
        raise
    document.set_status(Document.Status.DONE)


if __name__ == "__main__":
    process_document.serve(name="default")

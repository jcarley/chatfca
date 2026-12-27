import logging

from prefect.deployments import run_deployment

logger = logging.getLogger(__name__)


def queue_document(document):
    """Ask Prefect to process a document. Returns False if it couldn't be queued."""
    try:
        run_deployment(
            "process-document/default",
            parameters={"document_id": str(document.pk)},
            timeout=0,  # don't wait for the run to finish
        )
    except Exception:
        # The file is already saved. It stays pending until "Process again" in the admin.
        logger.exception("Could not queue document %s", document.pk)
        return False
    return True

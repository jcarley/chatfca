import uuid
from functools import partial

from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .vectors import delete_chunks


class Document(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        PROCESSING = "processing"
        DONE = "done"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    file = models.FileField(
        max_length=255,
        validators=[FileExtensionValidator(["docx", "pdf", "md"])],
    )
    original_name = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PENDING
    )
    error = models.TextField(blank=True)
    # The extracted text. In PDFs only, "\f" separates the pages.
    content = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        permissions = [("manage_documents", "Can view, upload and delete documents")]

    def __str__(self):
        return self.original_name

    def set_status(self, status, error=""):
        self.status = status
        self.error = error
        # Without update_fields, this would re-create a document deleted in the meantime.
        self.save(update_fields=["status", "error", "updated_at"])


@receiver(post_delete, sender=Document)
def delete_document_data(sender, instance, **kwargs):
    # Wait for the commit so a rolled-back delete doesn't lose the file.
    transaction.on_commit(lambda: instance.file.delete(save=False))
    # Django clears instance.pk later, so read it now. robust: if Qdrant is down, log it
    # and let the delete succeed.
    transaction.on_commit(partial(delete_chunks, instance.pk), robust=True)

import uuid

from django.core.validators import FileExtensionValidator
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver


class Document(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    file = models.FileField(
        max_length=255,
        validators=[FileExtensionValidator(['docx', 'pdf', 'md'])],
    )
    original_name = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64, unique=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.original_name


@receiver(post_delete, sender=Document)
def delete_document_file(sender, instance, **kwargs):
    # Wait for the commit so a rolled-back delete doesn't lose the file.
    transaction.on_commit(lambda: instance.file.delete(save=False))

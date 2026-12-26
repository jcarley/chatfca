import uuid

from django.core.validators import FileExtensionValidator
from django.db import models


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

import hashlib

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import models
from django_factories import Factory

from ingestion.models import Document


@pytest.fixture(autouse=True)
def upload_storage(monkeypatch, tmp_path):
    """Keep every test out of the real uploads folder."""
    storage = FileSystemStorage(location=tmp_path)
    monkeypatch.setattr(models.FileField, 'storage', storage)
    return storage


@pytest.fixture
def document_factory(request):
    content = b'existing document'
    return Factory(
        Document,
        file=ContentFile(content, name='existing.pdf'),
        original_name='existing.pdf',
        sha256=hashlib.sha256(content).hexdigest(),
    )(request)

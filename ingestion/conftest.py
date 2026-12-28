import hashlib

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.db import models
from django_factories import Factory
from qdrant_client import QdrantClient

from ingestion.models import Document
from ingestion.vectors import create_collection


@pytest.fixture(autouse=True)
def upload_storage(monkeypatch, tmp_path):
    """Keep every test out of the real uploads folder."""
    storage = FileSystemStorage(location=tmp_path)
    monkeypatch.setattr(models.FileField, 'storage', storage)
    return storage


@pytest.fixture(autouse=True)
def queued_jobs(monkeypatch):
    """Record jobs instead of sending them to Prefect."""
    jobs = []

    def run_deployment(name, parameters, timeout):
        jobs.append(parameters['document_id'])

    monkeypatch.setattr('ingestion.jobs.run_deployment', run_deployment)
    return jobs


@pytest.fixture(autouse=True)
def qdrant(monkeypatch):
    """Store chunks in memory instead of the real Qdrant."""
    client = QdrantClient(":memory:")
    monkeypatch.setattr("ingestion.vectors.get_client", lambda: client)
    create_collection()
    return client


@pytest.fixture(autouse=True)
def fake_embeddings(monkeypatch):
    """Keep every test off the Ollama server."""
    monkeypatch.setattr(
        "ingestion.services.OllamaEmbeddings.embed_documents",
        lambda self, texts: [[1.0] * settings.VECTOR_SIZE for _ in texts],
    )


@pytest.fixture
def client(client, django_user_model):
    """Signed in as a user who can manage documents."""
    user = django_user_model.objects.create_user("manager@example.com")
    user.user_permissions.add(Permission.objects.get(codename="manage_documents"))
    client.force_login(user)
    return client


@pytest.fixture
def document_factory(request):
    content = b'existing document'
    return Factory(
        Document,
        file=ContentFile(content, name='existing.pdf'),
        original_name='existing.pdf',
        sha256=hashlib.sha256(content).hexdigest(),
    )(request)

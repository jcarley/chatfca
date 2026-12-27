import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from ingestion.models import Document

pytestmark = pytest.mark.django_db


@pytest.fixture
def upload(client):
    def post(name, content=b"content"):
        return client.post(
            reverse("ingestion:upload"), {"file": SimpleUploadedFile(name, content)}
        )

    return post


def saved_files(storage):
    return storage.listdir("")[1]


def test_page_loads(client):
    response = client.get(reverse("ingestion:upload"))

    assert response.status_code == 200
    assert "Upload documents" in response.text


@pytest.mark.parametrize(
    "name", ["a manual.docx", "manual.pdf", "manual.md", "MANUAL.PDF"]
)
def test_upload_saves_file_and_row(upload, upload_storage, name):
    response = upload(name)

    assert response.status_code == 201
    assert response.json() == {"status": "uploaded"}
    document = Document.objects.get()
    assert document.id.version == 7
    assert document.original_name == name
    assert saved_files(upload_storage) == [document.file.name]
    assert document.file.read() == b"content"


@pytest.mark.parametrize(
    ("name", "content"),
    [("notes.txt", b"content"), ("README", b"content"), ("empty.md", b"")],
)
def test_invalid_file_is_rejected(upload, upload_storage, name, content):
    response = upload(name, content)

    assert response.status_code == 400
    assert response.json()["status"] == "error"
    assert response.json()["error"]
    assert not Document.objects.exists()
    assert saved_files(upload_storage) == []


@pytest.mark.only
def test_missing_file_is_rejected(client):
    response = client.post(reverse("ingestion:upload"))

    assert response.status_code == 400
    assert response.json()["status"] == "error"


def test_identical_content_is_skipped(upload, upload_storage, document_factory):
    existing = document_factory()

    response = upload("renamed.pdf", b"existing document")

    assert response.status_code == 200
    assert response.json() == {"status": "duplicate"}
    assert Document.objects.get() == existing
    assert saved_files(upload_storage) == [existing.file.name]


def test_same_name_with_new_content_keeps_both(
    upload, upload_storage, document_factory
):
    document_factory()

    response = upload("existing.pdf", b"revised document")

    assert response.status_code == 201
    assert Document.objects.filter(original_name="existing.pdf").count() == 2
    assert len(saved_files(upload_storage)) == 2


def test_admin_shows_documents_but_cannot_add(admin_client, document_factory):
    document = document_factory()

    listing = admin_client.get(reverse("admin:ingestion_document_changelist"))
    detail = admin_client.get(
        reverse("admin:ingestion_document_change", args=[document.pk])
    )
    add = admin_client.get(reverse("admin:ingestion_document_add"))

    assert "existing.pdf" in listing.text
    assert detail.status_code == 200
    assert add.status_code == 403


def test_admin_bulk_delete_removes_files(
    admin_client, upload_storage, document_factory, django_capture_on_commit_callbacks
):
    document = document_factory()

    with django_capture_on_commit_callbacks(execute=True):
        admin_client.post(
            reverse("admin:ingestion_document_changelist"),
            {
                "action": "delete_selected",
                "_selected_action": [document.pk],
                "post": "yes",
            },
        )

    assert not Document.objects.exists()
    assert saved_files(upload_storage) == []


def test_file_is_kept_until_the_delete_commits(
    upload_storage, document_factory, django_capture_on_commit_callbacks
):
    document = document_factory()

    with django_capture_on_commit_callbacks(execute=True):
        document.delete()
        assert len(saved_files(upload_storage)) == 1

    assert saved_files(upload_storage) == []

import io
import uuid
from types import SimpleNamespace

import docx
import pytest
from django.conf import settings
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from langchain_core.documents import Document as TextDocument
from pdf_oxide import Pdf
from prefect.logging import disable_run_logger

from ingestion.flows import process_document
from ingestion.models import Document
from ingestion.services import (
    OllamaEmbeddings,
    embed_question,
    load_document,
    split_docs,
)
from ingestion.vectors import COLLECTION, save_chunks, search_chunks

pytestmark = pytest.mark.django_db


@pytest.fixture
def upload(client):
    def post(name, content=b"content"):
        return client.post(
            reverse("ingestion:documents"), {"file": SimpleUploadedFile(name, content)}
        )

    return post


def saved_files(storage):
    return storage.listdir("")[1]


def test_page_loads(client):
    response = client.get(reverse("ingestion:documents"))

    assert response.status_code == 200
    assert "No documents yet." in response.text


def test_signed_out_requests_go_to_sign_in(client, upload, document_factory):
    document = document_factory()
    client.logout()
    login = reverse("accounts:login")
    page = reverse("ingestion:documents")
    delete = reverse("ingestion:delete_document", args=[document.pk])

    assert client.get(page).url == f"{login}?next={page}"
    assert upload("manual.pdf").url == f"{login}?next={page}"
    assert client.post(delete).url == f"{login}?next={delete}"
    assert Document.objects.get() == document


def test_page_needs_the_document_managers_group(
    client, upload, document_factory, django_user_model
):
    document = document_factory()
    user = django_user_model.objects.create_user("user@example.com")
    client.force_login(user)
    page = reverse("ingestion:documents")
    delete = reverse("ingestion:delete_document", args=[document.pk])

    assert client.get(page).status_code == 403
    assert upload("manual.pdf").status_code == 403
    assert client.post(delete).status_code == 403
    assert Document.objects.get() == document

    user.groups.add(Group.objects.get(name="Document managers"))
    assert client.get(page).status_code == 200


def test_page_lists_documents_newest_first(client, document_factory):
    document_factory(original_name="older.pdf", sha256="1").set_status(
        Document.Status.FAILED, "No text found."
    )
    document_factory(original_name="newer.pdf", sha256="2")

    text = client.get(reverse("ingestion:documents")).text

    assert text.index("newer.pdf") < text.index("older.pdf")
    assert "Pending" in text
    assert "No text found." in text


def test_delete_removes_the_document_and_its_file(
    client, upload_storage, document_factory, django_capture_on_commit_callbacks
):
    document = document_factory()
    url = reverse("ingestion:delete_document", args=[document.pk])

    with django_capture_on_commit_callbacks(execute=True):
        response = client.post(url)

    assert response.url == reverse("ingestion:documents")
    assert not Document.objects.exists()
    assert saved_files(upload_storage) == []
    assert client.post(url).status_code == 302  # already deleted


def test_opening_the_delete_address_only_shows_the_list(client, document_factory):
    document = document_factory()

    response = client.get(reverse("ingestion:delete_document", args=[document.pk]))

    assert response.url == reverse("ingestion:documents")
    assert Document.objects.get() == document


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


def test_missing_file_is_rejected(client):
    response = client.post(reverse("ingestion:documents"))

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
    document = document_factory(content="See § 614.4245")

    listing = admin_client.get(reverse("admin:ingestion_document_changelist"))
    detail = admin_client.get(
        reverse("admin:ingestion_document_change", args=[document.pk])
    )
    add = admin_client.get(reverse("admin:ingestion_document_add"))

    assert "existing.pdf" in listing.text
    assert detail.status_code == 200
    assert "See § 614.4245" in detail.text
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


def test_upload_queues_the_document(upload, queued_jobs):
    upload("manual.pdf")

    assert queued_jobs == [str(Document.objects.get().pk)]


def test_rejected_and_duplicate_files_are_not_queued(
    upload, document_factory, queued_jobs
):
    document_factory()

    upload("notes.txt")
    upload("renamed.pdf", b"existing document")

    assert queued_jobs == []


@pytest.fixture
def prefect_down(monkeypatch):
    def fail(*args, **kwargs):
        raise ConnectionError("Prefect is down")

    monkeypatch.setattr("ingestion.jobs.run_deployment", fail)


def test_upload_succeeds_when_prefect_is_down(upload, prefect_down):
    response = upload("manual.pdf")

    assert response.status_code == 201
    assert Document.objects.get().status == Document.Status.PENDING


def process(document):
    with disable_run_logger():
        process_document.fn(document.pk)
    document.refresh_from_db()


def docx_bytes():
    file = docx.Document()
    file.add_paragraph("Before the table")
    row = file.add_table(rows=1, cols=2).rows[0]
    row.cells[0].text = "BL-064"
    row.cells[1].text = "Lending limits"
    file.add_paragraph("After the table")
    buffer = io.BytesIO()
    file.save(buffer)
    return buffer.getvalue()


def pdf_bytes(text):
    return Pdf.from_text(text).to_bytes()


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("manual.PDF", pdf_bytes("See § 614.4245"), "See § 614.4245"),
        (
            "manual.docx",
            docx_bytes(),
            "Before the table\nBL-064 | Lending limits\nAfter the table",
        ),
        ("manual.md", "# See § 614.4245".encode(), "# See § 614.4245"),
    ],
)
def test_document_is_processed(upload, name, content, expected):
    upload(name, content)
    document = Document.objects.get()

    process(document)

    assert (document.status, document.error) == (Document.Status.DONE, "")
    assert document.content.strip() == expected
    [text] = load_document(document)
    assert text.page_content.strip() == expected
    assert text.metadata["document_id"] == str(document.pk)
    assert text.metadata["source"] == name
    assert text.metadata.get("page") == (1 if name == "manual.PDF" else None)


@pytest.mark.parametrize(
    ("name", "content", "error"),
    [
        ("corrupt.pdf", b"not a pdf", ""),
        ("corrupt.docx", b"not a docx", ""),
        ("blank.md", b" \n", "No text found"),
    ],
)
def test_unreadable_document_is_marked_failed(upload, name, content, error):
    upload(name, content)
    document = Document.objects.get()

    with pytest.raises(Exception):  # noqa: B017
        process(document)

    document.refresh_from_db()
    assert document.status == Document.Status.FAILED
    assert document.error
    assert error in document.error
    assert document.content == ""


def test_pdf_pages_are_separated_by_form_feeds(upload):
    lines = [f"Line {number}." for number in range(200)]
    upload("manual.pdf", pdf_bytes("\n\n".join(lines)))
    document = Document.objects.get()

    process(document)

    pages = document.content.split("\f")
    assert len(pages) > 1
    assert pages == [page.page_content for page in load_document(document)]
    assert "Line 0." in pages[0]
    assert "Line 199." in pages[-1]


def test_nul_characters_are_removed(upload):
    upload("manual.md", b"BL-\x00064")
    document = Document.objects.get()

    process(document)

    assert document.status == Document.Status.DONE
    assert document.content == "BL-064"


@pytest.fixture
def stored_chunks(qdrant):
    def payloads():
        points, _ = qdrant.scroll(COLLECTION, limit=1000)
        return sorted((point.payload for point in points), key=lambda p: p["chunk"])

    return payloads


@pytest.mark.parametrize(
    ("name", "content", "page"),
    [
        ("manual.pdf", pdf_bytes("See § 614.4245"), {"page": 1}),
        ("manual.md", "See § 614.4245".encode(), {}),
    ],
)
def test_chunks_are_stored(upload, stored_chunks, name, content, page):
    upload(name, content)
    document = Document.objects.get()

    process(document)

    assert stored_chunks() == [
        {
            "document_id": str(document.pk),
            "source": name,
            "chunk": 0,
            "text": "See § 614.4245",
            **page,
        }
    ]


def test_processing_again_replaces_chunks(upload, stored_chunks):
    upload("manual.md", b"word " * 1000)
    document = Document.objects.get()
    process(document)
    assert len(stored_chunks()) > 1

    with open(document.file.path, "w") as file:
        file.write("shorter")
    process(document)

    assert [chunk["text"] for chunk in stored_chunks()] == ["shorter"]


def test_embedding_failure_keeps_old_chunks(upload, stored_chunks, monkeypatch):
    upload("manual.md", b"content")
    document = Document.objects.get()
    process(document)
    before = stored_chunks()

    def fail(self, texts):
        raise ConnectionError("Ollama is down")

    monkeypatch.setattr(OllamaEmbeddings, "embed_documents", fail)
    with pytest.raises(ConnectionError):
        process(document)

    document.refresh_from_db()
    assert document.status == Document.Status.FAILED
    assert document.error == "Ollama is down"
    assert stored_chunks() == before


def test_delete_removes_only_its_own_chunks(
    admin_client, upload, stored_chunks, django_capture_on_commit_callbacks
):
    upload("a.md", b"first")
    upload("b.md", b"second")
    for document in Document.objects.all():
        process(document)
    first = Document.objects.get(original_name="a.md")

    with django_capture_on_commit_callbacks(execute=True):
        admin_client.post(
            reverse("admin:ingestion_document_delete", args=[first.pk]), {"post": "yes"}
        )

    assert [chunk["source"] for chunk in stored_chunks()] == ["b.md"]


def test_delete_succeeds_when_qdrant_is_down(
    upload_storage, document_factory, monkeypatch, django_capture_on_commit_callbacks
):
    def fail():
        raise ConnectionError("Qdrant is down")

    monkeypatch.setattr("ingestion.vectors.get_client", fail)
    document = document_factory()

    with django_capture_on_commit_callbacks(execute=True):
        document.delete()

    assert not Document.objects.exists()
    assert saved_files(upload_storage) == []


def test_document_deleted_while_processing_leaves_no_chunks(
    upload, stored_chunks, monkeypatch
):
    upload("manual.md", b"content")
    document = Document.objects.get()
    embed = OllamaEmbeddings.embed_documents

    def delete_then_embed(self, texts):
        Document.objects.all().delete()
        return embed(self, texts)

    monkeypatch.setattr(OllamaEmbeddings, "embed_documents", delete_then_embed)
    with disable_run_logger():
        process_document.fn(document.pk)

    assert stored_chunks() == []
    assert not Document.objects.exists()


def test_split_starts_a_chunk_at_each_section():
    sections = [f"§ 614.{number} Title. " + "word " * 200 for number in range(3)]

    chunks = split_docs([TextDocument("\n".join(sections))])

    assert [chunk.page_content[:9] for chunk in chunks] == [
        "§ 614.0 T",
        "§ 614.1 T",
        "§ 614.2 T",
    ]


def test_deleted_document_is_skipped():
    with disable_run_logger():
        process_document.fn(uuid.uuid7())

    assert not Document.objects.exists()


def process_again(admin_client, document):
    return admin_client.post(
        reverse("admin:ingestion_document_changelist"),
        {"action": "process_again", "_selected_action": [document.pk]},
        follow=True,
    )


def test_admin_process_again_requeues(admin_client, document_factory, queued_jobs):
    document = document_factory()
    document.set_status(Document.Status.FAILED, "broken")

    response = process_again(admin_client, document)

    document.refresh_from_db()
    assert (document.status, document.error) == (Document.Status.PENDING, "")
    assert queued_jobs == [str(document.pk)]
    assert "1 document(s) queued." in response.text


def test_admin_process_again_reports_prefect_down(
    admin_client, document_factory, prefect_down
):
    response = process_again(admin_client, document_factory())

    assert "could not be queued" in response.text


def test_set_status_only_moves_updated_at(document_factory):
    document = document_factory()
    created_at, updated_at = document.created_at, document.updated_at

    document.set_status(Document.Status.DONE)

    document.refresh_from_db()
    assert document.created_at == created_at
    assert document.updated_at > updated_at


def test_question_is_embedded_with_the_search_instruction(monkeypatch):
    embedded = []

    def embed(self, texts):
        embedded.extend(texts)
        return [[1.0] for _ in texts]

    monkeypatch.setattr(OllamaEmbeddings, "embed_documents", embed)

    assert embed_question("What is a PCA?") == [1.0]
    [text] = embedded
    assert text.startswith("Instruct: ")
    assert text.endswith("\nQuery:What is a PCA?")


@pytest.fixture
def search_results(monkeypatch, qdrant):
    """Fake the ranking, because the in-memory Qdrant can't run BM25 queries."""

    def rank(*payloads):
        points = [SimpleNamespace(payload=payload) for payload in payloads]
        result = SimpleNamespace(points=points)
        monkeypatch.setattr(qdrant, "query_points", lambda *args, **kwargs: result)

    return rank


def store(*texts):
    """Store the texts as the chunks of one document and return their payloads."""
    document_id = uuid.uuid7()
    metadata = {"document_id": str(document_id)}
    chunks = [TextDocument(text, metadata=metadata) for text in texts]
    save_chunks(document_id, chunks, [[1.0] * settings.VECTOR_SIZE for _ in chunks])
    return [
        {**metadata, "chunk": number, "text": text} for number, text in enumerate(texts)
    ]


PASSAGE = "§ 603.340 Appeal of an initial adverse determination."


def test_search_skips_lone_headings_and_repeated_passages(search_results):
    [heading] = store("§ 630.20")
    [passage] = store(PASSAGE)
    [copy] = store(PASSAGE.replace(" ", "\n"))
    [other] = store(PASSAGE + " (a)")
    search_results(heading, passage, copy, other)

    assert search_chunks("appeal", [1.0]) == [passage, other]
    assert search_chunks("appeal", [1.0], limit=1) == [passage]


def test_search_adds_the_chunk_after_the_best_matches(search_results):
    first, second, third = store(PASSAGE, "It continues here.", PASSAGE + " (b)")
    # This copy ends its document, so what follows comes from the other one.
    [copy] = store(PASSAGE)
    search_results(copy, first, third)

    found = search_chunks("appeal", [1.0])
    assert [chunk["text"] for chunk in found] == [
        first["text"],
        second["text"],
        third["text"],
    ]
    assert search_chunks("appeal", [1.0], extended=0) == [copy, third]


FOOTER = (
    "10 \n\n\nVerDate Sep<11>2014 14:58 May 06, 2025 Jkt 265042 PO 00000 Frm 00020 "
    "Fmt 8010 Sfmt 8010 Y:\\SGML\\265042.XXX 265042\nskersey on DSK4WB1RN3PROD with CFR"
)


def test_search_continues_past_page_footers_and_headers(search_results):
    first, footer, _, rest = store(PASSAGE, FOOTER, "§ 603.345", "It continues here.")
    search_results(footer, first)

    assert search_chunks("appeal", [1.0]) == [first, rest]


@pytest.mark.parametrize(
    "text",
    [
        "Closed on Friday.",
        "§ 603.345 [Reserved]",
        "Farm Credit Administration offices",
        FOOTER + "\nThe rule goes on.",
    ],
)
def test_search_finds_short_text_that_is_not_a_page_header(search_results, text):
    [chunk] = store(text)
    search_results(chunk)

    assert search_chunks("question", [1.0]) == [chunk]

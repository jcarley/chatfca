from itertools import batched

import docx
from django.conf import settings
from docx.table import Table
from langchain_core.documents import Document as TextDocument
from langchain_ollama import OllamaEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pdf_oxide import PdfDocument


def load_document(document):
    """Extract the text of an uploaded document, one entry per page for PDFs."""
    path = document.file.path
    metadata = {"document_id": str(document.pk), "source": document.original_name}

    if path.lower().endswith(".pdf"):
        with PdfDocument(path) as pdf:
            docs = [
                TextDocument(
                    # "\f" separates pages in Document.content, so keep it out of the text.
                    pdf.extract_text(page).replace("\f", "\n"),
                    metadata={**metadata, "page": page + 1},
                )
                for page in range(pdf.page_count)
            ]
    elif path.lower().endswith(".docx"):
        docs = [TextDocument(_docx_text(path), metadata=metadata)]
    else:
        with open(path, encoding="utf-8-sig") as file:
            docs = [TextDocument(file.read(), metadata=metadata)]

    for doc in docs:
        # Postgres text can't hold NUL characters, which some files contain.
        doc.page_content = doc.page_content.replace("\x00", "")

    if not any(doc.page_content.strip() for doc in docs):
        raise ValueError("No text found. If this is a scanned document, it needs OCR.")
    return docs


def _docx_text(path):
    blocks = []
    for block in docx.Document(path).iter_inner_content():
        if isinstance(block, Table):
            blocks.extend(
                " | ".join(cell.text for cell in row.cells) for row in block.rows
            )
        else:
            blocks.append(block.text)
    return "\n".join(blocks)


def split_docs(documents, chunk_size=1500, chunk_overlap=200):
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        # Break where a new section of a regulation starts, if possible.
        separators=["\n§ ", "\n\n", "\n", " ", ""],
    )
    docs = text_splitter.split_documents(documents)
    return docs


def _embeddings():
    return OllamaEmbeddings(
        model=settings.EMBEDDED_MODEL,
        base_url=settings.OLLAMA_URL,
        # Generous, because several documents can be waiting for the same model.
        client_kwargs={"timeout": 300},
    )


def embed_chunks(chunks):
    """Return one vector per chunk, from the Ollama server."""
    embeddings = _embeddings()
    vectors = []
    for batch in batched(chunks, 32, strict=False):
        vectors += embeddings.embed_documents([chunk.page_content for chunk in batch])
    return vectors


def embed_question(question):
    """Return the vector to search with. Only questions get this prefix, not chunks."""
    task = "Given a question, retrieve regulation and guidance passages that answer it"
    return _embeddings().embed_query(f"Instruct: {task}\nQuery:{question}")

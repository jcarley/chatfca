import docx
from docx.table import Table
from langchain_core.documents import Document as TextDocument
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


def split_docs(documents, chunk_size=200, chunk_overlap=20):
    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    docs = text_splitter.split_documents(documents)
    return docs

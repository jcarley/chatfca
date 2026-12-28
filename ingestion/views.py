import hashlib

from django.contrib.auth.decorators import permission_required
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .forms import DocumentForm
from .jobs import queue_document
from .models import Document

can_manage_documents = permission_required(
    "ingestion.manage_documents", raise_exception=True
)


@can_manage_documents
@require_http_methods(["GET", "POST"])
def documents(request):
    """List the documents, or save one uploaded file."""
    if request.method == "GET":
        # Don't load every document's full text for the list.
        documents = Document.objects.defer("content").order_by("-created_at")
        return render(request, "ingestion/documents.html", {"documents": documents})

    form = DocumentForm(request.POST, request.FILES)
    if not form.is_valid():
        error = " ".join(form.errors["file"])
        return JsonResponse({"status": "error", "error": error}, status=400)

    file = form.cleaned_data["file"]
    digest = hashlib.sha256()
    for chunk in file.chunks():
        digest.update(chunk)

    document = form.save(commit=False)
    document.original_name = file.name
    document.sha256 = digest.hexdigest()
    try:
        with transaction.atomic():
            document.save()
    except IntegrityError:
        # The file is written before the row, so remove the copy the unique hash rejected.
        document.file.delete(save=False)
        return JsonResponse({"status": "duplicate"})
    queue_document(document)
    return JsonResponse({"status": "uploaded"}, status=201)


@can_manage_documents
@require_http_methods(["GET", "POST"])
def delete_document(request, pk):
    # Signing in again after a session ends comes back here with a GET: just show the list.
    if request.method == "POST":
        # No 404 if it is already gone, for example when deleted in another tab.
        Document.objects.filter(pk=pk).delete()
    return redirect("ingestion:documents")

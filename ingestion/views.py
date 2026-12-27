import hashlib

from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from .forms import DocumentForm
from .jobs import queue_document


@require_http_methods(["GET", "POST"])
def upload(request):
    if request.method == "GET":
        return render(request, "ingestion/upload.html")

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

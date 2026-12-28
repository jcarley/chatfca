from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import Truncator
from django.views.decorators.http import require_http_methods, require_POST

from .forms import MessageForm, RenameForm
from .models import Message
from .services import stream_answer


@require_http_methods(["GET", "HEAD", "POST"])
def index(request, pk=None):
    """Show a chat (a new one without pk), or answer a message sent to it."""
    chat = get_object_or_404(request.user.chats, pk=pk) if pk else None
    if request.method == "POST":
        return _answer(request, chat)

    fields = ["role", "content", "sources", "complete"]
    return render(
        request,
        "chat/index.html",
        {
            "chat": chat,
            "chats": request.user.chats.all(),
            "chat_messages": list(chat.messages.values(*fields)) if chat else [],
        },
    )


def _answer(request, chat):
    form = MessageForm(request.POST)
    if not form.is_valid():
        error = " ".join(form.errors["message"])
        return JsonResponse({"error": error}, status=400)

    content = form.cleaned_data["message"]
    with transaction.atomic():
        if chat is None:
            title = Truncator(" ".join(content.split())).chars(80)
            chat = request.user.chats.create(title=title)
        else:
            chat.save(update_fields=["updated_at"])  # moves it to the top of the list
        question = chat.messages.create(
            role=Message.Role.USER, content=content, complete=True
        )
        answer = chat.messages.create(role=Message.Role.ASSISTANT)
    return StreamingHttpResponse(
        stream_answer(question, answer),
        content_type="application/x-ndjson",
        headers={"Cache-Control": "no-store"},
    )


@require_POST
def rename(request, pk):
    chat = get_object_or_404(request.user.chats, pk=pk)
    form = RenameForm(request.POST, instance=chat)
    if not form.is_valid():
        return HttpResponseBadRequest(" ".join(form.errors["title"]))
    # Without updated_at, so renaming doesn't move the chat up the list.
    chat.save(update_fields=["title"])
    return redirect(chat)


@require_POST
def delete(request, pk):
    # No 404 if it is already gone, for example when deleted in another tab.
    request.user.chats.filter(pk=pk).delete()
    return redirect("chat:index")

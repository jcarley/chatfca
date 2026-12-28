import json
import re
import uuid

import pytest
from django.urls import reverse
from langchain_core.messages import AIMessage, AIMessageChunk

from chat.models import Chat, Message
from chat.services import stream_answer

pytestmark = pytest.mark.django_db

CHUNKS = [
    {"source": "part603.pdf", "page": 3, "text": "Appeal within 30 days."},
    {"source": "notice.docx", "text": "A notice."},
]


class FakeModel:
    """Stands in for ChatOllama and records what it was asked."""

    def __init__(self):
        self.prompts = []
        self.rewrites = []
        self.reply = ["Within ", "30 days [1]."]
        self.error = None
        self.done_reason = "stop"
        self.rewrite_done_reason = "stop"

    def __call__(self, **options):
        return self

    def invoke(self, messages):
        self.rewrites.append(messages)
        return AIMessage(
            "rewritten question",
            response_metadata={"done_reason": self.rewrite_done_reason},
        )

    def stream(self, messages):
        self.prompts.append(messages)
        for text in self.reply:
            yield AIMessageChunk(text)
        if self.error:
            raise self.error
        yield AIMessageChunk("", response_metadata={"done_reason": self.done_reason})


@pytest.fixture(autouse=True)
def model(monkeypatch):
    model = FakeModel()
    monkeypatch.setattr("chat.services.ChatOllama", model)
    return model


@pytest.fixture(autouse=True)
def searches(monkeypatch):
    """Record searches instead of using Ollama and Qdrant."""
    searches = []

    def search(question, vector):
        searches.append(question)
        return CHUNKS

    monkeypatch.setattr("chat.services.embed_question", lambda question: [1.0])
    monkeypatch.setattr("chat.services.search_chunks", search)
    return searches


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user("user@example.com")


@pytest.fixture
def client(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def chat(user):
    chat = user.chats.create(title="Appeals")
    chat.messages.create(role="user", content="How do I appeal?", complete=True)
    chat.messages.create(role="assistant", content="In writing [1, 2].", complete=True)
    return chat


def send(client, message, chat=None):
    url = chat.get_absolute_url() if chat else reverse("chat:index")
    return client.post(url, {"message": message})


def events(response):
    return [json.loads(line) for line in response.getvalue().splitlines()]


def test_opening_the_page_creates_no_chat(client):
    response = client.get(reverse("chat:index"))

    assert response.status_code == 200
    assert "No past chats yet" in response.text
    assert not Chat.objects.exists()


def test_first_message_starts_a_chat_and_streams_the_answer(client, model, searches):
    received = events(send(client, "How long do I\nhave to appeal?"))

    chat = Chat.objects.get()
    assert [event["type"] for event in received] == [
        "start",
        "sources",
        "text",
        "text",
        "done",
    ]
    assert received[0]["url"] == chat.get_absolute_url()
    assert chat.title == received[0]["title"] == "How long do I have to appeal?"

    question, answer = chat.messages.all()
    assert question.role == Message.Role.USER
    assert question.content == "How long do I\nhave to appeal?"
    assert answer.role == Message.Role.ASSISTANT
    assert answer.content == "Within 30 days [1]."
    assert answer.complete
    assert answer.sources == received[1]["sources"]
    assert [source["page"] for source in answer.sources] == [3, None]

    assert searches == [question.content]
    assert not model.rewrites
    _, prompt = model.prompts[0][-1]
    assert "[1] part603.pdf, page 3\nAppeal within 30 days." in prompt
    assert "[2] notice.docx\n" in prompt


def test_follow_up_continues_the_chat(client, chat, model, searches):
    events(send(client, "What about its deadline?", chat))

    assert Chat.objects.get() == chat
    assert chat.messages.count() == 4
    assert searches == ["rewritten question"]
    # The rewrite gets a transcript, not messages it could continue by answering.
    [(_, (role, transcript))] = model.rewrites
    assert role == "human"
    assert "User: How do I appeal?" in transcript
    assert transcript.endswith("Last message: What about its deadline?")
    # The model sees the earlier messages, without their old citation numbers.
    assert model.prompts[0][1:3] == [("human", "How do I appeal?"), ("ai", "In writing.")]
    assert model.prompts[0][-1][1].endswith("Question: What about its deadline?")


def test_only_recent_messages_are_sent_to_the_model(client, chat, model):
    for number in range(6):
        chat.messages.create(role="user", content=f"Question {number}", complete=True)

    events(send(client, "Next?", chat))

    history = [text for _, text in model.prompts[0][1:-1]]
    assert history == ["Question 2", "Question 3", "Question 4", "Question 5"]


def test_stopping_keeps_the_partial_answer(chat):
    question = chat.messages.create(role="user", content="Why?", complete=True)
    answer = chat.messages.create(role="assistant")
    stream = stream_answer(question, answer)
    for _ in range(3):  # start, sources and the first text
        next(stream)
    stream.close()  # as the server does when the browser disconnects

    answer.refresh_from_db()
    assert answer.content == "Within "
    assert answer.sources
    assert not answer.complete


def test_model_failure_is_reported_and_keeps_the_partial_answer(client, model):
    model.error = ConnectionError("secret-host refused")

    last = events(send(client, "How do I appeal?"))[-1]

    assert last["type"] == "error"
    assert "secret-host" not in last["error"]
    answer = Message.objects.get(role="assistant")
    assert answer.content == "Within 30 days [1]."
    assert not answer.complete


def test_cut_off_answer_is_incomplete(client, model):
    model.done_reason = "length"

    assert events(send(client, "How do I appeal?"))[-1]["type"] == "error"
    assert not Message.objects.get(role="assistant").complete


def test_no_search_results_skips_the_model(client, model, monkeypatch):
    monkeypatch.setattr("chat.services.search_chunks", lambda question, vector: [])

    assert events(send(client, "How do I appeal?"))[-1]["type"] == "done"
    assert not model.prompts
    assert "couldn't find" in Message.objects.get(role="assistant").content


def test_chat_deleted_while_answering_stays_deleted(client):
    response = send(client, "How do I appeal?")
    stream = iter(response)
    next(stream)
    Chat.objects.all().delete()
    list(stream)

    assert not Chat.objects.exists()
    assert not Message.objects.exists()


@pytest.mark.parametrize("message", ["", "  \n ", "a" * 4001])
def test_invalid_message_is_rejected(client, message):
    response = send(client, message)

    assert response.status_code == 400
    assert response.json()["error"]
    assert not Chat.objects.exists()


def test_line_breaks_count_as_one_character(client):
    # Browsers send them as "\r\n".
    assert send(client, "a" * 3998 + "\r\nb").status_code == 200
    assert Message.objects.get(role="user").content == "a" * 3998 + "\nb"


def test_long_first_message_gets_a_short_title(client):
    send(client, "word " * 100)

    title = Chat.objects.get().title
    assert len(title) == 80
    assert title.endswith("…")


def test_empty_answer_is_reported(client, model):
    model.reply = []

    assert events(send(client, "How do I appeal?"))[-1]["type"] == "error"
    assert not Message.objects.get(role="assistant").complete


def test_cut_off_rewrite_is_not_searched(client, chat, model, searches):
    model.rewrite_done_reason = "length"

    events(send(client, "A very long follow-up", chat))

    assert searches == ["A very long follow-up"]


def test_saved_chat_shows_its_messages(client, chat):
    text = client.get(chat.get_absolute_url()).text

    saved = re.search(r'<script id="saved-messages"[^>]*>(.*?)</script>', text)[1]
    assert [message["content"] for message in json.loads(saved)] == [
        "How do I appeal?",
        "In writing [1, 2].",
    ]


def test_messages_cannot_break_out_of_the_page(client, chat):
    chat.messages.create(role="user", content="</script><img src=x onerror=alert(1)>")

    assert "<img src=x" not in client.get(chat.get_absolute_url()).text


def test_latest_chat_is_listed_first(client, chat):
    chat.user.chats.create(title="Newer chat")
    events(send(client, "One more thing", chat))

    text = client.get(reverse("chat:index")).text
    assert text.index("Appeals") < text.index("Newer chat")


def test_rename(client, chat):
    url = reverse("chat:rename", args=[chat.pk])
    updated_at = chat.updated_at

    assert client.post(url, {"title": "Record appeals"}).url == chat.get_absolute_url()
    assert client.post(url, {"title": " "}).status_code == 400
    assert client.get(url).status_code == 405

    chat.refresh_from_db()
    assert chat.title == "Record appeals"
    assert chat.updated_at == updated_at


def test_delete(client, chat):
    url = reverse("chat:delete", args=[chat.pk])

    assert client.get(url).status_code == 405
    for _ in range(2):  # the second time, it is already gone
        assert client.post(url).url == reverse("chat:index")

    assert not Message.objects.exists()


def test_unknown_chat_is_not_found(client):
    url = reverse("chat:detail", args=[uuid.uuid7()])

    assert client.get(url).status_code == 404
    assert client.post(url, {"message": "Hello"}).status_code == 404


def test_signed_out_requests_go_to_sign_in(client, chat):
    client.logout()
    login = reverse("accounts:login")

    for url in [reverse("chat:index"), chat.get_absolute_url()]:
        assert client.get(url).url == f"{login}?next={url}"
        assert client.post(url, {"message": "Hello"}).url == f"{login}?next={url}"
    for name in ["chat:rename", "chat:delete"]:
        url = reverse(name, args=[chat.pk])
        assert client.post(url, {"title": "Changed"}).url == f"{login}?next={url}"

    chat.refresh_from_db()
    assert chat.title == "Appeals"
    assert chat.messages.count() == 2


@pytest.mark.parametrize("is_superuser", [False, True])
def test_chats_are_private_to_their_owner(
    client, chat, django_user_model, is_superuser
):
    client.force_login(
        django_user_model.objects.create_user(
            "other@example.com", is_superuser=is_superuser
        )
    )

    assert "Appeals" not in client.get(reverse("chat:index")).text
    assert client.get(chat.get_absolute_url()).status_code == 404
    assert send(client, "Hello", chat).status_code == 404
    rename = reverse("chat:rename", args=[chat.pk])
    assert client.post(rename, {"title": "Changed"}).status_code == 404
    client.post(reverse("chat:delete", args=[chat.pk]))

    chat.refresh_from_db()
    assert chat.title == "Appeals"
    assert chat.messages.count() == 2


def test_navbar_marks_chat_on_every_chat_page(client, chat):
    for url in [reverse("chat:index"), chat.get_absolute_url()]:
        text = client.get(url).text
        [current] = re.findall(r'<a class="nav-link active" aria-current="page"[^>]*>Chat<', text)
        assert f'href="{reverse("chat:index")}"' in current

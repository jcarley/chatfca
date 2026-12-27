import re

from django.urls import reverse


def test_chat_page_loads_with_input_disabled(client):
    response = client.get(reverse("chat:index"))

    assert response.status_code == 200
    [message] = re.findall(r'<input[^>]* id="message"[^>]*>', response.text)
    assert "disabled" in message


def test_chat_page_does_not_accept_messages(client):
    assert client.post(reverse("chat:index")).status_code == 405


def test_navbar_marks_the_current_page(client):
    response = client.get(reverse("chat:index"))

    [current] = re.findall(r'<a [^>]*aria-current="page"[^>]*>', response.text)
    assert f'href="{reverse("chat:index")}"' in current

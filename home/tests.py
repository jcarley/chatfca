import pytest
from django.contrib.auth.models import Group
from django.urls import reverse


def test_home_page_is_public(client):
    response = client.get("/")

    assert response.status_code == 200
    assert f'href="{reverse("accounts:login")}"' in response.text
    assert f'href="{reverse("chat:index")}"' in response.text
    assert reverse("ingestion:documents") not in response.text


@pytest.mark.django_db
def test_documents_links_need_the_permission(client, django_user_model):
    user = django_user_model.objects.create_user("user@example.com")
    client.force_login(user)
    link = f'href="{reverse("ingestion:documents")}"'

    assert link not in client.get("/").text

    user.groups.add(Group.objects.get(name="Document managers"))
    assert client.get("/").text.count(link) == 2  # the navbar and the card

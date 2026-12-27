from django.urls import reverse


def test_home_page_links_to_chat_and_documents(client):
    response = client.get("/")

    assert response.status_code == 200
    content = response.text.split("<main")[1]  # the navbar has the same links
    assert f'href="{reverse("chat:index")}"' in content
    assert f'href="{reverse("ingestion:documents")}"' in content

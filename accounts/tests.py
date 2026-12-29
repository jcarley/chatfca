from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from axes.models import AccessAttempt
from django.db import connection
from django.db.models import F, Sum
from django.test import Client
from django.urls import reverse

pytestmark = pytest.mark.django_db

PASSWORD = "correct-horse-battery"


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user("Jo@Example.com", PASSWORD)


def sign_in(client, email, password=PASSWORD, **data):
    data = {"username": email, "password": password, **data}
    return client.post(reverse("accounts:login"), data)


def add_user(admin_client, email):
    return admin_client.post(
        reverse("admin:accounts_user_add"),
        {
            "email": email,
            "usable_password": "true",
            "password1": PASSWORD,
            "password2": PASSWORD,
        },
    )


@pytest.mark.parametrize("email", ["jo@example.com", "JO@example.COM"])
def test_sign_in_ignores_case(client, user, email):
    assert sign_in(client, email).url == reverse("chat:index")
    assert client.session["_auth_user_id"] == str(user.pk)


def test_sign_in_returns_to_the_requested_page(client, user):
    page = reverse("accounts:password_change")

    assert f'value="{page}"' in client.get(f"{reverse('accounts:login')}?next={page}").text
    assert sign_in(client, user.email, next=page).url == page


def test_wrong_password_is_rejected(client, user):
    response = sign_in(client, user.email, "wrong")

    assert "Please enter a correct email address and password" in response.text
    assert "_auth_user_id" not in client.session


def fail_sign_in(client, email, times):
    for _ in range(times):
        response = sign_in(client, email, "wrong")
    return response


def test_too_many_failures_block_the_email(client, user, django_user_model):
    other = django_user_model.objects.create_user("other@example.com", PASSWORD)

    assert fail_sign_in(client, user.email, 4).status_code == 200
    response = fail_sign_in(client, "JO@example.com", 1)
    assert response.status_code == 429
    assert "wait up to 15 minutes" in response.text

    elsewhere = Client(REMOTE_ADDR="203.0.113.9", HTTP_USER_AGENT="Other browser")
    for blocked in [client, elsewhere]:
        assert sign_in(blocked, "Jo@Example.com").status_code == 429
        assert "_auth_user_id" not in blocked.session
    assert sign_in(client, other.email).status_code == 302


def test_failures_from_many_places_add_up(user):
    for n in range(5):
        response = sign_in(Client(REMOTE_ADDR=f"203.0.113.{n}"), user.email, "wrong")

    assert response.status_code == 429


def test_unknown_emails_are_blocked_too(client):
    assert fail_sign_in(client, "nobody@example.com", 4).status_code == 200
    assert fail_sign_in(client, "nobody@example.com", 1).status_code == 429


def test_block_ends_even_if_someone_kept_trying(client, user):
    def pass_time(minutes):
        AccessAttempt.objects.update(
            attempt_time=F("attempt_time") - timedelta(minutes=minutes)
        )

    fail_sign_in(client, user.email, 5)
    pass_time(14)
    assert fail_sign_in(client, user.email, 1).status_code == 429
    pass_time(2)
    assert sign_in(client, user.email).status_code == 302


def test_signing_in_clears_earlier_failures(client, user):
    for _ in range(2):
        fail_sign_in(client, user.email, 4)
        assert sign_in(client, user.email).status_code == 302
        client.logout()


def test_block_covers_the_admin(client, django_user_model):
    admin = django_user_model.objects.create_superuser("admin@example.com", PASSWORD)
    data = {"username": admin.email, "password": PASSWORD}
    fail_sign_in(client, admin.email, 5)

    assert client.post(reverse("admin:login"), data).status_code == 429
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db(transaction=True)  # so the threads see each other's rows
@pytest.mark.parametrize("page", ["accounts:login", "admin:login"])
def test_simultaneous_guesses_do_not_exceed_the_limit(page, user):
    def guess(n):
        try:
            data = {"username": user.email, "password": "wrong"}
            return Client().post(reverse(page), data).status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(20) as pool:
        statuses = list(pool.map(guess, range(20)))

    # Refused attempts aren't recorded, so this is how many passwords were checked.
    checked = AccessAttempt.objects.aggregate(n=Sum("failures_since_start"))["n"]
    assert checked == 5
    assert statuses.count(429) == 16  # the fifth failure and the 15 refused


def test_deactivating_a_user_removes_access(client, user):
    sign_in(client, user.email)
    user.is_active = False
    user.save()

    assert client.get(reverse("chat:index")).status_code == 302
    assert sign_in(client, user.email).status_code == 200  # the form again


def test_sign_out(client, user):
    client.force_login(user)

    assert client.post(reverse("accounts:logout")).url == reverse("home:index")
    assert client.get(reverse("chat:index")).status_code == 302
    # Again, from a tab that was still open.
    assert client.post(reverse("accounts:logout")).url == reverse("home:index")


def test_change_password(client, user):
    client.force_login(user)
    url = reverse("accounts:password_change")
    new = "another-long-password"
    data = {"old_password": PASSWORD, "new_password1": new, "new_password2": new}

    wrong = client.post(url, {**data, "old_password": "wrong"})
    assert "Your old password was entered incorrectly" in wrong.text

    response = client.post(url, data, follow=True)
    assert "Password changed" in response.text  # and still signed in
    user.refresh_from_db()
    assert user.check_password(new)


def test_user_added_in_the_admin_can_only_chat(admin_client, client):
    response = add_user(admin_client, "New@Example.com")
    assert response.status_code == 302
    assert admin_client.get(response.url).status_code == 200  # the change form
    listing = admin_client.get(reverse("admin:accounts_user_changelist"))
    assert "new@example.com" in listing.text

    sign_in(client, "new@example.com")
    assert client.get(reverse("chat:index")).status_code == 200
    response = client.get(reverse("ingestion:documents"))
    assert response.status_code == 403
    assert "You don't have access to this page" in response.text
    assert client.get(reverse("admin:index")).status_code == 302


def test_admin_rejects_the_same_email_in_another_case(
    admin_client, user, django_user_model
):
    response = add_user(admin_client, "JO@EXAMPLE.COM")

    assert "A user with that email address already exists." in response.text
    assert django_user_model.objects.filter(email__iexact=user.email).count() == 1


def test_deleting_a_user_does_not_show_their_chats(
    admin_client, user, django_user_model
):
    chat = user.chats.create(title="Private title")
    chat.messages.create(role="user", content="Private question")
    listing = reverse("admin:accounts_user_changelist")
    selected = {"action": "delete_selected", "_selected_action": user.pk}

    for response in [
        admin_client.get(reverse("admin:accounts_user_delete", args=[user.pk])),
        admin_client.post(listing, selected),
    ]:
        assert "Are you sure" in response.text
        assert user.email in response.text
        assert "Private" not in response.text

    admin_client.post(listing, {**selected, "post": "yes"})
    assert not django_user_model.objects.filter(pk=user.pk).exists()

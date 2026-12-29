from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.db import connection, transaction


class OneAtATimeMixin:
    """Handles sign-ins for the same email one at a time.

    Otherwise guesses sent together are all checked before any failure is counted.
    """

    def clean(self):
        email = get_user_model().objects.normalize_email(
            self.cleaned_data.get("username")
        )
        with transaction.atomic():
            with connection.cursor() as cursor:
                # Released when the transaction ends.
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [email]
                )
            try:
                return super().clean()
            except ValidationError as e:
                error = e
        # Raised out here, because inside it would undo the recorded failure.
        raise error


class SignInForm(OneAtATimeMixin, AuthenticationForm):
    pass


class AdminSignInForm(OneAtATimeMixin, AdminAuthenticationForm):
    pass

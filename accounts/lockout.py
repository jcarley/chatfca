from django.contrib.auth import get_user_model


def get_email(request, credentials):
    """The email failed sign-ins are counted under, so changing its case doesn't help."""
    return get_user_model().objects.normalize_email(credentials["username"])

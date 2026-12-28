from django import forms

from .models import Chat


class MessageField(forms.CharField):
    def to_python(self, value):
        # Browsers send line breaks as "\r\n" but count them as one character.
        return super().to_python(value).replace("\r\n", "\n")


class MessageForm(forms.Form):
    message = MessageField(max_length=4000)


class RenameForm(forms.ModelForm):
    class Meta:
        model = Chat
        fields = ["title"]

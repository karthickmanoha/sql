from django import forms


class ParticipantStartForm(forms.Form):
    """Form collecting participant display name before starting an examination."""

    full_name = forms.CharField(
        max_length=150,
        min_length=2,
        strip=True,
        label="Your Name",
        widget=forms.TextInput(
            attrs={
                "class": "form-control form-control-lg",
                "placeholder": "Enter your full name (e.g., Arun Kumar)",
                "autocomplete": "name",
                "autofocus": True,
            }
        ),
        error_messages={
            "required": "Please enter your name to start the examination.",
            "min_length": "Name must be at least 2 characters long.",
        },
    )

    def clean_full_name(self) -> str:
        name = " ".join(self.cleaned_data["full_name"].split())
        if len(name) < 2:
            raise forms.ValidationError("Name must be at least 2 characters long.")
        return name

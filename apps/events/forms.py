"""Forms for event creation, editing, and guest passcode verification."""

from django import forms

from .models import Event


class EventForm(forms.ModelForm):
    """Admin form for creating and configuring an event."""

    access_code = forms.CharField(
        required=False,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={
                "class": "form-control",
                "placeholder": "Enter event passcode (leave blank to keep existing)",
                "autocomplete": "new-password",
            },
        ),
        help_text="Required for Passcode Protected events. Stored securely as a salted hash.",
    )

    class Meta:
        model = Event
        fields = (
            "name",
            "event_date",
            "location",
            "description",
            "status",
            "access_mode",
            "allow_customer_search",
            "allow_customer_downloads",
            "require_biometric_consent",
            "consent_notice",
        )
        widgets = {
            "name": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "e.g., Annual Tech Summit 2026"}
            ),
            "event_date": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "location": forms.TextInput(
                attrs={"class": "form-control", "placeholder": "City, Venue"}
            ),
            "description": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "status": forms.Select(attrs={"class": "form-select"}),
            "access_mode": forms.Select(attrs={"class": "form-select"}),
            "allow_customer_search": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "allow_customer_downloads": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "require_biometric_consent": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "consent_notice": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
        }

    def clean_access_code(self) -> str:
        return self.cleaned_data.get("access_code", "").strip()

    def clean(self):
        cleaned_data = super().clean()
        access_mode = cleaned_data.get("access_mode")
        access_code = cleaned_data.get("access_code", "")

        if access_mode == Event.AccessMode.PASSCODE:
            has_existing_hash = bool(
                self.instance and self.instance.pk and self.instance.access_code_hash
            )
            if not access_code and not has_existing_hash:
                self.add_error(
                    "access_code",
                    "Please provide a passcode (minimum 4 characters) "
                    "for a passcode-protected event.",
                )
            elif access_code and len(access_code) < 4:
                self.add_error(
                    "access_code",
                    "Event passcode must be at least 4 characters long.",
                )

        if not cleaned_data.get("require_biometric_consent"):
            self.add_error(
                "require_biometric_consent",
                "Explicit biometric consent is required by platform privacy policy.",
            )
        return cleaned_data

    def save(self, commit: bool = True) -> Event:
        event = super().save(commit=False)
        raw_code = self.cleaned_data.get("access_code", "")
        if raw_code:
            event.set_access_code(raw_code)
        elif event.access_mode != Event.AccessMode.PASSCODE:
            event.access_code_hash = ""

        if commit:
            event.save()
        return event


class EventPasscodeForm(forms.Form):
    """Guest-facing form to verify event passcode."""

    passcode = forms.CharField(
        max_length=64,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control form-control-lg",
                "placeholder": "Enter event passcode",
            }
        ),
    )

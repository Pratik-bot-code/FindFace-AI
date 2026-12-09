"""Forms for bulk image and ZIP uploads."""

from django import forms
from django.conf import settings


class MultipleFileInput(forms.ClearableFileInput):
    """HTML file input widget supporting multiple file selection."""

    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    """Form field validating a list of uploaded files."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_file_clean = super().clean
        if not data:
            return []
        if isinstance(data, (list, tuple)):
            return [single_file_clean(d, initial) for d in data]
        return [single_file_clean(data, initial)]


class BulkPhotoUploadForm(forms.Form):
    """Accepts multiple JPG/JPEG/PNG/WEBP images or a ZIP archive."""

    files = MultipleFileField(
        required=False,
        widget=MultipleFileInput(
            attrs={
                "class": "form-control",
                "accept": ".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp",
                "multiple": True,
            }
        ),
    )
    zip_file = forms.FileField(
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "form-control",
                "accept": ".zip,application/zip",
            }
        ),
    )

    def clean(self):
        cleaned = super().clean()
        files = cleaned.get("files") or []
        zip_file = cleaned.get("zip_file")

        if not files and not zip_file:
            raise forms.ValidationError(
                "Please select one or more image files or upload a ZIP archive."
            )

        if files and zip_file:
            raise forms.ValidationError(
                "Please upload either individual image files or a ZIP archive in one batch."
            )

        if zip_file and zip_file.size > settings.MAX_ZIP_UPLOAD_BYTES:
            raise forms.ValidationError(
                f"ZIP archive exceeds maximum size of {settings.MAX_ZIP_UPLOAD_MB} MB."
            )

        return cleaned

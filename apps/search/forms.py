"""Forms for customer selfie upload and camera capture."""

import base64
import binascii

from django import forms
from django.conf import settings


class SelfieSearchForm(forms.Form):
    """Validates either an uploaded selfie file or WebRTC camera capture + consent."""

    selfie_file = forms.FileField(
        required=False,
        widget=forms.ClearableFileInput(
            attrs={
                "class": "form-control",
                "accept": ".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp",
            }
        ),
    )
    camera_data_url = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )
    consent_granted = forms.BooleanField(
        required=True,
        error_messages={
            "required": "You must explicitly consent to temporary biometric processing to search."
        },
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def clean(self):
        cleaned = super().clean()
        selfie_file = cleaned.get("selfie_file")
        camera_data_url = (cleaned.get("camera_data_url") or "").strip()

        if not selfie_file and not camera_data_url:
            raise forms.ValidationError(
                "Please upload a selfie image or capture one with your camera."
            )

        if selfie_file:
            if selfie_file.size > settings.SELFIE_MAX_UPLOAD_BYTES:
                raise forms.ValidationError(
                    f"Selfie exceeds maximum size of {settings.SELFIE_MAX_UPLOAD_MB} MB."
                )
            cleaned["raw_selfie_bytes"] = selfie_file.read()
        else:
            cleaned["raw_selfie_bytes"] = self._decode_camera_data_url(camera_data_url)
            if len(cleaned["raw_selfie_bytes"]) > settings.SELFIE_MAX_UPLOAD_BYTES:
                raise forms.ValidationError(
                    f"Captured selfie exceeds maximum size of {settings.SELFIE_MAX_UPLOAD_MB} MB."
                )
        return cleaned

    @staticmethod
    def _decode_camera_data_url(data_url: str) -> bytes:
        if ";base64," not in data_url:
            raise forms.ValidationError("Invalid camera capture payload.")
        header, b64_data = data_url.split(";base64,", 1)
        if not header.startswith("data:image/"):
            raise forms.ValidationError("Unsupported camera capture image format.")
        try:
            return base64.b64decode(b64_data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise forms.ValidationError("Corrupted camera capture payload.") from exc

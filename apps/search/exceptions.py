"""Exceptions for customer selfie validation and search workflow."""


class SelfieValidationError(Exception):
    """Raised when a customer selfie fails image, face count, or quality validation."""

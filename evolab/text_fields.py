"""Validation for bounded user-entered text fields."""


def text_field(value, label, maximum, minimum=0):
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ValueError(f"{label} must be text between {minimum} and {maximum} characters.")
    return " ".join(value.split())

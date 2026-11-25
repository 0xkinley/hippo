"""Select validation messages that are safe to send through the dashboard."""


class PublicValidationError(ValueError):
    """An audited application message built solely from fixed text and trusted metadata."""


def validation_message(error, fallback="Change the input and retry."):
    from .ai_gateway import GatewayRefused

    # Older validators use ValueError both for fixed user guidance and for strings
    # that interpolate filenames, upstream responses, or supplied field values.
    # Only return a literal from the EvoLab function that raised the exception.
    for _ in range(4):
        if isinstance(error, (GatewayRefused, PublicValidationError)):
            return str(error)
        trace = error.__traceback__
        while trace and trace.tb_next:
            trace = trace.tb_next
        if trace and isinstance(error, (ValueError, RuntimeError, TimeoutError)) and len(error.args) == 1:
            frame = trace.tb_frame
            message = error.args[0]
            if (isinstance(message, str) and 0 < len(message) <= 300
                    and frame.f_globals.get("__name__", "").startswith("evolab.")
                    and message in frame.f_code.co_consts):
                return message
        if error.__cause__ is None:
            break
        error = error.__cause__
    return fallback

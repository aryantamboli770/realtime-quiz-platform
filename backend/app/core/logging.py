"""Logging configuration with secret/token redaction."""

import logging
import re


_SENSITIVE_PATTERN = re.compile(
    r"(?i)(token|secret|authorization|password)\s*[:=]\s*[^\s,;\"'}]+"
)


class TokenRedactionFilter(logging.Filter):
    """Scrub accidental token or secret key-value patterns from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", record.msg)
        if record.args:
            redacted_args = []
            for arg in record.args if isinstance(record.args, tuple) else (record.args,):
                if isinstance(arg, str):
                    redacted_args.append(_SENSITIVE_PATTERN.sub(r"\1=[REDACTED]", arg))
                else:
                    redacted_args.append(arg)
            record.args = tuple(redacted_args)
        return True


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logging with token redaction filter."""
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
        )
        root.addHandler(handler)
    root.setLevel(level)
    redaction_filter = TokenRedactionFilter()
    for handler in root.handlers:
        if not any(isinstance(f, TokenRedactionFilter) for f in handler.filters):
            handler.addFilter(redaction_filter)

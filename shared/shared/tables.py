"""Read the bytes of an uploaded file as text."""


class NotText(ValueError):
    """The bytes are not a plain text file."""


def decode(raw: bytes) -> tuple[str, str]:
    """The text, and the name of its encoding."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    if b"\x00" in raw:
        raise NotText
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        return raw.decode("cp874", errors="replace"), "cp874"  # older Thai Windows files

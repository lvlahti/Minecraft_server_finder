"""Java's modified UTF-8 encoding for NBT strings."""


def encode_modified_utf8(value: str) -> bytes:
    utf16 = value.encode("utf-16-le", errors="surrogatepass")
    units = "".join(chr(utf16[i] | utf16[i + 1] << 8) for i in range(0, len(utf16), 2))
    return units.encode("utf-8", errors="surrogatepass").replace(b"\x00", b"\xc0\x80")


def decode_modified_utf8(value: bytes) -> str:
    units = value.replace(b"\xc0\x80", b"\x00").decode("utf-8", errors="surrogatepass")
    return units.encode("utf-16-le", errors="surrogatepass").decode("utf-16-le", errors="surrogatepass")

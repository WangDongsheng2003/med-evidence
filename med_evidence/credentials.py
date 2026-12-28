"""User-scoped Windows credential storage for the local workbench."""
import os
from pathlib import Path
import re
import tempfile

KEY_FILE = Path("local/deepseek.dpapi")
FORMAT = re.compile(r"[a-zA-Z0-9_-]{16,160}")


def _protect(data, *, decrypt=False):
    if os.name != "nt":
        raise OSError("仅 Windows 支持本机密钥存储。")
    import ctypes as ct
    from ctypes import wintypes as wt

    class Blob(ct.Structure):
        _fields_ = [("size", wt.DWORD), ("data", ct.c_void_p)]

    buf = ct.create_string_buffer(data)
    source, target = Blob(len(data), ct.addressof(buf)), Blob()
    api = ct.WinDLL("crypt32", use_last_error=True, winmode=0x800)
    crypt = api.CryptUnprotectData if decrypt else api.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN. Never set LOCAL_MACHINE.
    if not crypt(ct.byref(source), None, None, None, None, 1, ct.byref(target)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(target.data, target.size)
    finally:
        ct.memset(target.data, 0, target.size)
        ct.windll.kernel32.LocalFree(ct.c_void_p(target.data))


def save(key):
    if not FORMAT.fullmatch(key):
        raise ValueError("请检查密钥格式。")
    blob = _protect(key.encode("ascii"))
    if _protect(blob, decrypt=True) != key.encode("ascii"):
        raise OSError("无法验证密钥存储。")
    KEY_FILE.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=KEY_FILE.parent, delete=False) as tmp:
        tmp.write(blob)
    try:
        os.replace(tmp.name, KEY_FILE)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def load():
    try:
        with KEY_FILE.open("rb") as src:
            key = _protect(src.read(4096), decrypt=True).decode("ascii")
        if FORMAT.fullmatch(key):
            return key
    except (OSError, ValueError):
        pass
    return ""


def for_request(request):
    """Only same-origin workbench requests on loopback may use a stored key."""
    host = request.headers.get("host", "")
    if (not request.client or request.client.host not in {"127.0.0.1", "::1"}
            or request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or request.headers.get("x-med-evidence") != "local"
            or request.headers.get("origin") not in (None, f"{request.url.scheme}://{host}")):
        return ""
    return load()


def resolve(request):
    from .deepseek import CloudError
    key = request.headers.get("x-deepseek-key") or for_request(request)
    if not FORMAT.fullmatch(key):
        raise CloudError("请检查 DeepSeek 密钥或重新预览。")
    return key


if __name__ == "__main__":
    import getpass
    import sys

    if not sys.stdin.isatty():
        sys.exit("请在交互式终端中运行。")
    save(getpass.getpass("DeepSeek API key: ").strip())
    print("Saved and verified." if load() else "Unable to read key.")

"""Private bounded note-workflow source and draft file storage."""

from __future__ import annotations

import ctypes
import hashlib
import os
import stat
import subprocess
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path

from .notes import MAX_CONTENT_BYTES, MAX_CONTENT_CHARS, _reparse, _windows_open, validate_note_filename

_FULL_CONTROL = 0x001F01FF
_DACL_SECURITY_INFORMATION = 0x00000004
_OWNER_SECURITY_INFORMATION = 0x00000001
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_OBJECT_INHERIT_ACE = 0x01
_CONTAINER_INHERIT_ACE = 0x02
_SE_DACL_PROTECTED = 0x1000


def _raise_walk_error(error: OSError) -> None:
    raise error


class PrivateWorkflowFiles:
    """Own fixed opaque files and fail closed unless their private ACL is verified."""

    def __init__(self, root: str | Path):
        self.root = Path(os.path.normcase(os.path.abspath(os.fspath(root))))

    @staticmethod
    def _same_object(expected: os.stat_result, actual: os.stat_result) -> bool:
        return (expected.st_dev, expected.st_ino, stat.S_IFMT(expected.st_mode)) == (
            actual.st_dev, actual.st_ino, stat.S_IFMT(actual.st_mode))

    @staticmethod
    def _windows_acl_open(path: Path, expected: os.stat_result, *, directory: bool) -> tuple[int, int]:
        """Open the enumerated object, deny delete/write sharing, and verify its identity."""
        import msvcrt

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        access = 0x00020000 | 0x00040000 | 0x00000080  # READ_CONTROL | WRITE_DAC | READ_ATTRIBUTES
        if directory:
            access |= 0x00000001  # FILE_LIST_DIRECTORY
        flags = 0x00200000 | (0x02000000 if directory else 0)  # OPEN_REPARSE_POINT / BACKUP_SEMANTICS
        handle = create(str(path), access, 0x00000001, None, 3, flags, None)  # share read only
        if handle == wintypes.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error(), "private ACL handle unavailable")
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        except BaseException:
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel.CloseHandle(handle)
            raise
        raw_handle = msvcrt.get_osfhandle(descriptor)
        try:
            opened = os.fstat(descriptor)
            current = path.lstat()
        except BaseException:
            os.close(descriptor)
            raise
        if (_reparse(current) or not PrivateWorkflowFiles._same_object(expected, opened)
                or not PrivateWorkflowFiles._same_object(opened, current)
                or directory != stat.S_ISDIR(opened.st_mode)):
            os.close(descriptor)
            raise OSError("private ACL object changed during open")
        return descriptor, raw_handle

    @staticmethod
    def _walk_windows_tree(root: Path, stack: ExitStack):
        """Enumerate all descendants while pinning every directory and retaining stat snapshots."""
        entries: list[tuple[Path, os.stat_result, bool]] = []
        handles: dict[Path, tuple[int, int]] = {}

        def descend(directory: Path, expected: os.stat_result) -> None:
            fd, handle = PrivateWorkflowFiles._windows_acl_open(directory, expected, directory=True)
            stack.callback(os.close, fd)
            handles[directory] = (fd, handle)
            entries.append((directory, expected, True))
            try:
                with os.scandir(directory) as iterator:
                    children = list(iterator)
            except OSError:
                raise
            for child in children:
                child_path = Path(child.path)
                # pathlib's lstat carries the stable Windows file ID; DirEntry.stat
                # can report zeroed identity fields for ordinary files on Windows.
                info = child_path.lstat()
                if _reparse(info):
                    raise OSError("reparse point in private workflow tree")
                is_directory = stat.S_ISDIR(info.st_mode)
                if not is_directory and not stat.S_ISREG(info.st_mode):
                    raise OSError("unsupported object in private workflow tree")
                if is_directory:
                    descend(child_path, info)
                else:
                    entries.append((child_path, info, False))

        root_info = root.lstat()
        if _reparse(root_info) or not stat.S_ISDIR(root_info.st_mode):
            raise OSError("unsafe private workflow root")
        descend(root, root_info)
        return entries, handles

    @staticmethod
    def _set_windows_dacl(handle: int, allowed_sids: set[str], *, directory: bool) -> None:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)

        class TrusteeW(ctypes.Structure):
            _fields_ = [("pMultipleTrustee", ctypes.c_void_p), ("MultipleTrusteeOperation", wintypes.DWORD),
                ("TrusteeForm", wintypes.DWORD), ("TrusteeType", wintypes.DWORD), ("ptstrName", ctypes.c_void_p)]

        class ExplicitAccessW(ctypes.Structure):
            _fields_ = [("grfAccessPermissions", wintypes.DWORD), ("grfAccessMode", wintypes.DWORD),
                ("grfInheritance", wintypes.DWORD), ("Trustee", TrusteeW)]

        advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        advapi.ConvertStringSidToSidW.restype = wintypes.BOOL
        advapi.SetEntriesInAclW.argtypes = [wintypes.ULONG, ctypes.POINTER(ExplicitAccessW),
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi.SetEntriesInAclW.restype = wintypes.DWORD
        advapi.SetSecurityInfo.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        advapi.SetSecurityInfo.restype = wintypes.DWORD
        inheritance = (_OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE) if directory else 0
        sids: list[ctypes.c_void_p] = []
        acl = ctypes.c_void_p()
        try:
            entries = (ExplicitAccessW * len(allowed_sids))()
            for index, sid in enumerate(sorted(allowed_sids)):
                sid_ptr = ctypes.c_void_p()
                if not advapi.ConvertStringSidToSidW(sid, ctypes.byref(sid_ptr)):
                    raise OSError(ctypes.get_last_error(), "private ACL SID conversion failed")
                sids.append(sid_ptr)
                trustee = TrusteeW(None, 0, 0, 0, sid_ptr)
                entries[index] = ExplicitAccessW(_FULL_CONTROL, 2, inheritance, trustee)  # SET_ACCESS
            result = advapi.SetEntriesInAclW(len(entries), entries, None, ctypes.byref(acl))
            if result != 0 or not acl.value:
                raise OSError(result, "private ACL construction failed")
            result = advapi.SetSecurityInfo(handle, 1,
                _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, acl, None)
            if result != 0:
                raise OSError(result, "private DACL update failed")
        finally:
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.LocalFree.argtypes = [ctypes.c_void_p]
            for sid_ptr in sids:
                kernel.LocalFree(sid_ptr)
            if acl.value:
                kernel.LocalFree(acl)

    @staticmethod
    def _validate_acl_entries(owner_sid: str, allowed_sids: set[str], *, directory: bool,
                              protected: bool, entries: list[tuple[str, int, int]]) -> None:
        flags = (_OBJECT_INHERIT_ACE | _CONTAINER_INHERIT_ACE) if directory else 0
        expected = {(sid, _FULL_CONTROL, flags) for sid in allowed_sids}
        if (not protected or owner_sid not in allowed_sids or len(entries) != len(expected)
                or set(entries) != expected):
            raise OSError("private DACL does not match the approved ACL")

    @staticmethod
    def _verify_windows_dacl_handle(handle: int, allowed_sids: set[str], *, directory: bool) -> None:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        descriptor, dacl, owner = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        advapi.GetSecurityInfo.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi.GetSecurityInfo.restype = wintypes.DWORD
        result = advapi.GetSecurityInfo(handle, 1, _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
            ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if result != 0 or not dacl.value:
            raise OSError(result, "private DACL read failed")
        try:
            control, revision = wintypes.WORD(), wintypes.DWORD()
            advapi.GetSecurityDescriptorControl.argtypes = [ctypes.c_void_p,
                ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
            advapi.GetSecurityDescriptorControl.restype = wintypes.BOOL
            if not advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
                raise OSError("private DACL descriptor verification failed")
            protected = bool(control.value & _SE_DACL_PROTECTED)
            advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
            advapi.ConvertSidToStringSidW.restype = wintypes.BOOL

            def sid_string(sid_ptr: ctypes.c_void_p) -> str:
                result_text = wintypes.LPWSTR()
                if not sid_ptr or not advapi.ConvertSidToStringSidW(sid_ptr, ctypes.byref(result_text)):
                    raise OSError("private ACL SID read failed")
                try:
                    return result_text.value
                finally:
                    kernel.LocalFree(ctypes.cast(result_text, ctypes.c_void_p))

            class AclSizeInformation(ctypes.Structure):
                _fields_ = [("AceCount", wintypes.DWORD), ("AclBytesInUse", wintypes.DWORD),
                    ("AclBytesFree", wintypes.DWORD)]

            info = AclSizeInformation()
            advapi.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                wintypes.DWORD, wintypes.DWORD]
            advapi.GetAclInformation.restype = wintypes.BOOL
            if not advapi.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2):
                raise OSError("private DACL ACE enumeration failed")
            advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
            advapi.GetAce.restype = wintypes.BOOL
            actual = []
            for index in range(info.AceCount):
                ace = ctypes.c_void_p()
                if not advapi.GetAce(dacl, index, ctypes.byref(ace)):
                    raise OSError("private DACL ACE read failed")
                header = ctypes.string_at(ace, 8)
                if header[0] != 0:  # ACCESS_ALLOWED_ACE_TYPE only
                    raise OSError("unexpected private DACL ACE type")
                mask = int.from_bytes(header[4:8], "little")
                sid_ptr = ctypes.c_void_p(ace.value + 8)
                actual.append((sid_string(sid_ptr), mask, header[1]))
            owner_sid = sid_string(owner)
            PrivateWorkflowFiles._validate_acl_entries(owner_sid, allowed_sids, directory=directory,
                protected=protected, entries=actual)
        finally:
            kernel.LocalFree(descriptor)

    @staticmethod
    def _verify_windows_dacl(path: Path, allowed_sids: set[str], *, directory: bool | None = None) -> None:
        info = path.lstat()
        is_directory = stat.S_ISDIR(info.st_mode) if directory is None else directory
        fd, handle = PrivateWorkflowFiles._windows_acl_open(path, info, directory=is_directory)
        try:
            PrivateWorkflowFiles._verify_windows_dacl_handle(handle, allowed_sids, directory=is_directory)
        finally:
            os.close(fd)

    @staticmethod
    def _windows_harden(path: Path) -> None:
        if os.name != "nt":
            return
        try:
            identity = subprocess.run(["whoami.exe", "/user", "/fo", "csv", "/nh"],
                check=True, capture_output=True, text=True, timeout=5).stdout
            sid = identity.rsplit(",", 1)[-1].strip().strip('"')
            if not sid.startswith("S-1-"):
                raise OSError("current Windows SID unavailable")
            allowed = {sid, "S-1-5-18", "S-1-5-32-544"}
            with ExitStack() as stack:
                entries, directory_handles = PrivateWorkflowFiles._walk_windows_tree(path, stack)
                for item, snapshot, is_directory in entries:
                    if is_directory:
                        _, handle = directory_handles[item]
                    else:
                        fd, handle = PrivateWorkflowFiles._windows_acl_open(item, snapshot, directory=False)
                        stack.callback(os.close, fd)
                    current = item.lstat()
                    if _reparse(current) or not PrivateWorkflowFiles._same_object(snapshot, current):
                        raise OSError("private ACL path changed before update")
                    PrivateWorkflowFiles._set_windows_dacl(handle, allowed, directory=is_directory)
                    PrivateWorkflowFiles._verify_windows_dacl_handle(handle, allowed, directory=is_directory)
                    after = item.lstat()
                    opened = os.fstat(directory_handles[item][0] if is_directory else fd)
                    if (_reparse(after) or not PrivateWorkflowFiles._same_object(snapshot, after)
                            or not PrivateWorkflowFiles._same_object(snapshot, opened)):
                        raise OSError("private ACL path changed after update")
        except Exception:
            raise PermissionError("private workflow ACL could not be verified") from None

    @contextmanager
    def guard(self, *, create: bool = False):
        with ExitStack() as stack:
            for part in reversed(self.root.parents):
                info = part.lstat()
                if _reparse(info) or not stat.S_ISDIR(info.st_mode):
                    raise OSError("unsafe private workflow directory")
                descriptor = (_windows_open(part, directory=True) if os.name == "nt" else os.open(
                    part, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)))
                opened = os.fstat(descriptor)
                current = part.lstat()
                if (_reparse(current) or not stat.S_ISDIR(opened.st_mode)
                        or not self._same_object(info, opened) or not self._same_object(opened, current)):
                    os.close(descriptor)
                    raise OSError("private directory changed while opening")
                stack.callback(os.close, descriptor)
            if create:
                try:
                    self.root.mkdir()
                except FileExistsError:
                    pass
            info = self.root.lstat()
            if _reparse(info) or not stat.S_ISDIR(info.st_mode):
                raise OSError("unsafe private workflow directory")
            descriptor = (_windows_open(self.root, directory=True) if os.name == "nt" else os.open(
                self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)))
            opened = os.fstat(descriptor)
            current = self.root.lstat()
            if (_reparse(current) or not stat.S_ISDIR(opened.st_mode)
                    or not self._same_object(info, opened) or not self._same_object(opened, current)):
                os.close(descriptor)
                raise OSError("private directory changed while opening")
            stack.callback(os.close, descriptor)
            if os.name == "nt":
                self._windows_harden(self.root)
            else:
                os.chmod(self.root, 0o700)
                for base, dirs, files in os.walk(self.root, followlinks=False, onerror=_raise_walk_error):
                    for name in dirs + files:
                        child = Path(base) / name
                        info = child.lstat()
                        if _reparse(info):
                            raise OSError("unsafe private workflow child")
                        os.chmod(child, 0o700 if stat.S_ISDIR(info.st_mode) else 0o600)
            yield

    def write_exclusive(self, filename: str, encoded: bytes) -> None:
        if not filename or Path(filename).name != filename:
            raise OSError("invalid opaque filename")
        with self.guard(create=True):
            target = self.root / filename
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
            if os.name != "nt":
                flags |= getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(target, flags, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            if self.read(filename, max_bytes=len(encoded)) != encoded:
                raise OSError("private file readback mismatch")

    def read(self, filename: str, *, max_bytes: int = MAX_CONTENT_BYTES) -> bytes:
        if not filename or Path(filename).name != filename:
            raise OSError("invalid opaque filename")
        with self.guard():
            target = self.root / filename
            before = target.lstat()
            if _reparse(before) or not stat.S_ISREG(before.st_mode):
                raise OSError("unsafe private workflow file")
            fd = _windows_open(target, directory=False) if os.name == "nt" else os.open(
                target, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                opened = os.fstat(stream.fileno())
                current = target.lstat()
                if (not stat.S_ISREG(opened.st_mode)
                        or not self._same_object(before, opened)
                        or _reparse(current)
                        or not self._same_object(opened, current)):
                    raise OSError("private workflow file changed")
                data = stream.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise OSError("private workflow file too large")
            return data


def validate_uploaded_text(filename: object, raw: object) -> tuple[str, str, int, int, str, bool]:
    name = validate_note_filename(filename)
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= MAX_CONTENT_BYTES:
        raise ValueError("workflow_source_invalid")
    bom = raw.startswith(b"\xef\xbb\xbf")
    payload = raw[3:] if bom else raw
    try:
        content = payload.decode("utf-8", errors="strict")
    except UnicodeError:
        raise ValueError("workflow_source_invalid") from None
    if not content or "\0" in content or len(content) > MAX_CONTENT_CHARS:
        raise ValueError("workflow_source_invalid")
    return name, content, len(raw), len(content), hashlib.sha256(raw).hexdigest(), bom

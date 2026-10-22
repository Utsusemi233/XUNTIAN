"""Exact, read-only Windows-original -> packaged-file resolver. No engine patch."""
import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath


class NeededOriginalError(FileNotFoundError):
    pass


def windows_key(value):
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("INVALID_WINDOWS_ORIGINAL_PATH")
    p = PureWindowsPath(value)
    if not p.is_absolute() or not p.drive.endswith(":") or ".." in p.parts:
        raise ValueError("ABSOLUTE_DRIVE_PATH_WITHOUT_TRAVERSAL_REQUIRED")
    return str(p).casefold()


class OriginalPathResolver:
    def __init__(self, seed_root, mapping_file=None):
        self.root = Path(seed_root).resolve(strict=True)
        source = Path(mapping_file) if mapping_file else self.root / "path_mapping.json"
        obj = json.loads(source.read_text(encoding="utf-8-sig"))
        self.entries = {}
        for entry in obj["entries"]:
            key = windows_key(entry["windowsOriginalPath"])
            if key in self.entries and self.entries[key] != entry:
                raise ValueError("CONFLICTING_ORIGINAL_PATH_MAPPING")
            self.entries[key] = entry

    def resolve(self, windows_original_path, expected_sha256=None):
        entry = self.entries.get(windows_key(windows_original_path))
        if entry is None:
            raise NeededOriginalError("NEEDED_ORIGINAL_NOT_IN_SEED: " + windows_original_path)
        relative = PurePosixPath(entry["seedRelativePath"])
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            raise ValueError("UNSAFE_SEED_RELATIVE_PATH")
        target = self.root.joinpath(*relative.parts).resolve(strict=True)
        if not target.is_relative_to(self.root) or not target.is_file():
            raise ValueError("MAPPED_FILE_ESCAPES_SEED_OR_IS_NOT_FILE")
        if expected_sha256 is not None and expected_sha256 != entry["sha256"]:
            raise ValueError("CALLER_HASH_DIFFERS_FROM_MAPPED_ORIGINAL")
        raw = target.read_bytes()
        if len(raw) != entry["bytes"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            raise ValueError("MAPPED_ORIGINAL_BYTES_DIFFER")
        return target

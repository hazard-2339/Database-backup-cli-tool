import hashlib
from datetime import datetime
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from dbbackup.config import BackupType, DbType

MANIFEST_SUFFIX = ".manifest.json"
FORMAT_VERSION = 1
HASH_CHUNK = 1024 * 1024


class ManifestError(Exception):
    """A manifest is missing, unreadable or does not match its backup."""


class Manifest(BaseModel):
    format_version: int = FORMAT_VERSION
    file: str
    db_type: DbType
    database: str
    backup_type: BackupType = BackupType.full
    created: str
    size: int
    sha256: str
    parent: Optional[str] = None
    base_full: Optional[str] = None


def manifest_path(backup_path) -> Path:
    backup_path = Path(backup_path)
    return backup_path.with_name(backup_path.name + MANIFEST_SUFFIX)


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_manifest(backup_path, *, db_type: DbType, database: str,
                   backup_type: BackupType = BackupType.full,
                   parent: Optional[str] = None, base_full: Optional[str] = None) -> Manifest:
    backup_path = Path(backup_path)
    manifest = Manifest(
        file=backup_path.name,
        db_type=db_type,
        database=database,
        backup_type=backup_type,
        created=datetime.now().astimezone().isoformat(timespec="microseconds"),
        size=backup_path.stat().st_size,
        sha256=sha256_file(backup_path),
        parent=parent,
        base_full=base_full,
    )
    target = manifest_path(backup_path)
    partial = target.with_name(target.name + ".partial")
    partial.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    partial.replace(target)
    return manifest


def read_manifest(backup_path) -> Optional[Manifest]:
    path = manifest_path(backup_path)
    if not path.is_file():
        return None
    try:
        return Manifest.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        raise ManifestError(f"The manifest {path.name} cannot be read: {error}") from None


def verify_backup(backup_path, manifest: Optional[Manifest] = None) -> Optional[Manifest]:
    backup_path = Path(backup_path)
    manifest = manifest or read_manifest(backup_path)
    if manifest is None:
        return None
    actual_size = backup_path.stat().st_size
    if actual_size != manifest.size:
        raise ManifestError(
            f"{backup_path.name} is damaged: {actual_size} bytes, the manifest says {manifest.size}."
        )
    if sha256_file(backup_path) != manifest.sha256:
        raise ManifestError(f"{backup_path.name} is damaged: its checksum does not match the manifest.")
    return manifest


def list_manifests(folder, db_type: Optional[DbType] = None,
                   database: Optional[str] = None) -> list:
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = []
    for path in folder.glob("*" + MANIFEST_SUFFIX):
        try:
            manifest = Manifest.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if db_type is not None and manifest.db_type != db_type:
            continue
        if database is not None and manifest.database != database:
            continue
        found.append(manifest)
    # Sort by real time, not by text: the UTC offset in the text can change.
    return sorted(found, key=lambda m: (datetime.fromisoformat(m.created), m.file))g
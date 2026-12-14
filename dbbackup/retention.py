"""Retention: decide which old backups to delete, and delete them safely.

Backups pile up: a nightly backup is 365 files a year. A retention policy says how many to
keep. Mine is "keep the newest N full backups, each with everything that depends on it".

The unit i delete is a CHAIN, never a single file:

    chain 1:  shop_full_1  <-  shop_incremental_2  <-  shop_incremental_3
    chain 2:  shop_full_4  <-  shop_differential_5

Deleting shop_full_1 alone would leave incremental 2 and 3 useless (they cannot be restored
without their full backup), so a chain is kept or deleted as a whole.
"""
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from dbbackup.config import BackupType, DbType
from dbbackup.manifest import Manifest, list_manifests, manifest_path


class RetentionError(Exception):
    """A retention request is invalid. The message is safe to show to the user."""


@dataclass
class Chain:
    """One full backup and every incremental or differential built on it."""
    full: Manifest
    deltas: list = field(default_factory=list)

    @property
    def files(self) -> list:
        """File names in the chain, the full backup first."""
        return [self.full.file] + [m.file for m in self.deltas]

    @property
    def size(self) -> int:
        return self.full.size + sum(m.size for m in self.deltas)


@dataclass
class PrunePlan:
    """What a prune will do (or did): chains to keep, chains to delete, files left alone."""
    keep: list = field(default_factory=list)      # Chain objects, newest first
    delete: list = field(default_factory=list)    # Chain objects, newest first
    orphans: list = field(default_factory=list)   # deltas whose full backup is not in the folder

    @property
    def files_to_delete(self) -> list:
        return [name for chain in self.delete for name in chain.files]

    @property
    def bytes_to_free(self) -> int:
        return sum(chain.size for chain in self.delete)


def group_into_chains(manifests: list):
    """Split one database's manifests into chains. Returns (chains newest first, orphans).

    Every incremental and differential manifest names its chain's root in `base_full`,
    so grouping is a dictionary lookup, not a walk through parent links.
    """
    chains = {}
    for manifest in manifests:
        if manifest.backup_type == BackupType.full:
            chains[manifest.file] = Chain(full=manifest)
    orphans = []
    for manifest in manifests:
        if manifest.backup_type == BackupType.full:
            continue
        chain = chains.get(manifest.base_full)
        if chain is None:
            orphans.append(manifest)  # its full backup was deleted or moved by hand
        else:
            chain.deltas.append(manifest)
    newest_first = sorted(chains.values(),
                          key=lambda c: datetime.fromisoformat(c.full.created), reverse=True)
    return newest_first, orphans


def plan_prune(manifests: list, keep_full: int) -> PrunePlan:
    """Decide what to delete so that only the newest `keep_full` chains remain."""
    if keep_full < 1:
        # Keeping zero would delete every backup: almost certainly a mistake, so refuse it.
        raise RetentionError("--keep-full must be at least 1.")
    chains, orphans = group_into_chains(manifests)
    return PrunePlan(keep=chains[:keep_full], delete=chains[keep_full:], orphans=orphans)


def _delete_backup(folder: Path, name: str) -> None:
    # The backup first, then its manifest: if we stop halfway, a manifest without its file
    # is reported by `verify`, whereas a file without its manifest would be silently ignored.
    (folder / name).unlink(missing_ok=True)
    manifest_path(folder / name).unlink(missing_ok=True)


def prune(folder, keep_full: int, db_type: Optional[DbType] = None,
          database: Optional[str] = None, dry_run: bool = True) -> PrunePlan:
    """Apply the retention policy to one folder. Nothing is deleted when dry_run is True.

    Each database is pruned separately: keeping 2 full backups means 2 for every database
    in the folder, not 2 in total. Only backups with a manifest are considered; any other
    file in the folder is never touched.
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise RetentionError(f"Folder not found: {folder}")

    by_database = {}
    for manifest in list_manifests(folder, db_type, database):
        by_database.setdefault((manifest.db_type, manifest.database), []).append(manifest)

    total = PrunePlan()
    for manifests in by_database.values():
        plan = plan_prune(manifests, keep_full)
        total.keep += plan.keep
        total.delete += plan.delete
        total.orphans += plan.orphans

    if not dry_run:
        for name in total.files_to_delete:
            try:
                _delete_backup(folder, name)
            except OSError as error:
                raise RetentionError(f"Could not delete {name}: {error}") from None
    return total

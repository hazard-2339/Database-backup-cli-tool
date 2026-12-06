from abc import ABC, abstractmethod
from enum import Enum
from pathlib import Path, PurePosixPath


class StorageError(Exception):
    """A storage operation failed. The message is safe to show to the user."""


class StorageType(str, Enum):
    local = "local"
    s3 = "s3"


class Storage(ABC):
    """A place, other than the local disk, where backups can be kept."""

    @abstractmethod
    def check(self) -> None:
        """Fail early if the storage cannot be used (before a long backup starts)."""

    @abstractmethod
    def upload(self, local_path: Path) -> str:
        """Store a backup file. Returns where it was stored."""

    @abstractmethod
    def download(self, key: str, dest_dir: Path) -> Path:
        """Fetch a stored backup into dest_dir. Returns the local file."""


def parse_s3_uri(uri: str):
    rest = uri[len("s3://"):] if uri.startswith("s3://") else ""
    bucket, _, key = rest.partition("/")
    if not bucket or not key:
        raise StorageError(f"Invalid S3 address '{uri}'. Use the form s3://bucket/path/to/file.dump")
    return bucket, key


def _friendly(error: Exception, not_found: str) -> StorageError:
    name = type(error).__name__
    code = getattr(error, "response", {}).get("Error", {}).get("Code", "")
    if name == "NoCredentialsError":
        return StorageError(
            "No AWS credentials found. Set the AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY "
            "environment variables (and AWS_DEFAULT_REGION)."
        )
    if name == "PartialCredentialsError":
        return StorageError(
            "AWS credentials are incomplete: set both AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY."
        )
    if code in ("InvalidAccessKeyId", "SignatureDoesNotMatch"):
        return StorageError("AWS rejected the credentials: check your access key and secret key.")
    if code in ("NoSuchBucket", "404", "NoSuchKey"):
        return StorageError(not_found)
    if code in ("AccessDenied", "403"):
        return StorageError("Access denied: the AWS user is not allowed to use this bucket.")
    if name in ("EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError"):
        return StorageError("Could not reach AWS S3. Check your internet connection and region.")
    return StorageError(f"S3 error: {error}")


class S3Storage(Storage):
    def __init__(self, bucket: str, prefix: str = "", client=None):
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self._client = client

    def _s3(self):
        if self._client is None:
            try:
                import boto3
            except ImportError:
                raise StorageError(
                    "S3 support needs the boto3 library. Install it with: python -m pip install boto3"
                ) from None
            self._client = boto3.client("s3")
        return self._client

    def _bucket_missing(self) -> str:
        return f"Bucket '{self.bucket}' does not exist (or you cannot see it)."

    def check(self) -> None:
        try:
            self._s3().head_bucket(Bucket=self.bucket)
        except StorageError:
            raise
        except Exception as error:
            raise _friendly(error, self._bucket_missing()) from None

    def upload(self, local_path: Path) -> str:
        local_path = Path(local_path)
        key = f"{self.prefix}/{local_path.name}" if self.prefix else local_path.name
        try:
            s3 = self._s3()
            s3.upload_file(str(local_path), self.bucket, key)
            stored_size = s3.head_object(Bucket=self.bucket, Key=key)["ContentLength"]
        except StorageError:
            raise
        except Exception as error:
            raise _friendly(error, self._bucket_missing()) from None
        if stored_size != local_path.stat().st_size:
            raise StorageError(
                f"Upload verification failed: {stored_size} bytes stored, "
                f"{local_path.stat().st_size} expected."
            )
        return f"s3://{self.bucket}/{key}"

    def download(self, key: str, dest_dir: Path) -> Path:
        destination = Path(dest_dir) / PurePosixPath(key).name
        try:
            self._s3().download_file(self.bucket, key, str(destination))
        except StorageError:
            raise
        except Exception as error:
            raise _friendly(
                error, f"'{key}' was not found in bucket '{self.bucket}'."
            ) from None
        return destination


def get_storage(kind: StorageType, bucket: str, prefix: str):
    """Return the storage backend for the chosen type, or None for plain local storage."""
    if kind == StorageType.s3:
        return S3Storage(bucket, prefix)
    return None


def fetch_backup(file: str, tmp_dir) -> str:
    """Return a local path for a backup, downloading it first if it is an s3:// address."""
    if file.startswith("s3://"):
        bucket, key = parse_s3_uri(file)
        return str(S3Storage(bucket).download(key, Path(tmp_dir)))
    return file
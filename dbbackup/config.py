import os
from enum import Enum
from zipfile import Path

from pydantic import BaseModel, Field, model_validator

class DbType(str, Enum):
    postgres = "postgres"
    mysql = "mysql"
    mongodb = "mongodb"
    sqlite = "sqlite"

class BackupType(str, Enum):
    full = "full"
    incremental = "incremental"
    differential = "differential"    


DEFAULT_PORTS = {
    DbType.postgres: 5432,
    DbType.mysql: 3306,
    DbType.mongodb: 27017,
    DbType.sqlite: 0,
}
BACKUP_EXTENSIONS = {
    DbType.postgres: ".dump",
    DbType.sqlite: ".sqlite.gz",
}

class ConnectionConfig(BaseModel):
    db_type: DbType
    host: str = "localhost"
    port: int = Field(default=0, ge=0, le=65535)
    user: str = ""
    password: str = Field(default="", repr=False)
    database: str

    @model_validator(mode="after")
    def apply_default_port(self):
        if self.port == 0:
            self.port = DEFAULT_PORTS[self.db_type]
        return self

    @property
    def is_file_based(self) -> bool:
        
    @property
    def label(self) -> str:
        return Path(self.database).stem if self.is_file_based else self.database        
        return self.db_type == DbType.sqlite


def password_from_env() -> str:
    return os.environ.get("DB_PASSWORD", "")
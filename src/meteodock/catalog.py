"""Versioned consumer interface for published weather products."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol

SCHEMA_VERSION = 1


class ProductReader(Protocol):
    def describe(self) -> dict:
        """Describe the product and its supported selectors."""
        ...

    def write(self, selection: Mapping[str, str], staging: Path) -> dict:
        """Write verified data and return metadata including role-to-basename entries."""
        ...


class Catalog:
    def __init__(self, readers: Mapping[str, ProductReader]):
        self._readers = dict(readers)

    def describe(self) -> dict:
        return {"schema_version": SCHEMA_VERSION,
                "products": {key: reader.describe() for key, reader in self._readers.items()}}

    def export(self, product: str, selection: Mapping[str, str], output: str | Path) -> Path:
        """Publish a self-contained bundle at a new path and return its manifest."""
        if product not in self._readers:
            raise ValueError(f"unknown product {product!r}")
        output = Path(output)
        if output.exists() or output.is_symlink():
            raise FileExistsError(f"export destination already exists: {output}")
        with TemporaryDirectory(prefix=".meteo-export-", dir=output.parent) as tmp:
            staging = Path(tmp) / "bundle"
            staging.mkdir()
            result = self._readers[product].write(selection, staging)
            files = {role: _file(staging, name) for role, name in result.pop("files").items()}
            manifest = {**result, "schema_version": SCHEMA_VERSION, "product": product, "files": files}
            (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n",
                                                   encoding="utf-8")
            if output.exists() or output.is_symlink():
                raise FileExistsError(f"export destination already exists: {output}")
            staging.rename(output)
        return output / "manifest.json"


def _file(staging: Path, name: str) -> dict:
    path = staging / name
    if not name or Path(name).name != name or name == "manifest.json" or path.is_symlink():
        raise ValueError(f"expected a bundle payload basename, got {name!r}")
    checksum = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
            size += len(chunk)
    return {"path": path.name, "sha256": checksum.hexdigest(), "bytes": size}

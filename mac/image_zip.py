"""Copy supported raster assets from a selected ChatGPT ZIP into the local image library."""

from dataclasses import dataclass, field
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from image_library import MAX_IMAGE_BYTES, TYPES, ImageError, asset_row, eligible, image_type, open_image


GIB = 1024 ** 3
MAX_ARCHIVE_BYTES = 16 * GIB
MAX_EXPANDED_BYTES = 32 * GIB
MAX_MEMBERS = 100000
CHUNK_BYTES = 512 * 1024
SOURCE_NAME = "ChatGPT export"
EXTENSIONS = {kind: extension for extension, kind in TYPES.items()}
EXTENSIONS["image/jpeg"] = ".jpg"
NESTED_EXPORT = re.compile(r"(?:conversations|files|chatgpt)(?:[_ -].*)?\.zip", re.I)
ZIP_ERRORS = (BadZipFile, EOFError, NotImplementedError, RuntimeError, ZlibError)


def regular_member(member):
    parts = member.filename.split("/")
    return (
        not any(char in member.orig_filename for char in ("\\", "\x00", ":"))
        and all(part and part != ".." and eligible(part) for part in parts)
        and stat.S_IFMT(member.external_attr >> 16) in (0, stat.S_IFREG)
    )


@dataclass
class ArchiveImages:
    scratch: Path
    images: dict = field(default_factory=dict)
    duplicates: int = 0
    skipped: int = 0
    expanded: int = 0
    members_seen: int = 0

    def copy(self, source, destination, size, prefix=b"", digest=None):
        destination.write(prefix)
        remaining = size - len(prefix)
        self.expanded += size
        if self.expanded > MAX_EXPANDED_BYTES:
            raise ImageError(413, "The export contains more than 32 GiB of image and nested ZIP data.")
        while remaining > 0:
            chunk = source.read(min(remaining, CHUNK_BYTES))
            if not chunk:
                raise BadZipFile("An archive member ended before its declared size.")
            destination.write(chunk)
            if digest is not None:
                digest.update(chunk)
            remaining -= len(chunk)
        if source.read(1):
            raise BadZipFile("An archive member exceeded its declared size.")

    def read(self, archive_file, depth=0):
        with ZipFile(archive_file) as archive:
            self.members_seen += len(archive.infolist())
            if self.members_seen > MAX_MEMBERS:
                raise ImageError(413, "The export has more than 100,000 entries.")
            for member in archive.infolist():
                if member.is_dir():
                    continue
                name = PurePosixPath(member.filename).name
                suffix = PurePosixPath(name).suffix.lower()
                nested = bool(NESTED_EXPORT.fullmatch(name)) and depth < 2
                generic = suffix == ".dat" or (not suffix and name.startswith(("file-", "file_")))
                if not (suffix in TYPES or generic or nested):
                    continue
                limit = MAX_ARCHIVE_BYTES if nested else MAX_IMAGE_BYTES
                if not regular_member(member) or not 0 < member.file_size <= limit:
                    self.skipped += 1
                    continue
                try:
                    with archive.open(member) as contents:
                        if nested:
                            with TemporaryFile(dir=self.scratch) as inner:
                                self.copy(contents, inner, member.file_size)
                                inner.seek(0)
                                self.read(inner, depth + 1)
                        else:
                            self.stage_image(contents, member.file_size, name, suffix)
                except ZIP_ERRORS:
                    self.skipped += 1

    def stage_image(self, contents, size, name, suffix):
        header = contents.read(12)
        kind = image_type(header)
        if kind is None or (suffix in TYPES and TYPES[suffix] != kind):
            self.skipped += 1
            return
        extension = EXTENSIONS[kind]
        digest = sha256(header)
        with NamedTemporaryFile(dir=self.scratch) as staged:
            self.copy(contents, staged, size, prefix=header, digest=digest)
            key = digest.hexdigest() + extension
            if key in self.images:
                self.duplicates += 1
                return
            staged.flush()
            saved_file = self.scratch / key
            os.link(staged.name, saved_file)
        label = name if suffix in TYPES else PurePosixPath(name).stem + extension
        label = "".join(char for char in label if char.isprintable())[:250]
        self.images[key] = (saved_file, label or key)


def import_images(db, data_directory, archive_file):
    with TemporaryDirectory(dir=data_directory, prefix=".image-import-") as scratch:
        result = ArchiveImages(Path(scratch))
        try:
            result.read(archive_file)
        except ZIP_ERRORS as error:
            raise ImageError(400, "This ZIP could not be opened. Select a complete ChatGPT export ZIP.") from error
        if not result.images:
            return {"imported": 0, "duplicates": 0, "skipped": result.skipped}
        return register(db, data_directory.resolve() / "chatgpt-images", result)


def register(db, root, result):
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink() or not root.is_dir() or root.stat().st_mode & 0o077:
        raise ImageError(409, "The app’s image storage must be a private directory.")
    db.execute("BEGIN IMMEDIATE")
    published = []
    duplicates = result.duplicates
    imported = 0
    try:
        db.execute(
            "INSERT INTO image_sources(path,name,managed) VALUES (?,?,1) "
            "ON CONFLICT(path) DO UPDATE SET name=excluded.name, managed=1", (str(root), SOURCE_NAME),
        )
        for key, (staged, name) in result.images.items():
            target = root / key
            try:
                os.link(staged, target)
            except FileExistsError:
                pass
            else:
                published.append(target)
            with open_image(root, target) as (_, info):
                if info.st_size != staged.stat().st_size:
                    raise ImageError(409, "A stored image conflicts with this import.")
                row = asset_row(root, target, name, info)
            exists = db.execute("SELECT 1 FROM image_assets WHERE id=?", (row[0],)).fetchone()
            db.execute(
                "INSERT INTO image_assets(id,path,source,name,modified,size) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET source=excluded.source, modified=excluded.modified, "
                "size=excluded.size, available=1",
                row,
            )
            if exists:
                duplicates += 1
            else:
                imported += 1
        db.commit()
    except Exception:
        db.rollback()
        for target in published:
            target.unlink(missing_ok=True)
        raise
    return {"imported": imported, "duplicates": duplicates, "skipped": result.skipped}

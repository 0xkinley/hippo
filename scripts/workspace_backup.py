"""Operator commands for the 14-day encrypted workspace backup."""
import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import urlsplit


PREFIX = "evolab-daily/"
DAILY_NAME = re.compile(r"evolab-(\d{4}-\d{2}-\d{2})\.tar\.gz\.age")


class BackupError(Exception):
    """An actionable operator message containing no workspace contents."""


def required(name):
    value = os.environ.get(name)
    if not value:
        raise BackupError(f"Set {name}.")
    return value


def aws(*args, json_output=False):
    cmd = ["aws"]
    endpoint = os.environ.get("AWS_ENDPOINT_URL")
    if endpoint:
        if urlsplit(endpoint).scheme != "https" or not urlsplit(endpoint).hostname:
            raise BackupError("AWS_ENDPOINT_URL must use HTTPS.")
        cmd.extend(["--endpoint-url", endpoint])
    if json_output:
        raw = subprocess.check_output([*cmd, *args, "--output", "json"])
        return json.loads(raw) if raw.strip() else None
    subprocess.run([*cmd, *args], check=True)


def expired(name, today):
    match = DAILY_NAME.fullmatch(name)
    if not match:
        return False
    try:
        day = date.fromisoformat(match[1])
    except ValueError:
        return False
    return day <= today - timedelta(days=14)


def prune(local, bucket, today):
    if local is not None:
        for item in local.iterdir():
            if item.is_symlink():
                continue
            if expired(item.name, today) and item.is_file():
                item.unlink()
            # A killed offline publisher can leave a private temporary directory.
            # The publisher lease is held; only our dated staging names qualify.
            pending = re.fullmatch(r"\.evolab-pending-(\d{4}-\d{2}-\d{2})-[a-z0-9_]+", item.name)
            if pending and pending[1] < today.isoformat() and item.is_dir():
                shutil.rmtree(item)
        return
    status = aws("s3api", "get-bucket-versioning", "--bucket", bucket, json_output=True)
    if (status or {}).get("Status"):
        raise BackupError("Use a dedicated, never-versioned backup bucket for 14-day expiry.")
    keys = aws("s3api", "list-objects-v2", "--bucket", bucket, "--prefix", PREFIX,
               "--query", "Contents[].Key", json_output=True)
    for key in keys or []:
        if key.startswith(PREFIX) and expired(key[len(PREFIX):], today):
            aws("s3api", "delete-object", "--bucket", bucket, "--key", key)


@contextmanager
def exclusive(path):
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def workspace_member(member):
    # Returning None for a directory also prunes its children from tarfile's walk.
    if member.isdir() and PurePosixPath(member.name).name == ".aws":
        return None
    if member.name in ("workspace/.backup.lock", "workspace/.backup-publisher.lock") and member.isfile():
        return None
    if not (member.isdir() or member.isfile()):
        raise BackupError("Unsupported link or special file in workspace.")
    return member


def snapshot(root, recipient, encrypted):
    # Writers hold the shared side for each logical operation. A fully parked
    # AI workflow has saved its wait status and reacquires the lease before writing.
    with exclusive(root / ".backup.lock"):
        with subprocess.Popen(["age", "--encrypt", "--recipient", recipient, "--output", str(encrypted)],
                              stdin=subprocess.PIPE) as encrypt:
            try:
                with encrypt.stdin, tarfile.open(fileobj=encrypt.stdin, mode="w|gz") as archive:
                    archive.add(root, arcname="workspace", filter=workspace_member)
            except BaseException:
                encrypt.kill()
                raise
            if encrypt.wait() != 0:
                raise BackupError("Snapshot encryption failed.")


def backup():
    root = Path(required("EVOLAB_ROOT")).resolve(strict=True)
    recipient = required("EVOLAB_BACKUP_RECIPIENT")
    if not root.is_dir() or not recipient.startswith("age1"):
        raise BackupError("Choose a workspace directory and a native age public recipient.")
    local = os.environ.get("EVOLAB_BACKUP_LOCAL_DIR") or None
    bucket = os.environ.get("EVOLAB_BACKUP_BUCKET")
    if bool(local) == bool(bucket):
        raise BackupError("Select exactly one backup destination.")
    if local:
        local = Path(local).resolve()
        if local.is_relative_to(root):
            raise BackupError("Keep the backup destination outside EVOLAB_ROOT.")
        local.mkdir(parents=True, exist_ok=True, mode=0o700)
    elif not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
        raise BackupError("Choose a dedicated S3-compatible bucket name.")

    # Serialize publishers. Only snapshot() blocks the application's writers.
    with exclusive(root / ".backup-publisher.lock"):
        today = datetime.now(timezone.utc).date()
        name = f"evolab-{today}.tar.gz.age"
        prune(local, bucket, today)
        with tempfile.TemporaryDirectory(dir=local, prefix=f".evolab-pending-{today}-") as tmp:
            if Path(tmp).resolve().is_relative_to(root):
                raise BackupError("Keep backup staging outside EVOLAB_ROOT.")
            encrypted = Path(tmp) / name
            snapshot(root, recipient, encrypted)
            if local:
                encrypted.replace(local / name)
            else:
                aws("s3", "cp", str(encrypted), f"s3://{bucket}/{PREFIX}{name}", "--only-show-errors")
    print(f"Published encrypted daily snapshot {name}.")


def unpack(stream, stage):
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        first = True
        for member in archive:
            relative = PurePosixPath(member.name)
            if (not relative.parts or relative.parts[0] != "workspace" or ".." in relative.parts or
                    not (member.isfile() or member.isdir())):
                raise BackupError("Invalid workspace archive member.")
            if first and not (member.isdir() and relative.parts == ("workspace",)):
                raise BackupError("Missing workspace archive root.")
            first = False
            path = stage.joinpath(*relative.parts[1:])
            if path == stage:
                continue
            if member.isdir():
                path.mkdir(mode=0o700)
            else:
                with archive.extractfile(member) as source, path.open("xb") as out:
                    shutil.copyfileobj(source, out)
                path.chmod(0o700 if member.mode & 0o100 else 0o600)
        if first:
            raise BackupError("Empty workspace archive.")


def restore(source, destination):
    identity = required("AGE_IDENTITY_FILE")
    target = Path(destination).absolute()
    if target.exists() or target.is_symlink():
        raise BackupError("Choose a fresh destination that does not already exist.")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "restored"
        stage.mkdir(mode=0o700)
        if source.startswith("s3://"):
            url = urlsplit(source)
            if (url.netloc != required("EVOLAB_BACKUP_BUCKET") or not url.path.startswith("/" + PREFIX)
                    or not DAILY_NAME.fullmatch(url.path[len(PREFIX) + 1:]) or url.query or url.fragment):
                raise BackupError("Choose a daily snapshot in the configured backup bucket.")
            archive = Path(tmp) / "snapshot.age"
            aws("s3", "cp", source, str(archive), "--only-show-errors")
        else:
            archive = Path(source).resolve(strict=True)
        with subprocess.Popen(["age", "--decrypt", "--identity", identity, str(archive)],
                              stdout=subprocess.PIPE) as decrypt:
            try:
                with decrypt.stdout as stream:
                    unpack(stream, stage)
                    # tar's end marker can precede age's final authenticated chunk.
                    while stream.read(1024 * 1024):
                        pass
            except BaseException:
                decrypt.kill()
                raise
            if decrypt.wait() != 0:
                raise BackupError("Backup authentication failed.")
        # mkdir wins exclusive ownership even if two restore jobs raced. Rename
        # only over the fresh empty directory reserved by this process.
        target.mkdir(mode=0o700)
        try:
            stage.replace(target)
        except BaseException:
            target.rmdir()
            raise
    print("Restored the workspace into the requested private directory.")


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("backup")
    restore_cli = commands.add_parser("restore")
    restore_cli.add_argument("archive")
    restore_cli.add_argument("new_directory")
    args = cli.parse_args()
    try:
        if args.action == "backup":
            backup()
        else:
            restore(args.archive, args.new_directory)
    except BackupError as error:
        sys.exit(str(error))
    except (OSError, ValueError, tarfile.TarError, subprocess.SubprocessError) as error:
        sys.exit(f"Backup operation failed ({type(error).__name__}). Check the destination, permissions, age key and storage configuration.")

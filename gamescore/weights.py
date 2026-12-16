"""Explicit, checksummed installer, separate from the MCP tool surface."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

MANIFEST = json.loads(Path(__file__).with_name("weights.json").read_text(encoding="utf-8"))


def matches(path, entry):
    if not path.is_file() or path.is_symlink() or path.stat().st_size != entry["size"]:
        return False
    if "sha256" in entry:
        h = hashlib.sha256()
        expected = entry["sha256"]
    else:
        h = hashlib.sha1(("blob %d\0" % entry["size"]).encode(), usedforsecurity=False)
        expected = entry["git_blob"]
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(data)
    return h.hexdigest() == expected


def install(root, download=False):
    if root.is_symlink():
        raise SystemExit("Expected a real checkpoint directory.")
    root = root.resolve()
    pending = []
    for entry in MANIFEST["files"]:
        target = root / entry["path"]
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            raise SystemExit("Invalid checkpoint path.")
        if target.exists():
            if not matches(target, entry):
                raise SystemExit(f"Existing file differs: {target}. Use a clean directory.")
        else:
            pending.append(entry)
    size = sum(e["size"] for e in pending)
    print(f"{MANIFEST['repo']} @ {MANIFEST['revision']}: {len(pending)} missing, {size:,} bytes.")
    if not pending or not download:
        return
    from huggingface_hub import hf_hub_download
    root.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < size + 512 * 1024**2:
        raise SystemExit("Insufficient space: allow an additional 512 MiB of headroom.")
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        for entry in pending:
            dest = root / entry["path"]
            path = Path(hf_hub_download(repo_id=MANIFEST["repo"], filename=entry["path"],
                        revision=MANIFEST["revision"], token=False, local_dir=scratch))
            if not matches(path, entry):
                raise SystemExit(f"Integrity check failed: {entry['path']}")
            dest.parent.mkdir(exist_ok=True, parents=True)
            if dest.exists() or dest.is_symlink() or not dest.resolve().is_relative_to(root):
                raise SystemExit("Destination changed. Refusing to overwrite.")
            path.rename(dest)
            print(f"Verified {entry['path']}")
    print("Checkpoint bundle verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, required=True, help="ACE-Step checkpoints folder")
    parser.add_argument("--download", action="store_true", help="Download missing files from Hugging Face")
    args = parser.parse_args()
    install(args.dest, args.download)

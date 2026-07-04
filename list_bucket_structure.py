#!/usr/bin/env python3
"""
list_bucket_structure.py -- Dump the full nested key structure of a Cloudflare R2
bucket as plain text.

Walks every object in the bucket (paginated ListObjectsV2) and renders the
"/"-delimited keys as an indented tree, similar to the Unix `tree` command, so
the layout can be reviewed offline from inside a virtualenv without opening the
Cloudflare dashboard.

Required environment variables:
    R2_ACCOUNT_ID           Cloudflare account ID
    R2_ACCESS_KEY_ID        R2 API token key ID
    R2_SECRET_ACCESS_KEY    R2 API token secret
    R2_BUCKET_NAME          R2 bucket name (default target; override with --bucket)

Usage:
    python list_bucket_structure.py
    python list_bucket_structure.py --sizes --modified
    python list_bucket_structure.py --bucket other-bucket --prefix raw/ --output tree.txt
"""

import argparse
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError, NoCredentialsError

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _require(name: str) -> str:
    val = os.environ.get(name, "").strip()
    if not val:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return val


def make_r2():
    return boto3.client(
        "s3",
        endpoint_url=f"https://{_require('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com",
        aws_access_key_id=_require("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=_require("R2_SECRET_ACCESS_KEY"),
        config=Config(signature_version="s3v4"),
        region_name="auto",
    )


def _human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}PB"


def list_objects(r2, bucket: str, prefix: str = ""):
    paginator = r2.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            yield obj


class Node:
    __slots__ = ("children", "size", "modified", "is_file")

    def __init__(self):
        self.children: dict[str, "Node"] = {}
        self.size = None
        self.modified = None
        self.is_file = False


def build_tree(objects) -> Node:
    root = Node()
    for obj in objects:
        parts = obj["Key"].split("/")
        node = root
        for i, part in enumerate(parts):
            node = node.children.setdefault(part, Node())
            if i == len(parts) - 1:
                node.is_file = True
                node.size = obj.get("Size")
                node.modified = obj.get("LastModified")
    return root


def _template(name: str) -> str:
    """Collapse digit runs so programmatically-named siblings share a key,
    e.g. snapshot_082346489951.csv and snapshot_083447126115.csv -> snapshot_#.csv"""
    return re.sub(r"\d+", "#", name)


def _group_files(files: list[tuple[str, "Node"]], threshold: int):
    """Group leaf files by naming template. Groups with >= threshold members are
    collapsed; smaller groups are returned as individual entries."""
    groups: dict[str, list[tuple[str, Node]]] = defaultdict(list)
    order: list[str] = []
    for name, node in files:
        t = _template(name)
        if t not in groups:
            order.append(t)
        groups[t].append((name, node))

    entries = []
    for t in order:
        items = groups[t]
        if len(items) >= threshold:
            entries.append(("group", t, items))
        else:
            for name, node in items:
                entries.append(("file", name, node))
    return entries


def render_tree(node: Node, prefix: str, lines: list[str],
                 show_sizes: bool, show_modified: bool,
                 condense: bool = False, threshold: int = 3) -> None:
    dirs = [(name, child) for name, child in node.children.items()
            if not (child.is_file and not child.children)]
    files = [(name, child) for name, child in node.children.items()
             if child.is_file and not child.children]

    file_entries = _group_files(files, threshold) if condense else \
        [("file", name, child) for name, child in files]
    entries = [("dir", name, child) for name, child in dirs] + file_entries
    entries.sort(key=lambda e: (0 if e[0] == "dir" else 1, e[1].lower()))

    for i, entry in enumerate(entries):
        is_last = i == len(entries) - 1
        connector = "└── " if is_last else "├── "
        child_prefix = prefix + ("    " if is_last else "│   ")

        if entry[0] == "dir":
            _, name, child = entry
            lines.append(f"{prefix}{connector}{name}")
            render_tree(child, child_prefix, lines, show_sizes, show_modified,
                        condense, threshold)

        elif entry[0] == "file":
            _, name, child = entry
            extras = []
            if show_sizes and child.size is not None:
                extras.append(_human_size(child.size))
            if show_modified and child.modified is not None:
                extras.append(child.modified.strftime("%Y-%m-%d %H:%M:%S UTC"))
            suffix = "  [" + ", ".join(extras) + "]" if extras else ""
            lines.append(f"{prefix}{connector}{name}{suffix}")

        else:  # group
            _, template, items = entry
            sizes = [c.size for _, c in items if c.size is not None]
            mods = [c.modified for _, c in items if c.modified is not None]

            desc = [f"{len(items)} files"]
            if sizes:
                total = sum(sizes)
                avg = total / len(sizes)
                desc.append(f"~{_human_size(avg)} each, {_human_size(total)} total")
            if mods:
                lo, hi = min(mods), max(mods)
                desc.append(f"{lo.strftime('%Y-%m-%d %H:%M:%S')} → "
                            f"{hi.strftime('%Y-%m-%d %H:%M:%S')} UTC")

            lines.append(f"{prefix}{connector}{template}  ({', '.join(desc)})")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--bucket", help="R2 bucket name (defaults to R2_BUCKET_NAME env var)")
    parser.add_argument("--prefix", default="", help="Only list keys under this prefix")
    parser.add_argument("--sizes", action="store_true", help="Show human-readable object sizes")
    parser.add_argument("--modified", action="store_true", help="Show last-modified timestamps")
    parser.add_argument("--condense", action="store_true",
                        help="Collapse programmatically-named siblings (digits varying) into "
                             "one summary line per naming pattern")
    parser.add_argument("--group-threshold", type=int, default=3,
                        help="Minimum siblings sharing a naming pattern before collapsing "
                             "(default: 3, only used with --condense)")
    parser.add_argument("--output", help="Also write the tree to this file")
    args = parser.parse_args()

    try:
        bucket = args.bucket or _require("R2_BUCKET_NAME")
        r2 = make_r2()
        objects = list(list_objects(r2, bucket, args.prefix))
    except RuntimeError as e:
        print(f"Config error: {e}", file=sys.stderr)
        sys.exit(1)
    except (ClientError, NoCredentialsError) as e:
        print(f"Error talking to R2: {e}", file=sys.stderr)
        sys.exit(1)

    if not objects:
        print(f"Bucket '{bucket}' (prefix={args.prefix!r}) returned no objects.")
        return

    lines = [f"{bucket}/"]
    root = build_tree(objects)
    render_tree(root, "", lines, args.sizes, args.modified,
                args.condense, args.group_threshold)

    total_size = sum(o.get("Size", 0) for o in objects)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines.append("")
    lines.append(
        f"{len(objects)} objects, {_human_size(total_size)} total"
        f"{f', prefix={args.prefix!r}' if args.prefix else ''}  (as of {now})"
    )

    output_text = "\n".join(lines)
    print(output_text)

    if args.output:
        with open(args.output, "w") as f:
            f.write(output_text + "\n")
        print(f"\nWritten to {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()

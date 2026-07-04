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
import sys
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


def render_tree(node: Node, prefix: str, lines: list[str],
                 show_sizes: bool, show_modified: bool) -> None:
    children = sorted(
        node.children.items(),
        key=lambda kv: (kv[1].is_file and not kv[1].children, kv[0].lower()),
    )
    for i, (name, child) in enumerate(children):
        is_last = i == len(children) - 1
        connector = "└── " if is_last else "├── "

        suffix = ""
        if child.is_file:
            extras = []
            if show_sizes and child.size is not None:
                extras.append(_human_size(child.size))
            if show_modified and child.modified is not None:
                extras.append(child.modified.strftime("%Y-%m-%d %H:%M:%S UTC"))
            if extras:
                suffix = "  [" + ", ".join(extras) + "]"

        lines.append(f"{prefix}{connector}{name}{suffix}")
        render_tree(child, prefix + ("    " if is_last else "│   "),
                    lines, show_sizes, show_modified)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--bucket", help="R2 bucket name (defaults to R2_BUCKET_NAME env var)")
    parser.add_argument("--prefix", default="", help="Only list keys under this prefix")
    parser.add_argument("--sizes", action="store_true", help="Show human-readable object sizes")
    parser.add_argument("--modified", action="store_true", help="Show last-modified timestamps")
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
    render_tree(root, "", lines, args.sizes, args.modified)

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

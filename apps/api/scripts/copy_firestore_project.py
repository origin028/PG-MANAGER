"""Copy the whole (default) Firestore database from one Google Cloud project to another, for a one-time move.

    python scripts/copy_firestore_project.py --source-project OLD --target-project NEW            # dry run
    python scripts/copy_firestore_project.py --source-project OLD --target-project NEW --apply    # copy
    python scripts/copy_firestore_project.py --source-project OLD --target-project NEW --verify   # compare

What it copies: every collection at every depth (subcollections are found with collections() on every document,
including "missing" parent documents that only hold subcollections), with the same document IDs and the field
values exactly as stored: timestamps, bytes (the encrypted ID photos in `data_enc`), geo points, vectors, nested
maps and arrays, nulls. DocumentReference fields are rewritten to point at the same path in the target project.

Safety:
- A dry run (the default) only reads: it counts the documents on both sides and writes nothing.
- --apply refuses when the source and target are the same project, when the target client is not bound to exactly
  --target-project, or when the target already has documents (unless --allow-nonempty, which then overwrites
  documents with the same ID: that is also how to resume a copy that stopped half way; it is idempotent).
- It prints collection names, collection paths with document IDs replaced by `*`, and counts. It never prints
  document contents. Document IDs (only in --verify mismatch lines) are replaced by a short hash when they look
  like an email address or a phone number.

Credentials (the two projects can belong to different Google accounts), per side, first match wins:
1. --source-credentials / --target-credentials FILE: a service-account key or an authorized-user JSON file.
2. An OAuth access token in the environment variable SOURCE_TOKEN / TARGET_TOKEN (names changeable with
   --source-token-env / --target-token-env), for example from gcloud, so it never appears on a command line:
       export SOURCE_TOKEN="$(gcloud auth print-access-token --account OLD_ACCOUNT)"
       export TARGET_TOKEN="$(gcloud auth print-access-token --account NEW_ACCOUNT)"
   Tokens last about an hour. If one expires, the script stops with exit code 3: fetch a new one and run the same
   --apply command again with --allow-nonempty; it continues by overwriting what was already copied.
   The token's quota project is the project itself (--source-quota-project / --target-quota-project to change it).
3. Application Default Credentials.
With FIRESTORE_EMULATOR_HOST set, both sides use the emulator (that is how the tests run).

Exit codes: 0 done, 1 --verify found differences, 2 refused (nothing written), 3 Google API error.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

WRITE_BATCH_MAX_OPS = 400            # Firestore allows 500 writes per commit; stay well under
WRITE_BATCH_MAX_BYTES = 3 * 1024 * 1024  # under gRPC's 4 MiB message cap (the emulator's too); ID photos ~1 MiB each
READ_CHUNK = 100                     # documents per get_all call
LIST_PAGE = 300
DISCOVERY_THREADS = 16
RETRY_ATTEMPTS = 8
SCOPES = ["https://www.googleapis.com/auth/datastore", "https://www.googleapis.com/auth/cloud-platform"]

EXIT_OK, EXIT_MISMATCH, EXIT_REFUSED, EXIT_API = 0, 1, 2, 3


class Refused(Exception):
    """A safety check failed; nothing was written."""


class ApiFailure(Exception):
    """A Google API call failed for a reason other than a transient error (or kept failing)."""


def out(msg: str = "") -> None:
    print(msg, flush=True)


# --- credentials ------------------------------------------------------------------------------------------

def load_credentials(side: str, path: str | None, token_env: str, quota_project: str | None):
    """(credentials or None for ADC, a description safe to print). Never returns or prints the secret."""
    if path:
        with open(path, encoding="utf-8") as fh:
            info = json.load(fh)
        kind = info.get("type")
        if kind == "service_account":
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
            return creds, f"service-account file ({info.get('client_email', '?')})"
        if kind == "authorized_user":
            from google.oauth2.credentials import Credentials

            creds = Credentials.from_authorized_user_info(info, scopes=SCOPES)
            if quota_project and not creds.quota_project_id:
                creds = creds.with_quota_project(quota_project)
            return creds, "authorized-user file"
        raise Refused(f"{side} credentials file: unsupported type {kind!r} (need service_account or authorized_user)")
    token = os.environ.get(token_env, "").strip()
    if token:
        from google.oauth2.credentials import Credentials

        return Credentials(token=token, quota_project_id=quota_project), f"access token from ${token_env}"
    return None, "Application Default Credentials"


def make_client(project: str, credentials):
    from google.cloud import firestore

    return firestore.Client(project=project, credentials=credentials)


# --- retries ----------------------------------------------------------------------------------------------

def _transient_errors():
    from google.api_core import exceptions as e

    return (e.ServiceUnavailable, e.DeadlineExceeded, e.ResourceExhausted, e.TooManyRequests, e.Aborted,
            e.InternalServerError, e.BadGateway, e.GatewayTimeout, e.Unknown)


def with_retry(fn, what: str, sleep=None):
    """Run fn(); on a transient error or quota (RESOURCE_EXHAUSTED) wait with exponential backoff and try again."""
    from google.api_core import exceptions as gexc

    transient = _transient_errors()
    for attempt in range(RETRY_ATTEMPTS):
        try:
            return fn()
        except transient as exc:
            if attempt == RETRY_ATTEMPTS - 1:
                raise ApiFailure(f"{what}: {type(exc).__name__}, still failing after {RETRY_ATTEMPTS} tries") from exc
            delay = min(60.0, 1.0 * 2 ** attempt) * (0.5 + random.random() / 2)
            out(f"  {what}: {type(exc).__name__}, retrying in {delay:.1f}s")
            (sleep or time.sleep)(delay)
        except gexc.RetryError as exc:  # the client library's own retries ran out
            raise ApiFailure(f"{what}: timed out after the library's retries") from exc
        except gexc.GoogleAPICallError as exc:
            hint = {"Unauthenticated": " (token expired or wrong credentials: get a fresh one and run again)",
                    "PermissionDenied": " (this account has no Firestore access to the project)",
                    "NotFound": " (no (default) Firestore database in this project?)"}.get(type(exc).__name__, "")
            raise ApiFailure(f"{what}: {type(exc).__name__}{hint}") from exc


# --- walking a database -----------------------------------------------------------------------------------

def coll_path(coll) -> str:
    return coll.id if coll.parent is None else f"{coll.parent.path}/{coll.id}"


def pattern(path: str) -> str:
    """A collection path with the document IDs replaced by '*': safe to print."""
    parts = path.split("/")
    return "/".join("*" if i % 2 else p for i, p in enumerate(parts))


def top_level(path: str) -> str:
    return path.split("/", 1)[0]


_PERSONAL = re.compile(r"@|\d{7,}|\+\d")


def safe_id(doc_id: str) -> str:
    """A document ID for printing; IDs that look like an email or a phone number become a short hash."""
    if _PERSONAL.search(doc_id):
        return "#" + hashlib.sha256(doc_id.encode()).hexdigest()[:12]
    return doc_id


def safe_path(path: str) -> str:
    return "/".join(safe_id(p) for p in path.split("/"))


def walk(client, side: str, skip: set[str]):
    """Yield (collection reference, its document references) for every collection at every depth.

    Document references include "missing" documents that exist only as parents of subcollections."""
    tops = with_retry(lambda: sorted(client.collections(), key=lambda c: c.id), f"{side}: list collections")
    stack = [c for c in reversed(tops) if c.id not in skip]
    with ThreadPoolExecutor(DISCOVERY_THREADS) as pool:
        while stack:
            coll = stack.pop()
            path = coll_path(coll)
            refs = with_retry(lambda c=coll: list(c.list_documents(page_size=LIST_PAGE)),
                              f"{side}: list {pattern(path)}")
            yield coll, refs

            def subs(ref, _p=path):
                return with_retry(lambda: sorted(ref.collections(), key=lambda c: c.id),
                                  f"{side}: subcollections of {pattern(_p)}")

            for found in reversed(list(pool.map(subs, refs))):
                stack.extend(reversed(found))


def count_docs(coll, side: str) -> int:
    """Existing documents in one collection (an aggregation query: about one read per 1,000 documents)."""
    res = with_retry(lambda: coll.count().get(), f"{side}: count {pattern(coll_path(coll))}")
    return int(res[0][0].value)


def inventory(client, side: str, skip: set[str]) -> dict:
    """{collection path: (existing document count, [document refs incl. missing parents])}."""
    return {coll_path(c): (count_docs(c, side), refs, c) for c, refs in walk(client, side, skip)}


def top_level_names(client, side: str) -> list[str]:
    return with_retry(lambda: sorted(c.id for c in client.collections()), f"{side}: list collections")


def chunks(seq, n):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def get_all(client, refs, side: str, what: str):
    return with_retry(lambda: list(client.get_all(refs)), f"{side}: read {what}")


# --- values -----------------------------------------------------------------------------------------------

def _is_ref(v) -> bool:
    from google.cloud.firestore_v1.base_document import BaseDocumentReference

    return isinstance(v, BaseDocumentReference)


def rebind(value, target):
    """The value with every DocumentReference (at any depth) pointing at the same path in the target project."""
    from google.cloud.firestore_v1.vector import Vector

    if _is_ref(value):
        return target.document(value.path)
    if isinstance(value, dict):
        return {k: rebind(v, target) for k, v in value.items()}
    if isinstance(value, list) and not isinstance(value, Vector):
        return [rebind(v, target) for v in value]
    return value


def _canon(v):
    from google.api_core.datetime_helpers import DatetimeWithNanoseconds
    from google.cloud.firestore_v1 import GeoPoint
    from google.cloud.firestore_v1.vector import Vector

    if v is None:
        return ["null"]
    if isinstance(v, bool):
        return ["bool", v]
    if isinstance(v, int):
        return ["int", str(v)]
    if isinstance(v, float):
        return ["float", "nan" if math.isnan(v) else v.hex()]
    if isinstance(v, str):
        return ["str", v]
    if isinstance(v, bytes):
        return ["bytes", len(v), hashlib.sha256(v).hexdigest()]
    if isinstance(v, DatetimeWithNanoseconds):
        pb = v.timestamp_pb()
        return ["ts", pb.seconds, pb.nanos]
    if isinstance(v, _dt.datetime):
        aware = v if v.tzinfo else v.replace(tzinfo=_dt.timezone.utc)
        delta = aware - _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)
        return ["ts", delta.days * 86400 + delta.seconds, delta.microseconds * 1000]
    if isinstance(v, GeoPoint):
        return ["geo", float(v.latitude).hex(), float(v.longitude).hex()]
    if _is_ref(v):
        return ["ref", v.path]  # the path only, so a reference rebound to the target project hashes the same
    if isinstance(v, Vector):
        return ["vector", [float(x).hex() for x in v]]
    if isinstance(v, (list, tuple)):
        return ["arr", [_canon(x) for x in v]]
    if isinstance(v, dict):
        return ["map", [[k, _canon(v[k])] for k in sorted(v)]]
    raise TypeError(f"unsupported Firestore value type {type(v).__name__}")


def doc_hash(data: dict | None) -> str:
    """A stable hash of a document's data, independent of the project it lives in."""
    return hashlib.sha256(json.dumps(_canon(data), separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def approx_size(v) -> int:
    if isinstance(v, (bytes, str)):
        return len(v) + 16 if isinstance(v, bytes) else len(v.encode()) + 16
    if isinstance(v, dict):
        return 16 + sum(len(k.encode()) + approx_size(x) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return 16 + sum(approx_size(x) for x in v)
    if _is_ref(v):
        return 64 + len(v.path)
    return 16


# --- writing ----------------------------------------------------------------------------------------------

class Writer:
    """Batched set() writes (by ID, so re-running overwrites instead of duplicating), with retry and a rate cap."""

    def __init__(self, client, max_per_second: float, sleep=None):
        self.client, self.max_per_second, self.sleep = client, max_per_second, sleep
        self.ops: list = []
        self.bytes = 0
        self.written = 0
        self.commits = 0
        self._window_start = time.monotonic()
        self._window_ops = 0

    def set(self, ref, data: dict) -> None:
        size = approx_size(data) + len(ref.path) + 64
        if self.ops and (len(self.ops) >= WRITE_BATCH_MAX_OPS or self.bytes + size > WRITE_BATCH_MAX_BYTES):
            self.flush()
        self.ops.append((ref, data))
        self.bytes += size

    def flush(self) -> None:
        if not self.ops:
            return
        ops = self.ops

        def commit():
            batch = self.client.batch()
            for ref, data in ops:
                batch.set(ref, data)
            batch.commit()

        self._pace(len(ops))
        with_retry(commit, "target: write")
        self.written += len(ops)
        self.commits += 1
        self.ops, self.bytes = [], 0

    def _pace(self, n: int) -> None:
        if self.max_per_second <= 0:
            return
        elapsed = time.monotonic() - self._window_start
        if elapsed > 1.0:
            self._window_start, self._window_ops = time.monotonic(), 0
        elif self._window_ops + n > self.max_per_second:
            (self.sleep or time.sleep)(1.0 - elapsed)
            self._window_start, self._window_ops = time.monotonic(), 0
        self._window_ops += n


# --- the three modes --------------------------------------------------------------------------------------

def summarize(inv: dict) -> dict:
    """{collection path pattern: document count}, patterns in walk order."""
    res: dict = {}
    for path, (n, _refs, _c) in inv.items():
        res[pattern(path)] = res.get(pattern(path), 0) + n
    return res


def print_table(src: dict, dst: dict) -> None:
    pats = list(src) + [p for p in dst if p not in src]
    width = max([len("collection")] + [len(p) + 2 * p.count("/*/") for p in pats]) + 2
    out(f"{'collection':<{width}}{'source':>10}{'target':>10}")
    for p in pats:
        label = "  " * p.count("/*/") + p
        out(f"{label:<{width}}{src.get(p, 0):>10}{dst.get(p, 0):>10}")
    out(f"{'total':<{width}}{sum(src.values()):>10}{sum(dst.values()):>10}")


def copy_all(source, target, src_inv: dict, writer: Writer) -> dict:
    """Copy every existing document; returns {top-level collection: documents written (incl. subcollections)}."""
    per_top: dict = {}
    last_report = 0
    for path, (n, refs, _c) in src_inv.items():
        for part in chunks(refs, READ_CHUNK):
            for snap in get_all(source, part, "source", pattern(path)):
                if not snap.exists:
                    continue  # a parent that only holds subcollections; those are walked separately
                writer.set(target.document(snap.reference.path), rebind(snap.to_dict() or {}, target))
                per_top[top_level(path)] = per_top.get(top_level(path), 0) + 1
            if writer.written - last_report >= 2000:
                last_report = writer.written
                out(f"  ... {writer.written} documents written so far")
        writer.flush()
        out(f"  {pattern(path)}: {n} copied")
    writer.flush()
    return per_top


def verify(source, target, src_inv: dict, dst_inv: dict, sample: int, verify_all: bool, rng) -> int:
    """Print the differences (collection and document ID only) and return how many there are."""
    problems = 0
    src_counts, dst_counts = summarize(src_inv), summarize(dst_inv)
    for p in list(src_counts) + [p for p in dst_counts if p not in src_counts]:
        if src_counts.get(p, 0) != dst_counts.get(p, 0):
            problems += 1
            out(f"  count differs: {p}: source {src_counts.get(p, 0)}, target {dst_counts.get(p, 0)}")

    def hashes(client, refs, side, path):
        found = {}
        for part in chunks(refs, READ_CHUNK):
            for snap in get_all(client, part, side, pattern(path)):
                if snap.exists:
                    found[snap.id] = doc_hash(snap.to_dict())
        return found

    checked = 0
    for path in list(src_inv) + [p for p in dst_inv if p not in src_inv]:
        src_refs = src_inv[path][1] if path in src_inv else []
        if verify_all:
            dst_refs = dst_inv[path][1] if path in dst_inv else []
            want, got = hashes(source, src_refs, "source", path), hashes(target, dst_refs, "target", path)
        else:
            picked = rng.sample(src_refs, min(sample, len(src_refs)))
            want = hashes(source, picked, "source", path)
            got = hashes(target, [target.document(r.path) for r in picked if r.id in want], "target", path)
        checked += len(want)
        for doc_id in sorted(set(want) | set(got)):
            where = f"{safe_path(path)}/{safe_id(doc_id)}"
            if doc_id not in got:
                problems += 1
                out(f"  missing in target: {where}")
            elif doc_id not in want:
                problems += 1
                out(f"  only in target: {where}")
            elif want[doc_id] != got[doc_id]:
                problems += 1
                out(f"  data differs: {where}")
    out(f"verify: {checked} source documents hashed ({'all' if verify_all else f'up to {sample} per collection'}), "
        f"{problems} mismatches")
    return problems


def run(args) -> int:
    if args.source_project == args.target_project:
        raise Refused("source and target project are the same")
    skip = {s.strip() for s in (args.skip or "").split(",") if s.strip()}
    emulator = os.environ.get("FIRESTORE_EMULATOR_HOST")

    src_creds, src_desc = load_credentials("source", args.source_credentials, args.source_token_env,
                                           args.source_quota_project or args.source_project)
    dst_creds, dst_desc = load_credentials("target", args.target_credentials, args.target_token_env,
                                           args.target_quota_project or args.target_project)
    if emulator:
        src_desc = dst_desc = f"EMULATOR at {emulator}"
    source, target = make_client(args.source_project, src_creds), make_client(args.target_project, dst_creds)
    expected = f"projects/{args.target_project}/databases/(default)"
    if target.project != args.target_project or target._database_string != expected:
        raise Refused(f"the target client is bound to {target._database_string}, not {expected}")
    if (dst_creds is not None and getattr(dst_creds, "project_id", None) == args.source_project
            and args.apply):
        raise Refused("the target service-account key belongs to the source project: files swapped?")
    mode = "copy" if args.apply else ("verify" if args.verify else "dry run")
    out(f"mode: {mode}")
    out(f"source: {args.source_project} ({src_desc})")
    out(f"target: {args.target_project} ({dst_desc})")

    src_tops = top_level_names(source, "source")
    for name in sorted(skip):
        out(f"skip {name}: {'skipped by --skip' if name in src_tops else 'not in source (nothing to skip)'}")

    out("reading the source ...")
    src_inv = inventory(source, "source", skip)
    out("reading the target ...")
    dst_inv = inventory(target, "target", skip)
    print_table(summarize(src_inv), summarize(dst_inv))

    if not args.apply and not args.verify:
        out("dry run: nothing was written. Add --apply to copy.")
        return EXIT_OK

    if args.apply:
        target_docs = sum(n for n, _r, _c in dst_inv.values())
        all_target_tops = top_level_names(target, "target")
        if (target_docs or all_target_tops) and not args.allow_nonempty:
            raise Refused(f"the target already has data ({target_docs} documents in "
                          f"{len(all_target_tops)} collections). Use --allow-nonempty to overwrite same IDs "
                          "(e.g. to resume a stopped copy)")
        out("copying ...")
        writer = Writer(target, args.max_writes_per_second)
        per_top = copy_all(source, target, src_inv, writer)
        out(f"copied {writer.written} documents in {writer.commits} batches")
        for name in sorted(per_top):
            out(f"  {name}: {per_top[name]} (with subcollections)")
        if skip:
            out(f"not copied (--skip): {', '.join(sorted(skip))}")
        if not args.verify:
            out("next: run again with --verify (add --verify-all to hash every document)")
            return EXIT_OK
        out("reading the target again ...")
        dst_inv = inventory(target, "target", skip)

    rng = random.Random(args.seed)
    problems = verify(source, target, src_inv, dst_inv, args.sample, args.verify_all, rng)
    return EXIT_MISMATCH if problems else EXIT_OK


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("--source-project", required=True)
    p.add_argument("--target-project", required=True)
    p.add_argument("--source-credentials", help="service-account or authorized-user JSON file (default: token / ADC)")
    p.add_argument("--target-credentials", help="service-account or authorized-user JSON file (default: token / ADC)")
    p.add_argument("--source-token-env", default="SOURCE_TOKEN", help="env var holding a source access token")
    p.add_argument("--target-token-env", default="TARGET_TOKEN", help="env var holding a target access token")
    p.add_argument("--source-quota-project", help="quota project for token credentials (default: the project)")
    p.add_argument("--target-quota-project", help="quota project for token credentials (default: the project)")
    p.add_argument("--apply", action="store_true", help="write to the target (default is a dry run)")
    p.add_argument("--allow-nonempty", action="store_true",
                   help="allow --apply into a target that has documents: same IDs are overwritten (resume)")
    p.add_argument("--skip", help="comma-separated top-level collections not to copy or verify")
    p.add_argument("--verify", action="store_true", help="compare counts and document hashes (after --apply, or alone)")
    p.add_argument("--verify-all", action="store_true", help="with --verify: hash every document, not a sample")
    p.add_argument("--sample", type=int, default=25, help="documents hashed per collection by --verify (default 25)")
    p.add_argument("--seed", type=int, help="random seed for the --verify sample")
    p.add_argument("--max-writes-per-second", type=float, default=500.0,
                   help="cap on document writes per second (default 500, Firestore's ramp-up start; 0 = no cap)")
    args = p.parse_args(argv)
    if args.verify_all:
        args.verify = True
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        return run(args)
    except Refused as exc:
        out(f"REFUSED: {exc}. Nothing was written.")
        return EXIT_REFUSED
    except ApiFailure as exc:
        out(f"STOPPED: {exc}. Safe to run the same command again (add --allow-nonempty if it was copying).")
        return EXIT_API
    except KeyboardInterrupt:
        out("STOPPED by Ctrl-C. Safe to run the same command again (add --allow-nonempty if it was copying).")
        return EXIT_API


if __name__ == "__main__":
    sys.exit(main())

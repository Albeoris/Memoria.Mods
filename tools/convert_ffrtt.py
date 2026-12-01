"""Convert or verify the FFRTT 3.20.6 split player package against its Git baseline."""

import argparse
import collections
import hashlib
import io
import json
import re
import subprocess
import tarfile
from tempfile import NamedTemporaryFile
from pathlib import Path


PREFIX = "mods/russian-ffrtt/"
MANIFEST = "Localization/localization.manifest.json"
SUFFIXES = {"Classic:en": ":classic", "Remastered:en": ":remastered"}
CONTEXT_HASHES = {"Source MSD SHA256", "JSM SHA256", "Source SHA256"}
ROW_MEMBERS = {"Target", "Edition Targets", "Source Text SHA256", "sourceContext", "Choice Line Map"}
HASH_PATTERN = re.compile(r"[0-9A-Fa-f]{64}")
# The schema-2 binder selected the native Classic prefix for this choice on operation 2079.
CLASSIC_PREFIX_PROJECTIONS = {
    ("Localization/Fields/bgbook_1.json", "$en_bgbook_1_0070"): ("{X10Y10F2L3B2C3}", "{X10Y10F1L2B1C2}"),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate key {key!r}")
        result[key] = value
    return result


def decode(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=strict_object)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def read_reference(repo, revision):
    data = subprocess.check_output(["git", "-C", str(repo), "archive", revision, PREFIX + "Localization"])
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        return {member.name.removeprefix(PREFIX): archive.extractfile(member).read()
                for member in archive.getmembers() if member.isfile()}


def flatten(path, rows):
    flat = {}
    logical = {}
    counts = collections.Counter()
    for key, row in rows.items():
        identity = f"{path}/{key}"
        require(isinstance(key, str) and key.startswith("$") and ":" not in key, f"{identity}: invalid key")
        require(isinstance(row, dict) and row.keys() <= ROW_MEMBERS, f"{identity}: unknown row fields")
        base = row.get("Target")
        require(isinstance(base, str) and "\0" not in base, f"{identity}: invalid base target")
        source_hash = row.get("Source Text SHA256")
        require(isinstance(source_hash, str) and HASH_PATTERN.fullmatch(source_hash), f"{identity}: invalid source text hash")
        context = row.get("sourceContext", {})
        require(isinstance(context, dict) and context.keys() <= CONTEXT_HASHES, f"{identity}: unknown source context")
        require(all(isinstance(value, str) and HASH_PATTERN.fullmatch(value) for value in context.values()), f"{identity}: invalid source context hash")
        require(row.get("Choice Line Map", []) == [], f"{identity}: nonempty or invalid choice line map")
        editions = row.get("Edition Targets", {})
        require(isinstance(editions, dict) and editions.keys() <= SUFFIXES.keys(), f"{identity}: unknown edition target")
        projection = CLASSIC_PREFIX_PROJECTIONS.get((path, key))
        if projection is not None:
            base_prefix, classic_prefix = projection
            require("Classic:en" not in editions and base.startswith(base_prefix), f"{identity}: expected the schema-2 Classic prefix projection")
            editions = editions | {"Classic:en": classic_prefix + base.removeprefix(base_prefix)}
            counts["projected"] += 1
        flat[key] = base
        effective = [base]
        for profile, suffix in SUFFIXES.items():
            value = editions.get(profile, base)
            require(isinstance(value, str) and "\0" not in value, f"{identity}: invalid {profile} target")
            effective.append(value)
            if value != base:
                flat[key + suffix] = value
                counts[suffix] += 1
            elif profile in editions:
                counts["redundant"] += 1
        logical[key] = effective
    return flat, logical, counts


def write_payload(path, data):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", help="Git revision with the schema-2 FFRTT 3.20.6 package")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent, help="Checkout to read and update")
    parser.add_argument("--write", action="store_true", help="Write compact payloads before verifying them")
    args = parser.parse_args()
    root = args.repo / PREFIX
    before = read_reference(args.repo, args.revision)
    manifest = decode(before[MANIFEST])
    require(manifest["schemaVersion"] == 2 and manifest["playerExport"] and manifest["layout"] == "split" and manifest["format"] == "json", "Expected a split schema-2 player export")
    require(manifest.get("baseProjectId") is None and manifest.get("editionBindingPaths") is None and manifest.get("extensionsPath") is None, "Unsupported authoring data or edition binding paths")
    require(manifest.get("artwork", []) == [] and manifest.get("referenceLanguages", {}) == {}, "Unsupported artwork or reference languages")
    manifest["schemaVersion"] = 3
    replacements = {MANIFEST: encode(manifest)}
    expected_rows = {}
    counts = collections.Counter()
    for declaration in manifest["payloads"]:
        path = declaration["path"]
        category, file = declaration["category"], declaration["file"]
        require(path == f"Localization/{category}/{file}.json" and path not in replacements, f"{path}: invalid or duplicate declaration")
        require(declaration.get("worksheets", {}) == {}, f"{path}: unexpected worksheets")
        doc = decode(before[path])
        require(isinstance(doc, dict) and set(doc) == {category} and isinstance(doc[category], dict) and set(doc[category]) == {file} and isinstance(doc[category][file], dict), f"{path}: invalid category/file wrapper")
        payload, rows, overrides = flatten(path, doc[category][file])
        replacements[path] = encode(payload)
        expected_rows[path] = rows
        counts.update(overrides)
    require(counts["projected"] == len(CLASSIC_PREFIX_PROJECTIONS), "A declared Classic prefix projection was not applied")
    require(before.keys() == replacements.keys(), "Source inventory differs from manifest")
    actual_paths = {path.relative_to(root).as_posix() for path in (root / "Localization").rglob("*") if path.is_file()}
    require(actual_paths == replacements.keys(), "Working inventory differs from manifest")
    if args.write:
        changes = {}
        for path, data in replacements.items():
            current = (root / path).read_bytes()
            if current != data:
                require(current == before[path], f"Unexpected changes to {path}")
                changes[path] = data
        for path, data in changes.items():
            write_payload(root / path, data)

    require(decode((root / MANIFEST).read_bytes()) == manifest, "Converted manifest differs beyond its schema version")
    names = ["base", *SUFFIXES]
    digests = {name: hashlib.sha256() for name in names}
    output_bytes = (root / MANIFEST).stat().st_size
    for path, expected in sorted(expected_rows.items()):
        data = (root / path).read_bytes()
        output_bytes += len(data)
        actual = decode(data)
        require(isinstance(actual, dict) and all(isinstance(value, str) for value in actual.values()), f"{path}: expected a flat object of strings")
        require(set(key for key in actual if ":" not in key) == expected.keys(), f"{path}: changed base key set")
        require(set(actual) == set(decode(replacements[path])), f"{path}: incorrect edition key set")
        for key, values in sorted(expected.items()):
            actual_values = [actual[key], *(actual.get(key + suffix, actual[key]) for suffix in SUFFIXES.values())]
            require(actual_values == values, f"{path}/{key}: changed base or edition target")
            for name, value in zip(names, actual_values, strict=True):
                digests[name].update(encode([path, key, value]))
    print(f"{len(expected_rows):,} payloads, {sum(map(len, expected_rows.values())):,} base entries, {dict(counts)}")
    print(f"{sum(map(len, before.values())):,} to {output_bytes:,} localization JSON bytes")
    for name, digest in digests.items():
        print(f"{name}: {digest.hexdigest()}")


if __name__ == "__main__":
    main()

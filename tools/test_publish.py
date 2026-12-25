import copy
import json
from pathlib import Path
from struct import pack
from hashlib import sha256
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from zlib import compress, crc32

from build import PNG_SIGNATURE, build, catalog_metadata, engine_range, file_digest, json_bytes, read_descriptor, read_release_configuration, validate_compatibility_metadata
from publish import CATALOG_FILE, CATALOG_FILES, CATALOG_REF, COMPATIBILITY_FILE, LEGACY_COMPATIBILITY_FILE, LANGUAGE_FILE, RELEASE_MARKER, RELEASE_SUFFIX, GIT_AUTHOR, catalog_entries, git, publish, read_catalogs


def png_chunk(kind, data):
    return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))


def png_header(width=1, height=1):
    return png_chunk(b"IHDR", pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))


PNG_IMAGE_DATA = png_chunk(b"IDAT", compress(b"\x00\x00\x00\x00\xff"))
PNG_END = png_chunk(b"IEND", b"")
TEST_PNG = PNG_SIGNATURE + png_header() + PNG_IMAGE_DATA + PNG_END


class FakeGitHub:
    repository = "Albeoris/Memoria.Mods"

    def __init__(self, remote):
        self.remote = remote
        self.records = {}
        self.uploads = 0
        self.fail_upload = False
        self.fail_catalog_check = False

    def releases(self):
        return copy.deepcopy(list(self.records.values()))

    def create_draft(self, source, component, identity):
        tag = component["latest"]["releaseTag"]
        if tag in self.records:
            raise AssertionError(f"Duplicate draft: {tag}")
        release = {"id": tag, "tag_name": tag, "draft": True, "assets": [], "target_commitish": source,
                   "body": f"{RELEASE_MARKER}{json.dumps(identity)}{RELEASE_SUFFIX}\n"}
        self.records[tag] = release
        return copy.deepcopy(release)

    def upload(self, release, archive):
        self.uploads += 1
        size, sha256 = file_digest(archive)
        asset = {"name": archive.name, "state": "uploaded", "size": size, "digest": f"sha256:{sha256}"}
        self.records[release["id"]]["assets"].append(asset)
        if self.fail_upload:
            self.fail_upload = False
            raise RuntimeError("interrupted after upload")
        return asset

    def publish(self, release):
        self.records[release["id"]]["draft"] = False
        return copy.deepcopy(self.records[release["id"]])

    def delete_asset(self, asset):
        for record in self.records.values():
            if asset in record["assets"]:
                record["assets"].remove(asset)
                return
        raise AssertionError("Tried to delete an unknown asset")

    def delete_release(self, release):
        advertised = {entry["latest"]["releaseTag"] for filename in CATALOG_FILES
                      for entry in catalog_entries(self.read_catalog(filename))}
        if release["id"] in advertised:
            raise AssertionError("Attempted to delete an advertised release")
        del self.records[release["id"]]

    def verify_artifact(self, artifact):
        tag = artifact["url"].split("/")[-2]
        release = self.records[tag]
        if release["draft"] or release["assets"][0]["digest"] != f"sha256:{artifact['sha256']}":
            raise AssertionError("Invalid anonymous artifact")

    def read_catalog(self, filename=CATALOG_FILE):
        return json.loads(git(self.remote, "show", f"{CATALOG_REF}:{filename}"))

    def verify_catalog(self, catalog, filename=CATALOG_FILE):
        if self.fail_catalog_check:
            self.fail_catalog_check = False
            raise RuntimeError("interrupted after catalog switch")
        if self.read_catalog(filename) != catalog:
            raise AssertionError("Unexpected catalog snapshot")


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.remote = self.root / "remote"
        git(self.root, "init", "-b", "main", "source")
        git(self.root, "init", "--bare", "remote")
        self.repository = self.root / "source"
        git(self.repository, "remote", "add", "origin", str(self.remote))
        self.host = FakeGitHub(self.remote)
        self.default_calls = 0

    def create_mod(self, component_id, *, minimum=None, folder_name=None):
        folder = self.repository / "mods" / (folder_name or component_id)
        folder.mkdir(parents=True)
        (folder / "image.png").write_bytes(TEST_PNG)
        descriptor = {
            "id": component_id, "name": f"Title of {component_id}", "package": "Memoria",
            "description": {"en": f"Description of {component_id}.", "ru": "Описание."},
        }
        if minimum:
            self.configure_release(component_id, engineVersionRange=minimum)
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        return folder

    def configure_release(self, component_id, **release):
        configuration = read_release_configuration(self.repository)
        configuration[component_id] = release
        (self.repository / "releases.json").write_bytes(json_bytes(configuration))

    def create_compatibility(self):
        folder = self.repository / "mods" / "example-compat"
        folder.mkdir(parents=True)
        descriptor = {"id": "example-compat", "kind": "compatibility", "name": "Example companion",
                      "package": "Compatibility", "description": {"en": "Example companion."}}
        manifest = {
            "schemaVersion": 1, "id": descriptor["id"], "kind": "compatibility",
            "parent": {"format": "junction", "id": "10342001-0203-4000-8000-0123456789ab", "versionRange": "[2.13,2.9]"},
            "target": {"game": "FFVIII", "editions": ["Classic", "Remastered"], "languages": ["en"]},
            "targetProfile": "ff8-classic-en-nv-reviewed", "executableSha256": "c" * 64,
            "fingerprintFormat": "hext-rva-write-le-v1", "requiredCapabilities": ["native-gf-rules-v1"],
            "sections": [{"id": "example", "writeFingerprint": "a" * 64, "directiveFingerprint": None,
                          "context": {"imageBase": 0x400000, "addressOrigin": 0x400000,
                                      "protectionRequests": [{"address": 0x600000, "length": 4096}]}}],
            "features": [{"id": "example-feature", "name": {"en": "Example"}, "description": {"en": "Example feature."},
                          "requiresAll": ["example"], "requiresResources": [{"path": "battle/example.dat", "sha256": "d" * 64}],
                          "mount": [{"contract": "native-gf-rules-v1", "path": "rules/example.json"}], "defaultEnabled": True}],
        }
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        (folder / "compatibility.json").write_bytes(json_bytes(manifest))
        (folder / "rules").mkdir()
        (folder / "rules/example.json").write_bytes(json_bytes({"schemaVersion": 1}))
        return folder, manifest

    def update_payload(self, component_id, data):
        (self.repository / "mods" / component_id / "image.png").write_bytes(data)

    def commit(self):
        git(self.repository, "add", ".")
        git(self.repository, *GIT_AUTHOR, "commit", "-m", "Update source")

    def resolve_minimum(self):
        self.default_calls += 1
        return "[1.2.3,)"

    def run_publication(self):
        publish(self.repository, self.host, self.resolve_minimum)

    def test_ff7_translation_keeps_its_host_target_and_uses_the_ff7_catalog(self):
        folder = self.create_mod("translation")
        manifest = folder / "ff7" / "Localization" / "localization.manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("{}", encoding="utf-8")
        _, component = build(folder, self.root / "output", read_descriptor(folder), "1.0.0", "[0.9.40,)", editions=["Classic", "Remastered"])
        self.assertEqual("FFVII", component["category"])
        self.assertEqual("Memoria", component["groupId"])
        self.assertEqual("FFVIII", component["target"]["game"])

    def test_package_reproducibility_and_inventory(self):
        folder = self.create_mod("artwork", folder_name="Package Folder")
        descriptor = read_descriptor(folder)
        (folder / "NOTICE.md").write_bytes(b"Attribution")
        first, component = build(folder, self.root / "first", descriptor, "1.0.0", "[1.0.0-beta.1,)")
        second, repeated = build(folder, self.root / "second", descriptor, "1.0.0", "[1.0.0-beta.1,)")
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual(component, repeated)
        with ZipFile(first) as archive:
            manifest = json.loads(archive.read("mod.manifest.json"))
            self.assertEqual(["image.png", "mod.json"], [item["path"] for item in manifest["files"]])
            self.assertEqual([False, False], [item["mutable"] for item in manifest["files"]])
            self.assertEqual("artwork", manifest["componentId"])
            self.assertEqual("Memoria/artwork", manifest["runtimePackageId"])
            self.assertEqual(descriptor, json.loads(archive.read("payload/mod.json")))
            self.assertEqual(TEST_PNG, archive.read("payload/image.png"))
            self.assertEqual(b"Attribution", archive.read("NOTICE.md"))
            self.assertEqual(sum(entry.file_size for entry in archive.infolist()), component["latest"]["artifact"]["unpackedSize"])
        self.assertEqual("artwork", component["settingsKey"])
        self.assertEqual("Memoria", component["groupId"])
        self.assertEqual("Memoria", component["category"])
        self.assertEqual("Title of artwork", component["name"])
        self.assertEqual(descriptor["description"]["en"], component["description"])
        self.assertTrue(component["defaultEnabled"])

    def test_compatibility_wrapper_pins_exact_manifest_and_mount_files(self):
        folder, source = self.create_compatibility()
        archive, entry = build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")
        second, repeated = build(folder, self.root / "repeat", read_descriptor(folder), "1.0.0", "[1.2.3,)")
        self.assertEqual(archive.read_bytes(), second.read_bytes())
        self.assertEqual(entry, repeated)
        self.assertEqual("compatibility", entry["kind"])
        self.assertEqual(source["target"], entry["target"])
        self.assertEqual(source["sections"], entry["sections"])
        self.assertNotIn("defaultEnabled", entry)
        self.assertNotIn("languageOffers", entry)
        with ZipFile(archive) as package:
            manifest_bytes = package.read("mod.manifest.json")
            self.assertEqual(sha256(manifest_bytes).hexdigest(), entry["manifestSha256"])
            manifest = json.loads(manifest_bytes)
            self.assertEqual("Memoria/example-compat", manifest["runtimePackageId"])
            self.assertEqual(source["target"], manifest["target"])
            runtime_manifest = json.loads(package.read("payload/compatibility.json"))
            self.assertNotIn("target", runtime_manifest)
            self.assertEqual("1.0.0", runtime_manifest["version"])
            self.assertEqual(source["features"], runtime_manifest["features"])
            for record in manifest["files"]:
                payload = package.read(f"payload/{record['path']}")
                self.assertEqual((len(payload), sha256(payload).hexdigest(), False), (record["size"], record["sha256"], record["mutable"]))

    def test_compatibility_rejects_bad_requirements_and_unlisted_payload(self):
        folder, original = self.create_compatibility()
        for field, value, message in (
            ("requiresAll", ["absent"], "distinct declared sections"),
            ("requiresAll", [], "distinct declared sections"),
            ("covers", ["absent"], "distinct required sections"),
            ("covers", ["example", "example"], "distinct required sections"),
            ("covers", None, "distinct required sections"),
            ("mount", [{"contract": "unknown", "path": "rules/example.json"}], "declared native contract"),
            ("mount", [{"contract": "native-gf-rules-v1", "path": "../example.json"}], "Non-portable resource path"),
        ):
            with self.subTest(field=field, value=value):
                source = copy.deepcopy(original)
                source["features"][0][field] = value
                (folder / "compatibility.json").write_bytes(json_bytes(source))
                with self.assertRaisesRegex(ValueError, message):
                    build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")
        (folder / "compatibility.json").write_bytes(json_bytes(original))
        (folder / "unmounted.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "unmounted files"):
            build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")

    def test_compatibility_releases_stay_hidden_and_keep_older_pins(self):
        folder, source = self.create_compatibility()
        self.configure_release("example-compat", engineVersionRange="[1.2.3,)")
        self.commit()
        self.run_publication()
        ordinary = self.host.read_catalog()
        languages = self.host.read_catalog(LANGUAGE_FILE)
        first = self.host.read_catalog(COMPATIBILITY_FILE)
        self.assertEqual(first, self.host.read_catalog(LEGACY_COMPATIBILITY_FILE))
        self.assertEqual([], ordinary["components"])
        self.assertEqual([], languages["components"])
        original = first["components"][0]
        self.assertEqual("1.0.0", original["latest"]["version"])
        self.assertEqual("[2.13,2.9]", original["parent"]["versionRange"])

        source["parent"]["versionRange"] = "[2.14,2.14]"
        (folder / "compatibility.json").write_bytes(json_bytes(source))
        self.commit()
        self.run_publication()
        second = self.host.read_catalog(COMPATIBILITY_FILE)
        self.assertEqual(second, self.host.read_catalog(LEGACY_COMPATIBILITY_FILE))
        self.assertEqual(first["revision"] + 1, second["revision"])
        self.assertEqual(original, second["components"][0])
        self.assertEqual("1.0.1", second["components"][1]["latest"]["version"])
        self.assertEqual({"example-compat-v1.0.0", "example-compat-v1.0.1"}, self.host.records.keys())
        self.assertEqual(ordinary, self.host.read_catalog())
        self.assertEqual(languages, self.host.read_catalog(LANGUAGE_FILE))
        self.run_publication()
        self.assertEqual(second, self.host.read_catalog(COMPATIBILITY_FILE))

    def test_profile_admission_is_pinned_in_manifest_and_hidden_index(self):
        folder, source = self.create_compatibility()
        source["parent"]["versionRange"] = "[2.13,2.13]"
        source["target"]["editions"] = ["Classic"]
        source["requiredCapabilities"].append("junction-profile-admission-v1")
        source["requiredCapabilities"].append("junction-source-libraries-v1")
        source["features"][0]["requiresAll"] = []
        source["features"][0]["sourceLibraries"] = ["content/example.dll"]
        requirement = "a2342001-0203-4000-8000-0123456789ab"
        admission = {"parentArchiveSha256": "e" * 64, "substitutedRequirements": [requirement]}
        source["profileAdmission"] = admission
        path = folder / "compatibility.json"
        descriptor = read_descriptor(folder)

        for field, value, message in (
            ("requiredCapabilities", ["native-gf-rules-v1"], "must be declared together"),
            ("profileAdmission", None, "Invalid compatibility profile admission"),
            ("profileAdmission", {**admission, "parentArchiveSha256": "bad"}, "Invalid compatibility profile admission"),
            ("profileAdmission", {**admission, "substitutedRequirements": [requirement, requirement.upper()]}, "Invalid compatibility profile substitute requirements"),
            ("profileAdmission", {**admission, "substitutedRequirements": [source["parent"]["id"]]}, "Invalid compatibility profile substitute requirements"),
            ("target", {**source["target"], "editions": ["Classic", "Remastered"]}, "exact Classic English parent version"),
            ("parent", {**source["parent"], "versionRange": "[2.13,2.130]"}, "exact Classic English parent version"),
            ("parent", {**source["parent"], "versionRange": "[2.13,)"}, "exact Classic English parent version"),
            ("parent", {**source["parent"], "id": "bad"}, "Invalid compatibility parent ID"),
            ("executableSha256", "bad", "Invalid compatibility target or fingerprint format"),
            ("sections", [{**source["sections"][0], "writeFingerprint": "bad"}], "Invalid compatibility section fingerprint"),
        ):
            with self.subTest(field=field, value=value):
                path.write_bytes(json_bytes({**source, field: value}))
                with self.assertRaisesRegex(ValueError, message):
                    build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")

        path.write_bytes(json_bytes(source))
        archive, entry = build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")
        self.assertEqual(admission, entry["profileAdmission"])
        with ZipFile(archive) as package:
            runtime_manifest = json.loads(package.read("payload/compatibility.json"))
            self.assertEqual(admission, runtime_manifest["profileAdmission"])
            self.assertEqual(["content/example.dll"], runtime_manifest["features"][0]["sourceLibraries"])

        self.configure_release("example-compat", engineVersionRange="[1.2.3,)")
        self.commit()
        self.run_publication()
        self.assertEqual([], self.host.read_catalog()["components"])
        self.assertEqual([entry], self.host.read_catalog(COMPATIBILITY_FILE)["components"])

    def create_source_profiles(self):
        folder, source = self.create_compatibility()
        source["target"]["editions"] = ["Classic"]
        source["parent"]["versionRange"] = "[1.1,)"
        source["requiredCapabilities"].extend(["junction-profile-admission-v1", "junction-source-profiles-v1", "junction-source-libraries-v1"])
        source["profileAdmission"] = {"sourceProfiles": [
            {"id": "original", "hextSha256": ["e" * 64, "f" * 64], "librarySha256": {"content/example.dll": "a" * 64},
             "substitutedRequirements": ["a2342001-0203-4000-8000-0123456789ab"]},
            {"id": "revised", "hextSha256": ["a" * 64], "librarySha256": {}, "substitutedRequirements": []},
        ]}
        source["features"][0].update(profiles=["original"], sourceLibraries=["content/example.dll"], requiresAll=[])
        return folder, source

    def test_complete_index_seeds_from_legacy_preserving_pins_and_revision(self):
        folder, source = self.create_compatibility()
        self.configure_release("example-compat", engineVersionRange="[1.2.3,)")
        self.commit()
        self.run_publication()
        source["parent"]["versionRange"] = "[1.1,1.1]"
        source["target"]["editions"] = ["Classic"]
        source["requiredCapabilities"].append("junction-profile-admission-v1")
        source["profileAdmission"] = {"parentArchiveSha256": "f" * 64, "substitutedRequirements": []}
        (folder / "compatibility.json").write_bytes(json_bytes(source))
        self.commit()
        self.run_publication()
        legacy = self.host.read_catalog(LEGACY_COMPATIBILITY_FILE)
        self.assertEqual(2, legacy["revision"])

        old = self.root / "old-catalog"
        git(self.root, "clone", "-b", "catalog", str(self.remote), str(old))
        git(old, "rm", COMPATIBILITY_FILE)
        git(old, *GIT_AUTHOR, "commit", "-m", "Represent the legacy compatibility index")
        git(old, "push", "origin", f"HEAD:{CATALOG_REF}")
        self.run_publication()
        self.assertEqual(legacy, self.host.read_catalog(COMPATIBILITY_FILE))
        self.assertEqual(legacy, self.host.read_catalog(LEGACY_COMPATIBILITY_FILE))
        self.assertEqual(2, self.host.uploads)

        del source["profileAdmission"]
        source["requiredCapabilities"].remove("junction-profile-admission-v1")
        source["parent"]["versionRange"] = "[1.1,)"
        (folder / "compatibility.json").write_bytes(json_bytes(source))
        self.commit()
        self.run_publication()
        complete = self.host.read_catalog(COMPATIBILITY_FILE)
        self.assertEqual(legacy["components"], complete["components"][:-1])
        self.assertEqual(legacy["revision"] + 1, complete["revision"])
        self.assertEqual(legacy, self.host.read_catalog(LEGACY_COMPATIBILITY_FILE))
        self.assertEqual("1.0.2", complete["components"][-1]["latest"]["version"])

    def test_source_profiles_only_in_complete_index_and_new_legacy_releases_in_both(self):
        folder, source = self.create_source_profiles()
        source["parent"]["versionRange"] = "[1.1,2.13]"
        (folder / "compatibility.json").write_bytes(json_bytes(source))
        self.configure_release("example-compat", engineVersionRange="[1.2.3,)")
        self.commit()
        self.run_publication()
        first = self.host.read_catalog(COMPATIBILITY_FILE)
        legacy = self.host.read_catalog(LEGACY_COMPATIBILITY_FILE)
        self.assertEqual([], legacy["components"])
        self.assertGreater(first["revision"], legacy["revision"])
        self.assertEqual(source["profileAdmission"], first["components"][0]["profileAdmission"])

        del source["profileAdmission"]
        source["requiredCapabilities"] = ["native-gf-rules-v1"]
        feature = source["features"][0]
        del feature["profiles"], feature["sourceLibraries"]
        feature["requiresAll"] = ["example"]
        (folder / "compatibility.json").write_bytes(json_bytes(source))
        self.commit()
        self.run_publication()
        second = self.host.read_catalog(COMPATIBILITY_FILE)
        updated_legacy = self.host.read_catalog(LEGACY_COMPATIBILITY_FILE)
        self.assertEqual(first["components"], second["components"][:-1])
        self.assertEqual(second["components"][1:], updated_legacy["components"])
        self.assertEqual(first["revision"] + 1, second["revision"])
        self.assertEqual(legacy["revision"] + 1, updated_legacy["revision"])
        self.run_publication()
        self.assertEqual(2, self.host.uploads)
        self.assertEqual(second, self.host.read_catalog(COMPATIBILITY_FILE))
        self.assertEqual(updated_legacy, self.host.read_catalog(LEGACY_COMPATIBILITY_FILE))

        checkout = self.root / "catalog"
        git(self.root, "clone", "-b", "catalog", str(self.remote), str(checkout))
        for filename, change, reason in (
            (LEGACY_COMPATIBILITY_FILE, {"components": []}, "disagree on legacy releases"),
            (LEGACY_COMPATIBILITY_FILE, {"components": first["components"]}, "Unsupported release in legacy"),
            (COMPATIBILITY_FILE, {"components": first["components"]}, "disagree on legacy releases"),
            (COMPATIBILITY_FILE, {"revision": updated_legacy["revision"]}, "advance beyond"),
            (COMPATIBILITY_FILE, {"revision": updated_legacy["revision"] - 1}, "advance beyond"),
        ):
            with self.subTest(filename=filename, reason=reason):
                path = checkout / filename
                original = path.read_bytes()
                path.write_bytes(json_bytes({**json.loads(original), **change}))
                with self.assertRaisesRegex(ValueError, reason):
                    read_catalogs(checkout, self.host.repository)
                path.write_bytes(original)
        (checkout / COMPATIBILITY_FILE).unlink()
        with self.assertRaisesRegex(ValueError, "cannot be recovered from the legacy index"):
            read_catalogs(checkout, self.host.repository)

    def test_source_profiles_preserve_each_admission_and_feature_scope(self):
        folder, source = self.create_source_profiles()
        source["features"].append({"id": "shared", "name": {"en": "Common"}, "description": {"en": "Common feature."},
                                   "requiresAll": ["example"], "mount": [], "notice": {"en": "Pending."}, "defaultEnabled": False})
        for version_range in ("[1.1,)", "[1.1,2.13]"):
            with self.subTest(version_range=version_range):
                source["parent"]["versionRange"] = version_range
                (folder / "compatibility.json").write_bytes(json_bytes(source))
                archive, entry = build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")
                self.assertEqual(source["profileAdmission"], entry["profileAdmission"])
                self.assertEqual(version_range, entry["parent"]["versionRange"])
                validate_compatibility_metadata(entry)
                with ZipFile(archive) as package:
                    manifest = json.loads(package.read("payload/compatibility.json"))
                    self.assertEqual(source["profileAdmission"], manifest["profileAdmission"])
                    self.assertEqual(source["features"], manifest["features"])

    def test_source_profiles_reject_ambiguous_or_malformed_admission(self):
        _, source = self.create_source_profiles()
        first, second = source["profileAdmission"]["sourceProfiles"]
        requirement = first["substitutedRequirements"][0]
        for name, profiles in (
            ("empty", []), ("null", None), ("invalid profile", [None]), ("duplicate id", [first, {**second, "id": first["id"]}]),
            ("too many profiles", [{**first, "id": f"p{i}", "hextSha256": [f"{i:064x}"]} for i in range(17)]),
            ("bad id", [{**first, "id": "MixedCase"}]),
            ("ambiguous digests", [first, {**second, "hextSha256": ["F" * 64, "E" * 64]}]),
            ("duplicate digest", [{**first, "hextSha256": ["e" * 64, "E" * 64]}]),
            ("invalid digest", [{**first, "hextSha256": ["bad"]}]),
            ("no digest", [{**first, "hextSha256": []}]),
            ("too many digests", [{**first, "hextSha256": [f"{i:064x}" for i in range(129)]}]),
            ("unknown field", [{**first, "other": 1}]),
            ("missing library map", [{k: v for k, v in first.items() if k != "librarySha256"}]),
            ("bad library map", [{**first, "librarySha256": []}]),
            ("too many libraries", [{**first, "librarySha256": {f"{i}.dll": "b" * 64 for i in range(129)}}]),
            ("bad library digest", [{**first, "librarySha256": {"example.dll": "bad"}}]),
            ("invalid path", [{**first, "librarySha256": {"../example.dll": "b" * 64}}]),
            ("wrong suffix", [{**first, "librarySha256": {"example.exe": "b" * 64}}]),
            ("wrong casing", [{**first, "librarySha256": {"Example.dll": "b" * 64}}]),
            ("duplicate substitution", [{**first, "substitutedRequirements": [requirement, requirement.upper()]}]),
            ("self substitution", [{**first, "substitutedRequirements": [source["parent"]["id"]]}]),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_compatibility_metadata({**source, "profileAdmission": {"sourceProfiles": profiles}})

    def test_source_profiles_require_matching_capabilities_and_classic_english_target(self):
        _, source = self.create_source_profiles()
        exact = {"parentArchiveSha256": "a" * 64, "substitutedRequirements": []}
        source["parent"]["versionRange"] = "[1.1,1.1]"
        for change in (
            {"profileAdmission": {**source["profileAdmission"], **exact}},
            {"profileAdmission": exact},
            {"requiredCapabilities": ["junction-profile-admission-v1"]},
            {"requiredCapabilities": ["junction-source-profiles-v1"]},
            {"target": {**source["target"], "editions": ["Remastered"]}},
            {"target": {**source["target"], "languages": ["fr"]}},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_compatibility_metadata({**source, **change})
        del source["profileAdmission"]
        with self.assertRaises(ValueError):
            validate_compatibility_metadata({**source, "requiredCapabilities": ["junction-source-profiles-v1"]})

    def test_unused_enemy_opcode_requires_an_exact_document_for_each_selected_profile(self):
        folder, source = self.create_source_profiles()
        source["requiredCapabilities"].append("junction-unused-enemy-opcode-v1")
        check = {"documentSha256": "e" * 64, "opcode": 34}
        feature = {**source["features"][0], "id": "ai-check", "defaultEnabled": False, "mount": [],
                   "reviewedEquivalent": True, "notice": {"en": "Unused."}, "unusedEnemyOpcode": check}
        del feature["sourceLibraries"]
        feature.pop("requiresResources", None)
        manifest = folder / "compatibility.json"
        manifest.write_bytes(json_bytes({**source, "features": source["features"] + [feature]}))
        build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")
        for override in ({"profiles": ["original", "revised"]}, {"reviewedEquivalent": False},
                         *({"unusedEnemyOpcode": {**check, "opcode": value}} for value in (0, True, 62, "34")),
                         {"unusedEnemyOpcode": {**check, "documentSha256": "b" * 64}}):
            manifest.write_bytes(json_bytes({**source, "features": source["features"] + [{**feature, **override}]}))
            with self.subTest(override=override), self.assertRaises(ValueError):
                build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")
        source["requiredCapabilities"].pop()
        manifest.write_bytes(json_bytes({**source, "features": source["features"] + [feature]}))
        with self.assertRaises(ValueError):
            build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")

    def test_feature_profile_lists_are_distinct_declared_ids(self):
        folder, source = self.create_source_profiles()
        feature = source["features"][0]

        def check_invalid(candidate, message):
            (folder / "compatibility.json").write_bytes(json_bytes(candidate))
            with self.assertRaisesRegex(ValueError, message):
                build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")

        for profiles in ([], None, "original", ["other"], ["original", "original"], [{}]):
            with self.subTest(profiles=profiles):
                check_invalid({**source, "features": [{**feature, "profiles": profiles}]}, "distinct declared source profiles")
        check_invalid({**source, "features": [{**feature, "profiles": ["revised"]}]}, "pin the source library digest")
        source["parent"]["versionRange"] = "[1.1,1.1]"
        source["requiredCapabilities"].remove("junction-source-profiles-v1")
        source["profileAdmission"] = {"parentArchiveSha256": "a" * 64, "substitutedRequirements": []}
        check_invalid(source, "distinct declared source profiles")

    def test_source_library_owners_may_differ_only_in_disjoint_profiles(self):
        folder, source = self.create_source_profiles()
        source["profileAdmission"]["sourceProfiles"][1]["librarySha256"] = {"content/example.dll": "b" * 64}
        original = source["features"][0]
        revised = {**original, "id": "revised-behavior", "profiles": ["revised"]}
        shared = {key: value for key, value in revised.items() if key != "profiles"}

        def build_features(*features):
            (folder / "compatibility.json").write_bytes(json_bytes({**source, "features": features}))
            build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")

        build_features(original, revised)
        build_features(original, {**revised, "id": original["id"]})
        with self.assertRaisesRegex(ValueError, "duplicate compatibility feature"):
            build_features(original, {**shared, "id": original["id"]})
        for pair in ((original, shared), (shared, original), (original, {**revised, "profiles": ["original", "revised"]})):
            with self.subTest(pair=pair), self.assertRaisesRegex(ValueError, "distinct parent DLL"):
                build_features(*pair)
        with self.assertRaisesRegex(ValueError, "distinct parent DLL"):
            build_features({**original, "sourceLibraries": ["content/example.dll", "content/example.dll"]})
        source["requiredCapabilities"].append("junction-source-attribution-v1")
        source["sourceAttributions"] = [{"source": "LoadLibrary content/example.dll", "requiresFeatures": [original["id"]]}]
        with self.assertRaisesRegex(ValueError, "distinct parent DLL"):
            build_features(original, revised)

    def test_adjusted_damage_and_fixed_cast_require_their_engine_capabilities(self):
        folder, source = self.create_compatibility()
        for contract, capability, payload in (
            ("native-battle-damage-stages-v1", "native-battle-damage-variance-v1", {"stage": "DamageVarianceRadius", "value": 10}),
            ("native-battle-draw-v1", "native-battle-draw-fixed-roll-v1", {"cast": {"randomMask": 0, "randomBias": 138, "divisor": 150, "consumeRandom": False}}),
        ):
            source["features"][0]["mount"][0]["contract"] = contract
            (folder / "rules/example.json").write_bytes(json_bytes({"schemaVersion": 1, **payload}))
            source["requiredCapabilities"] = [contract]
            (folder / "compatibility.json").write_bytes(json_bytes(source))
            with self.assertRaisesRegex(ValueError, capability):
                build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")
            source["requiredCapabilities"].append(capability)
            (folder / "compatibility.json").write_bytes(json_bytes(source))
            build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.2.3,)")

    def test_junction_parent_ranges_use_exact_decimal_order_and_an_optional_upper_bound(self):
        _, manifest = self.create_compatibility()
        for value in ("[2.13,2.9]", "[2.10,2.1]", "[9999999999999999999.123456789,9999999999999999999.123456790]", "[1.1,)", "[9999999999999999999.123456789,)"):
            manifest["parent"]["versionRange"] = value
            validate_compatibility_metadata(manifest)
        for value in ("[2.9,2.13]", "[2.10,2.09]", "[2.0000000001,2.1]", "[10000000000000000000,10000000000000000000]",
                      "[2.0000000001,)", "[10000000000000000000,)", "[1.1,]", "[1.1,2.2)", "[,2.2]", "(1.1,)", "[1.1, )"):
            manifest["parent"]["versionRange"] = value
            with self.assertRaisesRegex(ValueError, "parent version range"):
                validate_compatibility_metadata(manifest)

    def test_compatibility_decodes_only_its_declared_section_and_reviews_alternate_resources(self):
        folder, source = self.create_compatibility()
        contract = "native-draw-point-definition-v1"
        source["requiredCapabilities"] = [contract]
        feature = source["features"][0]
        feature["mount"] = []
        feature["covers"] = []
        feature["decode"] = [{"contract": contract, "section": "example"}]
        feature["requiresResources"][0]["alternateSha256"] = ["e" * 64]
        (folder / "rules/example.json").unlink()
        manifest_path = folder / "compatibility.json"
        manifest_path.write_bytes(json_bytes(source))
        descriptor = read_descriptor(folder)
        archive, _ = build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")
        with ZipFile(archive) as package:
            self.assertEqual(["mod.manifest.json", "payload/compatibility.json", "payload/mod.json"], package.namelist())
        feature["requiresResources"][0]["alternateSha256"] = ["D" * 64]
        manifest_path.write_bytes(json_bytes(source))
        with self.assertRaisesRegex(ValueError, "alternate compatibility resource digests"):
            build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")
        feature["requiresResources"][0]["alternateSha256"] = ["e" * 64]
        feature["decode"][0]["section"] = "unselected"
        manifest_path.write_bytes(json_bytes(source))
        with self.assertRaisesRegex(ValueError, "declared decoder contract and section"):
            build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")

    def test_notice_only_feature_cannot_enable_a_payload_or_claim_unreviewed_coverage(self):
        folder, source = self.create_compatibility()
        feature = source["features"][0]
        feature["mount"] = []
        feature["notice"] = {"en": "The reviewed behavior is already supplied by the destination."}
        feature["reviewedEquivalent"] = True
        feature["defaultEnabled"] = False
        (folder / "rules/example.json").unlink()
        manifest_path = folder / "compatibility.json"
        manifest_path.write_bytes(json_bytes(source))
        descriptor = read_descriptor(folder)
        archive, _ = build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")
        with ZipFile(archive) as package:
            self.assertEqual(["mod.manifest.json", "payload/compatibility.json", "payload/mod.json"], package.namelist())
        feature["defaultEnabled"] = True
        manifest_path.write_bytes(json_bytes(source))
        with self.assertRaisesRegex(ValueError, "notice cannot enable"):
            build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")
        feature["defaultEnabled"] = False
        del feature["notice"]
        manifest_path.write_bytes(json_bytes(source))
        with self.assertRaisesRegex(ValueError, "equivalence requires a compatibility notice"):
            build(folder, self.root / "archive", descriptor, "1.0.0", "[1.2.3,)")

    def test_reject_player_owned_configuration(self):
        folder = self.create_mod("artwork")
        descriptor = read_descriptor(folder)
        for name in ("mod.ini", "nested/MoD.InI", "MOD.INI/image.png"):
            with self.subTest(name=name):
                configuration = folder / name
                configuration.parent.mkdir(parents=True, exist_ok=True)
                configuration.write_bytes(b"name = Artwork\r\n")
                with self.assertRaisesRegex(ValueError, "Player-owned mod.ini is forbidden"):
                    build(folder, self.root / "archive", descriptor, "1.0.0", "[1.0.0,)")
                configuration.unlink()

    def test_authoring_descriptor_rejects_generated_fields(self):
        folder = self.create_mod("artwork")
        descriptor = read_descriptor(folder)
        descriptor["defaultEnabled"] = False
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        with self.assertRaisesRegex(ValueError, "descriptor must declare"):
            read_descriptor(folder)

    def test_opt_in_descriptor_preserves_catalog_v1_default_field(self):
        folder = self.create_mod("tactics")
        descriptor = read_descriptor(folder)
        descriptor["requiresExplicitEnable"] = True
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        descriptor = read_descriptor(folder)
        archive, component = build(folder, self.root / "archive", descriptor, "1.0.0", "[0.9.29,)")
        self.assertTrue(component["requiresExplicitEnable"])
        self.assertTrue(component["defaultEnabled"])
        with ZipFile(archive) as package:
            self.assertTrue(json.loads(package.read("payload/mod.json"))["requiresExplicitEnable"])

    def test_package_item_overrides_and_image_paths(self):
        folder = self.create_mod("artwork")
        (folder / "items" / "nested").mkdir(parents=True)
        (folder / "items" / "nested" / "Cover.PNG").write_bytes(TEST_PNG)
        documents = {
            "nested/arbitrary.json": {"id": 1, "type": "Magazine", "use": {"action": "ShowImage", "image": "./Cover.PNG"}},
            "nested/255.json": {"id": 163, "use": {"action": "ShowImage", "image": "../../image.png"}},
            "nested/root.JSON": {"id": 164, "use": {"action": "ShowImage", "image": "/image.png"}},
            "nested/plain.json": {"id": 165, "use": {"action": "ShowImage", "image": "Cover.PNG"}},
            "nested/.json": {"id": 166, "type": "Magazine"},
            "nested/type.json": {"id": 255, "type": "Magazine"},
        }
        for name, document in documents.items():
            (folder / "items" / name).write_bytes(json_bytes(document))
        archive_path, _ = build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.0.0,)")
        with ZipFile(archive_path) as archive:
            for name, document in documents.items():
                self.assertEqual(document, json.loads(archive.read(f"payload/items/{name}")))
            self.assertEqual(TEST_PNG, archive.read("payload/items/nested/Cover.PNG"))

    def test_reject_invalid_item_overrides(self):
        folder = self.create_mod("artwork")
        descriptor = read_descriptor(folder)
        path = folder / "items" / "anything.json"
        path.parent.mkdir()
        image_action = {"action": "ShowImage", "image": "/image.png"}
        cases = (
            ("expected id", {"schemaVersion": 1, "items": []}),
            ("expected id", {"id": 163}),
            ("expected id", {"id": 163, "type": "Magazine", "extra": True}),
            ("integer from 1 through 255", {"id": True, "type": "Magazine"}),
            ("integer from 1 through 255", {"id": 0, "type": "Magazine"}),
            ("integer from 1 through 255", {"id": 256, "type": "Magazine"}),
            ("unsupported item type", {"id": 163, "type": "magazine"}),
            ("expected a ShowImage action", {"id": 163, "use": None}),
            ("expected a ShowImage action", {"id": 163, "use": {**image_action, "action": "showImage"}}),
            ("expected a ShowImage action", {"id": 163, "use": {**image_action, "extra": True}}),
            ("image must be a resource path", {"id": 163, "use": {**image_action, "image": 3}}),
        )
        bad_paths = {
            "escapes the package": ("../../image.png", "/../image.png"),
            "Non-portable resource path": ("//server/image.png", "C:/image.png", "\\\\server\\image.png",
                                           "./sub\\image.png", "file:///image.png", "/NUL.png", "/space /image.png"),
            "exact-case PNG path": ("/Image.png", "/missing.png", "/mod.json"),
        }
        cases += tuple((message, {"id": 163, "use": {**image_action, "image": image}})
                       for message, images in bad_paths.items() for image in images)
        for expected_error, item in cases:
            with self.subTest(item=item):
                path.write_bytes(json_bytes(item))
                with self.assertRaisesRegex(ValueError, expected_error):
                    build(folder, self.root / "archive", descriptor, "1.0.0", "[1.0.0,)")
        for raw in (b'{"id": 163, "id": 164, "type": "Magazine"}', b'{"id": 163,"type": "\xff"}'):
            path.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "invalid UTF-8 JSON"):
                build(folder, self.root / "archive", descriptor, "1.0.0", "[1.0.0,)")
        item = {"id": 163, "type": "Magazine"}
        path.write_bytes(json_bytes(item))
        (path.parent / "duplicate.json").write_bytes(json_bytes(item))
        with self.assertRaisesRegex(ValueError, "duplicate item ID: 163"):
            build(folder, self.root / "archive", descriptor, "1.0.0", "[1.0.0,)")

    def test_reject_invalid_png_used_by_item(self):
        folder = self.create_mod("artwork")
        descriptor = read_descriptor(folder)
        document = folder / "items" / "item.json"
        document.parent.mkdir()
        document.write_bytes(json_bytes({"id": 163, "use": {"action": "ShowImage", "image": "/image.png"}}))
        image = folder / "image.png"
        cases = {
            "incorrect signature": b"original cover",
            "unsupported dimensions": PNG_SIGNATURE + png_header(8193) + PNG_IMAGE_DATA + PNG_END,
            "invalid IHDR CRC": TEST_PNG[:29] + bytes([TEST_PNG[29] ^ 1]) + TEST_PNG[30:],
            "missing initial IHDR": PNG_SIGNATURE + PNG_IMAGE_DATA + PNG_END,
            "missing image data": PNG_SIGNATURE + png_header() + PNG_END,
            "missing IEND": TEST_PNG[:-12],
            "invalid IEND": TEST_PNG + b"trailing bytes",
            "invalid chunk length": TEST_PNG[:33] + pack(">I", 0xFFFFFFFF) + TEST_PNG[37:],
        }
        for error, data in cases.items():
            with self.subTest(error=error):
                image.write_bytes(data)
                with self.assertRaisesRegex(ValueError, f"invalid PNG: {error}"):
                    build(folder, self.root / "archive", descriptor, "1.0.0", "[1.0.0,)")

    def test_reject_case_colliding_entries(self):
        folder = self.create_mod("artwork")
        if (folder / "Image.png").exists():
            self.skipTest("Requires a case-sensitive filesystem")
        (folder / "Image.png").write_bytes(b"case collision")
        with self.assertRaisesRegex(ValueError, "Case-colliding payload entry"):
            build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.0.0,)")

    def test_reject_linked_payload_directory(self):
        folder = self.create_mod("artwork")
        external = self.root / "external"
        external.mkdir()
        try:
            (folder / "items").symlink_to(external, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"Cannot create a symbolic link: {error}")
        with self.assertRaisesRegex(ValueError, "Symbolic links and reparse points are forbidden"):
            build(folder, self.root / "archive", read_descriptor(folder), "1.0.0", "[1.0.0,)")

    def test_reject_bounded_or_invalid_engine_minimum(self):
        for invalid in ("1.2.3", "(1.2.3,)", "[1.2.3]", "[1.2.3,2.0.0]", "[,)", "[01.2.3,)"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                engine_range(invalid)

    def add_language_offers(self, folder):
        descriptor = read_descriptor(folder)
        descriptor["kind"] = "language"
        descriptor["package"] = "Localization"
        descriptor["languageOffers"] = [
            {"locale": "ru", "label": "Translation", "option": "ru", "nativeVariants": [
                {"edition": "Classic", "language": "en"}, {"edition": "Remastered", "language": "fr"}]},
            {"locale": "sr-Latn", "label": "Translation", "option": "sr (Latin)", "nativeVariants": [
                {"edition": "Classic", "language": "en"}]},
        ]
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        return descriptor

    def test_languages_publish_separately_with_multi_offer_assets(self):
        self.create_mod("artwork")
        folder = self.create_mod("translation", minimum="[0.8.16,)")
        descriptor = self.add_language_offers(folder)
        self.commit()
        self.run_publication()
        ordinary = self.host.read_catalog()
        self.assertEqual(["artwork"], [entry["id"] for entry in ordinary["components"]])
        language = self.host.read_catalog(LANGUAGE_FILE)["components"][0]
        self.assertEqual("translation", language["id"])
        self.assertFalse(language["defaultEnabled"])
        self.assertEqual(descriptor["languageOffers"], language["languageOffers"])
        self.assertEqual({"game": "FFVIII", "editions": ["Classic", "Remastered"], "languages": ["en", "fr"]}, language["target"])

        self.update_payload("translation", b"release with updated translation")
        self.commit()
        self.run_publication()
        self.assertEqual(ordinary, self.host.read_catalog())
        self.assertEqual("1.0.1", self.host.read_catalog(LANGUAGE_FILE)["components"][0]["latest"]["version"])
        self.assertEqual({"artwork-v1.0.0", "translation-v1.0.1"}, set(self.host.records))

    def test_rejects_unhydrated_git_lfs_pointer(self):
        folder = self.create_mod("translation")
        descriptor = self.add_language_offers(folder)
        (folder / "opening.avi").write_bytes(b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"a" * 64 + b"\nsize 123456789\n")
        with self.assertRaisesRegex(ValueError, "Unhydrated Git LFS pointer: opening.avi"):
            build(folder, self.root / "archive", descriptor, "1.0.0", "[1.0.0,)")

    def add_dependency(self, parent_folder, child_id):
        parent = read_descriptor(parent_folder)
        parent["dependencies"] = [child_id]
        (parent_folder / "mod.json").write_bytes(json_bytes(parent))
        child_folder = self.create_mod(child_id)
        child = read_descriptor(child_folder)
        child["kind"] = "dependency"
        child["package"] = "Localization"
        child["nativeVariants"] = parent["languageOffers"][0]["nativeVariants"]
        (child_folder / "mod.json").write_bytes(json_bytes(child))
        return child_folder

    def test_hidden_dependency_updates_pin_without_rebuilding_root(self):
        self.create_mod("artwork")
        folder = self.create_mod("translation")
        self.add_language_offers(folder)
        self.add_dependency(folder, "video")
        self.commit()
        self.run_publication()
        ordinary = self.host.read_catalog()
        initial = self.host.read_catalog(LANGUAGE_FILE)
        self.assertEqual(["artwork"], [entry["id"] for entry in ordinary["components"]])
        self.assertEqual(["translation"], [entry["id"] for entry in initial["components"]])
        self.assertEqual(["video"], [entry["id"] for entry in initial["dependencies"]])
        root = initial["components"][0]
        self.assertEqual([{"id": "video", "version": "1.0.0"}], root["dependencies"])
        self.assertEqual(3, self.host.uploads)

        self.update_payload("video", b"a new video")
        self.commit()
        self.host.fail_catalog_check = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after catalog switch"):
            self.run_publication()
        switched = self.host.read_catalog(LANGUAGE_FILE)
        self.assertEqual([{"id": "video", "version": "1.0.1"}], switched["components"][0]["dependencies"])
        self.assertEqual(root["latest"], switched["components"][0]["latest"])
        self.assertEqual({"artwork-v1.0.0", "translation-v1.0.0", "video-v1.0.0", "video-v1.0.1"}, set(self.host.records))
        self.run_publication()
        self.assertEqual(switched, self.host.read_catalog(LANGUAGE_FILE))
        self.assertEqual(ordinary, self.host.read_catalog())
        self.assertEqual({"artwork-v1.0.0", "translation-v1.0.0", "video-v1.0.1"}, set(self.host.records))
        self.assertEqual(4, self.host.uploads)

        self.update_payload("translation", b"new subtitles")
        self.commit()
        self.run_publication()
        latest = self.host.read_catalog(LANGUAGE_FILE)
        self.assertEqual(switched["dependencies"], latest["dependencies"])
        self.assertEqual("1.0.1", latest["components"][0]["latest"]["version"])
        self.assertEqual(5, self.host.uploads)

    def test_dependency_release_must_exist_before_advertising_root(self):
        folder = self.create_mod("translation")
        self.add_language_offers(folder)
        self.add_dependency(folder, "video")
        self.commit()
        self.host.fail_upload = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after upload"):
            self.run_publication()
        self.assertEqual({"video-v1.0.0"}, set(self.host.records))
        self.assertEqual("", git(self.repository, "ls-remote", "origin", CATALOG_REF))
        self.run_publication()
        self.assertEqual(2, self.host.uploads)
        self.assertEqual(["translation"], [entry["id"] for entry in self.host.read_catalog(LANGUAGE_FILE)["components"]])

    def test_existing_ordinary_catalog_gains_empty_language_catalog(self):
        self.create_mod("artwork")
        self.commit()
        self.run_publication()
        ordinary = self.host.read_catalog()
        legacy = self.root / "legacy"
        git(self.root, "clone", "-b", "catalog", str(self.remote), str(legacy))
        git(legacy, "rm", LANGUAGE_FILE)
        git(legacy, *GIT_AUTHOR, "commit", "-m", "Represent the old single-index publication")
        git(legacy, "push", "origin", f"HEAD:{CATALOG_REF}")
        self.run_publication()
        self.assertEqual(ordinary, self.host.read_catalog())
        self.assertEqual([], self.host.read_catalog(LANGUAGE_FILE)["components"])
        self.assertEqual(1, self.host.uploads)

    def test_empty_language_catalog_and_atomic_channel_migration(self):
        folder = self.create_mod("translation")
        self.commit()
        self.run_publication()
        self.assertEqual([], self.host.read_catalog(LANGUAGE_FILE)["components"])
        self.add_language_offers(folder)
        self.commit()
        self.host.fail_catalog_check = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after catalog switch"):
            self.run_publication()
        switched = self.host.read_catalog(LANGUAGE_FILE)
        self.assertEqual([], self.host.read_catalog()["components"])
        self.assertEqual(["translation"], [entry["id"] for entry in switched["components"]])
        self.assertEqual({"translation-v1.0.0", "translation-v1.0.1"}, set(self.host.records))
        self.run_publication()
        self.assertEqual(switched, self.host.read_catalog(LANGUAGE_FILE))
        self.assertEqual({"translation-v1.0.1"}, set(self.host.records))

    def test_changes_advance_only_the_selected_component(self):
        self.create_mod("artwork", minimum="[0.8.10,)")
        self.create_mod("other")
        self.commit()
        self.run_publication()
        initial = self.host.read_catalog()
        self.assertEqual(2, initial["revision"])
        self.assertEqual(["[0.8.10,)", "[1.2.3,)"], [entry["latest"]["engineVersionRange"] for entry in initial["components"]])
        self.assertEqual(1, self.default_calls)

        self.update_payload("other", b"other new image")
        self.commit()
        self.run_publication()
        updated = self.host.read_catalog()
        self.assertEqual(3, updated["revision"])
        self.assertEqual(initial["components"][0], updated["components"][0])
        self.assertEqual("[1.2.3,)", updated["components"][1]["latest"]["engineVersionRange"])
        self.assertEqual({"artwork-v1.0.0", "other-v1.0.1"}, set(self.host.records))
        self.assertEqual(1, self.default_calls)
        (self.repository / "README.md").write_text("unrelated change", encoding="utf-8")
        self.commit()
        self.run_publication()
        self.assertEqual(updated, self.host.read_catalog())
        self.assertEqual(3, self.host.uploads)

    def test_only_changed_release_configuration_publishes_a_version(self):
        self.create_mod("artwork", minimum="[1.0.0,)", folder_name="Artwork Files")
        self.create_mod("other")
        self.commit()
        self.run_publication()
        initial = self.host.read_catalog()
        self.configure_release("artwork", engineVersionRange="[1.0.1,)", releaseNotes="New engine contract.", editions=["Classic", "Remastered"])
        self.commit()
        self.run_publication()
        updated = self.host.read_catalog()
        self.assertEqual(initial["revision"] + 1, updated["revision"])
        self.assertEqual(initial["components"][1], updated["components"][1])
        latest = updated["components"][0]["latest"]
        self.assertEqual("1.0.1", latest["version"])
        self.assertEqual("[1.0.1,)", latest["engineVersionRange"])
        self.assertEqual("New engine contract.", latest["releaseNotes"])
        self.assertEqual(["Classic", "Remastered"], updated["components"][0]["target"]["editions"])
        self.assertEqual(["Classic"], updated["components"][1]["target"]["editions"])

    def test_package_group_can_change_without_resetting_identity(self):
        folder = self.create_mod("artwork")
        descriptor = read_descriptor(folder)
        descriptor["package"] = "Original group"
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        self.commit()
        self.run_publication()
        initial = self.host.read_catalog()["components"][0]

        descriptor["package"] = "Different group"
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        self.commit()
        self.run_publication()
        updated_catalog = self.host.read_catalog()
        updated = updated_catalog["components"][0]
        for key in ("id", "runtimePackageId", "settingsKey", "defaultEnabled"):
            self.assertEqual(initial[key], updated[key])
        self.assertEqual("Different group", updated["groupId"])
        self.assertEqual("Different group", updated["category"])
        self.assertEqual("1.0.1", updated["latest"]["version"])
        self.run_publication()
        self.assertEqual(updated_catalog, self.host.read_catalog())

    def test_girl_next_door_identity_transition_requires_new_engine(self):
        component_id = "girl-next-door"
        self.create_mod(component_id, minimum="[0.8.10,)")
        self.commit()

        def legacy_metadata(descriptor):
            return {**catalog_metadata(descriptor), "runtimePackageId": "Memoria/Girl Next Door", "settingsKey": "Girl Next Door", "category": "Items"}

        with patch("publish.catalog_metadata", legacy_metadata), patch("build.catalog_metadata", legacy_metadata):
            self.run_publication()
        legacy = self.host.read_catalog()
        self.assertEqual("Memoria/Girl Next Door", legacy["components"][0]["runtimePackageId"])

        self.update_payload(component_id, b"new resource")
        self.commit()
        with self.assertRaisesRegex(ValueError, "cannot change stable runtime package"):
            self.run_publication()
        self.assertEqual(legacy, self.host.read_catalog())
        self.assertEqual({"girl-next-door-v1.0.0"}, set(self.host.records))

        self.configure_release(component_id, engineVersionRange="[0.8.11,)")
        self.commit()
        self.run_publication()
        updated = self.host.read_catalog()["components"][0]
        self.assertEqual("Memoria/girl-next-door", updated["runtimePackageId"])
        self.assertEqual("girl-next-door", updated["settingsKey"])
        self.assertEqual("[0.8.11,)", updated["latest"]["engineVersionRange"])
        self.assertEqual({"girl-next-door-v1.0.1"}, set(self.host.records))

    def test_resume_uses_existing_draft_and_pinned_default(self):
        self.create_mod("artwork")
        self.commit()
        self.host.fail_upload = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after upload"):
            self.run_publication()
        self.assertEqual("", git(self.repository, "ls-remote", "origin", CATALOG_REF))
        self.assertTrue(self.host.records["artwork-v1.0.0"]["draft"])
        self.run_publication()
        self.assertEqual(1, self.host.uploads)
        self.assertEqual(1, self.default_calls)
        self.assertEqual(1, self.host.read_catalog()["revision"])

    def test_namespaced_identity_replaces_catalog_atomically_and_resumes_retirement(self):
        previous_id = "girl-next-door"
        component_id = "memoria-girl-next-door"
        folder = self.create_mod(previous_id, minimum="[0.8.11,)")
        self.configure_release(previous_id, version="1.0.3", engineVersionRange="[0.8.11,)")
        self.commit()
        self.run_publication()
        before = self.host.read_catalog()

        descriptor = read_descriptor(folder)
        descriptor["id"] = component_id
        (folder / "mod.json").write_bytes(json_bytes(descriptor))
        (self.repository / "releases.json").write_bytes(json_bytes({component_id: {"engineVersionRange": "[0.8.11,)"}}))
        self.commit()
        with self.assertRaisesRegex(ValueError, "requires Memoria 0.8.12"):
            self.run_publication()
        self.assertEqual(before, self.host.read_catalog())

        self.configure_release(component_id, engineVersionRange="[0.8.12,)")
        self.commit()
        self.host.fail_catalog_check = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after catalog switch"):
            self.run_publication()
        switched = self.host.read_catalog()
        self.assertEqual([component_id], [entry["id"] for entry in switched["components"]])
        self.assertEqual("1.0.4", switched["components"][0]["latest"]["version"])
        self.assertEqual({"girl-next-door-v1.0.3", "memoria-girl-next-door-v1.0.4"}, set(self.host.records))
        self.run_publication()
        self.assertEqual(switched, self.host.read_catalog())
        self.assertEqual({"memoria-girl-next-door-v1.0.4"}, set(self.host.records))

    def test_resume_cleanup_without_changing_catalog_or_other_release(self):
        self.create_mod("artwork")
        self.create_mod("other")
        self.commit()
        self.run_publication()

        self.update_payload("artwork", b"changed image")
        self.commit()
        self.host.fail_catalog_check = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after catalog switch"):
            self.run_publication()
        self.assertEqual({"artwork-v1.0.0", "artwork-v1.0.1", "other-v1.0.0"}, set(self.host.records))
        after_switch = self.host.read_catalog()
        self.run_publication()
        self.assertEqual(after_switch, self.host.read_catalog())
        self.assertEqual({"artwork-v1.0.1", "other-v1.0.0"}, set(self.host.records))
        self.assertEqual(3, self.host.uploads)

    def test_changed_draft_bytes_are_not_overwritten(self):
        self.create_mod("artwork")
        self.commit()
        self.host.fail_upload = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after upload"):
            self.run_publication()
        self.host.records["artwork-v1.0.0"]["assets"][0]["digest"] = "sha256:" + "0" * 64
        with self.assertRaisesRegex(ValueError, "does not match reproducible bytes"):
            self.run_publication()
        self.assertEqual(1, self.host.uploads)
        self.assertEqual("", git(self.repository, "ls-remote", "origin", CATALOG_REF))

    def test_replaces_zero_byte_starter_asset(self):
        self.create_mod("artwork")
        self.commit()
        self.host.fail_upload = True
        with self.assertRaisesRegex(RuntimeError, "interrupted after upload"):
            self.run_publication()
        self.host.records["artwork-v1.0.0"]["assets"][0].update(state="starter", size=0, digest=None)
        self.run_publication()
        self.assertEqual(2, self.host.uploads)
        self.assertEqual(1, self.host.read_catalog()["revision"])


if __name__ == "__main__":
    unittest.main()

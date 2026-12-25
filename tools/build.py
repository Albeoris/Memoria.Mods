"""Build a reproducible native mod ZIP from one authoring folder."""

import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
from struct import unpack
from urllib.request import urlopen
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo
from zlib import crc32


SOURCE_ID = "memoria-official"
REPOSITORY = "Albeoris/Memoria.Mods"
ENGINE_RELEASE_URL = "https://github.com/Albeoris/Memoria.FF8/releases/latest"
VERSION = re.compile(r"(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})")
NUGET_MINIMUM = re.compile(r"(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,9})(?:\.([1-9][0-9]{0,9}))?(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?")
COMPONENT_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_ASSET_SIZE = 2 * 1024**3
CHUNK_SIZE = 1024**2
LFS_POINTER = b"version https://git-lfs.github.com/spec/v1"
MAX_PNG_SIZE = 64 * 1024**2
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
DESCRIPTOR_FIELDS = {"id", "name", "package", "description"}
LANGUAGE_FIELDS = {"kind", "languageOffers"}
DEPENDENCY_FIELDS = {"kind", "nativeVariants"}
OPTIONAL_TYPED_FIELDS = {"dependencies"}
COMPATIBILITY_FILE = "compatibility.json"
COMPATIBILITY_METADATA = {"parent", "targetProfile", "executableSha256", "fingerprintFormat", "requiredCapabilities", "sections"}
COMPATIBILITY_OPTIONAL_METADATA = {"profileAdmission"}
PROFILE_ADMISSION_CAPABILITY = "junction-profile-admission-v1"
SOURCE_PROFILES_CAPABILITY = "junction-source-profiles-v1"
SOURCE_LIBRARIES_CAPABILITY = "junction-source-libraries-v1"
SOURCE_ATTRIBUTION_CAPABILITY = "junction-source-attribution-v1"
UNUSED_ENEMY_OPCODE_CAPABILITY = "junction-unused-enemy-opcode-v1"
DRAW_POINT_DATA_CONTRACT = "native-draw-point-data-v1"
GUID = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")
COMPATIBILITY_DECODERS = {"native-angel-wing-v1", "native-battle-action-formulas-v1", "native-battle-damage-stages-v1", DRAW_POINT_DATA_CONTRACT, "native-draw-point-definition-v1", "native-effect-particle-script-v1", "native-scan-text-v1", "native-seed-salary-v1", "native-weapon-damage-v1",
                          "native-triple-triad-definitions-v1", "native-triple-triad-text-v1"}
COMPATIBILITY_CONTRACTS = COMPATIBILITY_DECODERS | {"native-combat-formulas-v1", "native-gunblade-triggers-v1", "native-battle-command-variants-v1", "native-battle-status-barriers-v1", "native-elemental-defense-v1", "native-devour-rules-v1", "native-guardian-boost-v1", "native-battle-enemy-variants-v1", "native-battle-damage-preparation-v1", "native-battle-draw-v1", "native-battle-presentation-30hz-v1", "native-battle-stage-motion-v1", "native-command-selection-v1", "native-effect-presentation-v1", "native-effect-program-alias-v1", "native-healing-program-alias-v1", "native-cannon-smoke-alias-v1", "native-ice-wind-alias-v1", "native-cinematic-program-alias-v1", "native-enemy-fixed-level-v1", "native-field-script-v1", "native-gf-ability-identities-v1", "native-gf-rules-v1", "native-gameplay-rules-v1", "native-menu-rules-v1", "native-post-action-hp-cost-v1", "native-primary-damage-limit-v1", "native-startup-slides-v1", "native-status-timing-v1", "native-tutorial-unavailability-v1", "saved-stock-identities-v1"}
COMPATIBILITY_CAPABILITIES = COMPATIBILITY_CONTRACTS | {"native-battle-barrier-charges-v1", "native-extended-battle-item-arrangement-v1", "native-duel-chords-v1", "native-duel-button-bindings-v1", "native-guardian-boost-warning-v1", "native-battle-damage-variance-v1", "native-battle-draw-fixed-roll-v1", "native-battle-ai-slot-pairs-v1", "native-battle-model-tables-v1", "native-rear-facing-commands-v1", "native-consumable-reflect-v1", "native-summon-item-guardian-recovery-v1", "native-entity-shatter-v1", "native-refinement-unlock-notices-v1", "native-poison-elemental-affinity-v1", PROFILE_ADMISSION_CAPABILITY, SOURCE_PROFILES_CAPABILITY, SOURCE_LIBRARIES_CAPABILITY, SOURCE_ATTRIBUTION_CAPABILITY, UNUSED_ENEMY_OPCODE_CAPABILITY, "native-battle-multi-item-v1", "native-classic-wait-config-v1", "native-experience-distribution-v1", "native-counted-field-items-v1", "native-healing-stat-v1", "native-limit-turn-policy-v1", "native-card-protection-v1", "native-magazine-line-spacing-v1", "native-triple-triad-turn-clock-v1", "native-triple-triad-random-level-v1", "native-target-missing-hp-power-v1", "native-innate-status-miss-feedback-v1", "native-targetless-action-failure-v1", "native-enemy-status-protection-v1", "native-duel-sparse-links-v1", "native-return-damage-routing-v1"}
JUNCTION_VERSION = r"[0-9]{1,19}(?:\.[0-9]{1,9})?"
MAX_COMPATIBILITY_ARCHIVE = 16 * 1024**2
MAX_COMPATIBILITY_UNPACKED = 32 * 1024**2
LOCALE = re.compile(r"[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-(?:[A-Z]{2}|[0-9]{3}))?(?:-[a-z0-9]{5,8}|-[0-9][a-z0-9]{3})*")
CATALOG_FIELDS = ("id", "groupId", "runtimePackageId", "settingsKey", "name", "description", "category", "format", "delivery", "defaultEnabled", "target")
RELEASE_CONFIG = "releases.json"
UNSUPPORTED_PAYLOAD_TYPES = {".exe", ".dll", ".so", ".dylib", ".bat", ".cmd", ".ps1", ".msi", ".lnk"}
RESERVED_PATH = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.IGNORECASE)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def version_key(version):
    match = VERSION.fullmatch(version) if isinstance(version, str) else None
    require(match is not None, f"Expected a stable major.minor.patch version, got {version!r}")
    result = tuple(map(int, match.groups()))
    require(all(part <= 2147483647 for part in result), f"Version is out of range: {version}")
    return result


def engine_range(value):
    require(isinstance(value, str) and value.startswith("[") and value.endswith(",)"),
            "Engine requirements use [minimum,) with an inclusive minimum")
    match = NUGET_MINIMUM.fullmatch(value[1:-2])
    require(match and all(int(part) <= 2147483647 for part in match.groups()[:4] if part is not None),
            f"Invalid normalized NuGet minimum: {value}")
    identifiers = (match[5] or "").split(".")
    require(all(not item.isdigit() or len(item) == 1 or not item.startswith("0") for item in identifiers),
            f"Invalid prerelease minimum: {value}")
    return value


def latest_engine_range():
    with urlopen(ENGINE_RELEASE_URL, timeout=30) as response:
        prefix = ENGINE_RELEASE_URL.removesuffix("latest") + "tag/v"
        url = response.geturl()
        require(url.startswith(prefix), f"Unexpected stable engine release URL: {url}")
        version = url.removeprefix(prefix)
    version_key(version)
    return f"[{version},)"


def json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Repeated JSON property: {key}")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def validate_path(path):
    require(isinstance(path, str), f"Expected a resource path, got {path!r}")
    for part in path.split("/"):
        require(part and part not in {".", ".."} and not part.endswith((" ", "."))
                and not RESERVED_PATH.match(part) and not re.search(r'[<>:"\\|?*\x00-\x1f]', part),
                f"Non-portable resource path: {path!r}")


def validate_target(target):
    require(isinstance(target, dict) and set(target) == {"game", "editions", "languages"},
            "Target must declare game, editions and languages")
    require(target["game"] == "FFVIII", "Supported game is FFVIII")
    editions = target["editions"]
    require(isinstance(editions, list) and editions and all(value in ("Classic", "Remastered") for value in editions)
            and len(editions) == len(set(editions)), "Target editions must be Classic or Remastered")
    languages = target["languages"]
    require(isinstance(languages, list) and languages
            and (languages == ["*"] or all(isinstance(value, str) and re.fullmatch(r"[a-z]{2}", value) for value in languages))
            and len(languages) == len(set(languages)), "Target must use [\"*\"] or distinct two-letter language codes")


def validate_catalog_component(component, component_id):
    require(COMPONENT_ID.fullmatch(component_id) and len(component_id) <= 80, f"Invalid component ID: {component_id}")
    for key in CATALOG_FIELDS:
        if key not in {"defaultEnabled", "target"}:
            require(isinstance(component.get(key), str) and component[key].strip(), f"{component_id}: missing {key}")
    require(component["format"] == "memoria-native" and component["delivery"] == "download",
            f"{component_id}: expected a downloadable native mod")
    expected_activation = "languageOffers" not in component and "nativeVariants" not in component
    require(component.get("defaultEnabled") is expected_activation, f"{component_id}: defaultEnabled must be {str(expected_activation).lower()}")
    require("requiresExplicitEnable" not in component or expected_activation and isinstance(component["requiresExplicitEnable"], bool),
            f"{component_id}: requiresExplicitEnable must be a boolean on an ordinary package")
    validate_path(component["runtimePackageId"])
    require(component["runtimePackageId"].startswith("Memoria/") and component["runtimePackageId"].count("/") == 1,
            f"{component_id}: runtime package must be a direct child of Memoria")
    validate_target(component.get("target"))


def language_target(offers):
    return variant_target(pair for offer in offers for pair in offer["nativeVariants"])


def variant_target(pairs):
    pairs = list(pairs)
    return {
        "game": "FFVIII",
        "editions": sorted({pair["edition"] for pair in pairs}),
        "languages": sorted({pair["language"] for pair in pairs}),
    }


def validate_native_variants(pairs, context):
    require(isinstance(pairs, list) and pairs, f"{context}: nativeVariants must be nonempty")
    seen = set()
    for pair in pairs:
        require(isinstance(pair, dict) and set(pair) == {"edition", "language"}, f"{context}: invalid native variant")
        edition, language = pair["edition"], pair["language"]
        require(edition in ("Classic", "Remastered") and isinstance(language, str) and re.fullmatch(r"[a-z]{2}", language) and language != "jp",
                f"{context}: invalid native edition and base language")
        require((edition, language) not in seen, f"{context}: repeated native variant")
        seen.add((edition, language))


def validate_language_offers(offers):
    require(isinstance(offers, list) and offers, "Language packages require at least one language offer")
    options = set()
    for offer in offers:
        require(isinstance(offer, dict) and set(offer) == {"locale", "label", "option", "nativeVariants"},
                "Language offers must declare locale, label, option and nativeVariants")
        locale = offer["locale"]
        require(isinstance(locale, str) and LOCALE.fullmatch(locale) and locale.split("-")[0] != "jp",
                f"Invalid display-language tag: {locale!r}")
        for field in ("label", "option"):
            value = offer[field]
            require(isinstance(value, str) and value.strip() == value and value and not re.search(r"[\x00-\x1f\x7f-\x9f]", value),
                    f"{locale}: {field} must be nonblank text without control characters")
        option = offer["option"]
        require(option.casefold() not in options, f"Repeated language option: {option}")
        options.add(option.casefold())
        validate_native_variants(offer["nativeVariants"], locale)


def validate_dependency_ids(ids, owner):
    require(isinstance(ids, list) and len(ids) <= 32 and all(isinstance(value, str) and len(value) <= 80 and COMPONENT_ID.fullmatch(value) and value != owner for value in ids)
            and len(ids) == len(set(ids)), f"{owner}: invalid or duplicate dependency IDs")


def entry_mode(path):
    info = path.lstat()
    require(not stat.S_ISLNK(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            f"Symbolic links and reparse points are forbidden: {path}")
    return info.st_mode


def read_descriptor(folder):
    require(stat.S_ISDIR(entry_mode(folder)), f"Bad component folder: {folder}")
    path = folder / "mod.json"
    require((path.exists() or path.is_symlink()) and stat.S_ISREG(entry_mode(path)), f"Missing regular mod.json in {folder}")
    descriptor = read_json(path)
    require(isinstance(descriptor, dict) and DESCRIPTOR_FIELDS <= descriptor.keys(),
            f"{path}: descriptor must declare id, name, package and description")
    kind = descriptor.get("kind")
    allowed_fields = {"language": LANGUAGE_FIELDS, "dependency": DEPENDENCY_FIELDS}
    if kind == "compatibility":
        require(descriptor.keys() == DESCRIPTOR_FIELDS | {"kind"} and descriptor["package"] == "Compatibility", f"{path}: invalid Compatibility descriptor")
    elif "kind" in descriptor:
        required = allowed_fields.get(kind) if isinstance(kind, str) else None
        require(required is not None and required <= descriptor.keys() and descriptor.keys() <= DESCRIPTOR_FIELDS | required | OPTIONAL_TYPED_FIELDS
                and descriptor["package"] == "Localization", f"{path}: invalid typed Localization descriptor")
        if kind == "language":
            validate_language_offers(descriptor["languageOffers"])
        else:
            validate_native_variants(descriptor["nativeVariants"], descriptor["id"])
    else:
        require(descriptor.keys() <= DESCRIPTOR_FIELDS | {"requiresExplicitEnable"}, f"{path}: ordinary descriptor must declare id, name, package and description with optional requiresExplicitEnable")
        require(isinstance(descriptor.get("requiresExplicitEnable", False), bool), f"{path}: requiresExplicitEnable must be a boolean")
    component_id = descriptor["id"]
    require(isinstance(component_id, str) and len(component_id) <= 80 and COMPONENT_ID.fullmatch(component_id),
            f"{path}: invalid descriptor ID")
    validate_dependency_ids(descriptor.get("dependencies", []), component_id)
    validate_path(component_id)
    require(isinstance(descriptor["name"], str) and descriptor["name"].strip(), f"{path}: name must be text")
    package = descriptor["package"]
    require(isinstance(package, str) and package.strip() and not re.search(r"[\x00-\x1f\x7f-\x9f]", package),
            f"{path}: package must be nonblank text without control characters")
    descriptions = descriptor["description"]
    require(isinstance(descriptions, dict) and "en" in descriptions
            and all(re.fullmatch(r"[a-z]{2}", key) and isinstance(value, str) and value.strip() for key, value in descriptions.items()),
            f"{path}: description must contain nonempty text keyed by two-letter language codes, including en")
    return descriptor


def catalog_metadata(descriptor):
    component_id = descriptor["id"]
    component = {
        "id": component_id, "groupId": descriptor["package"], "runtimePackageId": f"Memoria/{component_id}",
        "settingsKey": component_id, "name": descriptor["name"], "description": descriptor["description"]["en"],
        "category": descriptor["package"], "format": "memoria-native", "delivery": "download", "defaultEnabled": True,
        "target": {"game": "FFVIII", "editions": ["Classic"], "languages": ["*"]},
    }
    if descriptor.get("kind") == "language":
        offers = descriptor["languageOffers"]
        component.update(groupId="Memoria", defaultEnabled=False, target=language_target(offers), languageOffers=offers)
    elif descriptor.get("kind") == "dependency":
        variants = descriptor["nativeVariants"]
        component.update(groupId="Memoria", defaultEnabled=False, target=variant_target(variants), nativeVariants=variants)
    elif descriptor.get("kind") == "compatibility":
        component.update(kind="compatibility", defaultEnabled=False)
    elif descriptor.get("requiresExplicitEnable", False):
        component["requiresExplicitEnable"] = True
    return component


def valid_compatibility_id(value):
    return isinstance(value, str) and len(value) <= 80 and COMPONENT_ID.fullmatch(value) is not None


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9]{64}", value) is not None


def validate_substituted_requirements(substitutions, parent_id):
    require(isinstance(substitutions, list) and len(substitutions) <= 64
            and all(isinstance(item, str) and GUID.fullmatch(item) and UUID(item).int != 0
                    and item.lower() != parent_id.lower() for item in substitutions)
            and len(substitutions) == len({item.lower() for item in substitutions}),
            "Invalid compatibility profile substitute requirements")


def validate_source_profiles(profiles, parent_id):
    require(isinstance(profiles, list) and 1 <= len(profiles) <= 16, "Invalid compatibility source profiles")
    ids = set()
    selections = set()
    for profile in profiles:
        require(isinstance(profile, dict) and set(profile) == {"id", "hextSha256", "librarySha256", "substitutedRequirements"}
                and valid_compatibility_id(profile["id"]) and profile["id"] not in ids, "Invalid or duplicate compatibility source profile")
        ids.add(profile["id"])
        digests = profile["hextSha256"]
        require(isinstance(digests, list) and 1 <= len(digests) <= 128 and all(valid_digest(item) for item in digests),
                "A source profile requires valid HEXT digests")
        selection = frozenset(item.lower() for item in digests)
        require(len(selection) == len(digests) and selection not in selections, "Duplicate HEXT digest or ambiguous source profile")
        selections.add(selection)
        libraries = profile["librarySha256"]
        require(isinstance(libraries, dict) and len(libraries) <= 128, "Invalid source profile library map")
        for path, digest in libraries.items():
            compatibility_path(path)
            require(path.endswith(".dll") and valid_digest(digest), "Invalid source profile library or digest")
        validate_substituted_requirements(profile["substitutedRequirements"], parent_id)


def validate_compatibility_metadata(metadata):
    target_profile = metadata.get("targetProfile")
    require(valid_compatibility_id(target_profile) and valid_digest(metadata.get("executableSha256"))
            and metadata.get("fingerprintFormat") == "hext-rva-write-le-v1", "Invalid compatibility target or fingerprint format")
    parent = metadata.get("parent")
    require(isinstance(parent, dict) and set(parent) == {"format", "id", "versionRange"} and parent["format"] == "junction", "Invalid compatibility parent")
    parent_id = parent["id"]
    require(isinstance(parent_id, str) and GUID.fullmatch(parent_id)
            and UUID(parent_id).int != 0, "Invalid compatibility parent ID")
    parent_range = parent["versionRange"]
    match = re.fullmatch(rf"\[({JUNCTION_VERSION}),(?:({JUNCTION_VERSION})\]|\))", parent_range) if isinstance(parent_range, str) else None
    require(match is not None and (match[2] is None or Decimal(match[1]) <= Decimal(match[2])), "Invalid compatibility parent version range")
    capabilities = metadata.get("requiredCapabilities")
    require(isinstance(capabilities, list) and 0 < len(capabilities) <= 128 and all(valid_compatibility_id(item) for item in capabilities)
            and len(capabilities) == len(set(capabilities)), "Invalid compatibility capabilities")
    require((PROFILE_ADMISSION_CAPABILITY in capabilities) == ("profileAdmission" in metadata),
            "The profile admission metadata and capability must be declared together")
    admission = metadata.get("profileAdmission")
    has_profiles = isinstance(admission, dict) and "sourceProfiles" in admission
    require((SOURCE_PROFILES_CAPABILITY in capabilities) == has_profiles, "Source profiles and their capability must be declared together")
    if "profileAdmission" in metadata:
        classic_english = metadata.get("target") == {"game": "FFVIII", "editions": ["Classic"], "languages": ["en"]}
        if has_profiles:
            require(classic_english and set(admission) == {"sourceProfiles"}, "Source profiles require a Classic English target and a separate admission")
            validate_source_profiles(admission["sourceProfiles"], parent_id)
        else:
            require(classic_english and match[1] == match[2], "A profile admission requires an exact Classic English parent version")
            require(isinstance(admission, dict) and set(admission) == {"parentArchiveSha256", "substitutedRequirements"}
                    and valid_digest(admission["parentArchiveSha256"]), "Invalid compatibility profile admission")
            validate_substituted_requirements(admission["substitutedRequirements"], parent_id)
    sections = metadata.get("sections")
    require(isinstance(sections, list) and 0 < len(sections) <= 1024, "Invalid compatibility sections")
    seen = set()
    for section in sections:
        require(isinstance(section, dict) and {"id", "context"} <= section.keys() <= {"id", "writeFingerprint", "directiveFingerprint", "context"}
                and valid_compatibility_id(section["id"]) and section["id"] not in seen, "Invalid or duplicate compatibility section")
        seen.add(section["id"])
        fingerprints = (section.get("writeFingerprint"), section.get("directiveFingerprint"))
        require(any(fingerprints) and all(item is None or valid_digest(item) for item in fingerprints), "Invalid compatibility section fingerprint")
        context = section["context"]
        require(isinstance(context, dict) and set(context) == {"imageBase", "addressOrigin", "protectionRequests"}
                and uint(context["imageBase"]) and type(context["addressOrigin"]) is int and -(2**31) < context["addressOrigin"] < 2**31,
                "Invalid compatibility directive context")
        requests = context["protectionRequests"]
        require(isinstance(requests, list) and len(requests) <= 64
                and all(isinstance(request, dict) and set(request) == {"address", "length"} and uint(request["address"])
                        and uint(request["length"]) and request["length"] > 0 and request["address"] + request["length"] <= 2**31 for request in requests),
                "Invalid compatibility protection ranges")


def uint(value):
    return type(value) is int and 0 <= value < 2**32


def compatibility_path(path):
    require(isinstance(path, str) and 0 < len(path) <= 240 and path == path.lower(), "Compatibility paths must be lowercase portable paths")
    validate_path(path)


def validate_compatibility_translations(translations, name):
    require(isinstance(translations, dict) and "en" in translations and all(
        re.fullmatch(r"[a-z]{2}", locale) and isinstance(value, str) and value.strip()
        and not re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]" if name == "description" else r"[\x00-\x1f\x7f-\x9f]", value)
        for locale, value in translations.items()), f"Invalid compatibility feature {name} translations")


def read_compatibility(paths, component_id, version):
    require(COMPATIBILITY_FILE in paths and paths[COMPATIBILITY_FILE].stat().st_size <= 1024**2, "A compatibility package requires a bounded compatibility.json")
    source = read_json(paths[COMPATIBILITY_FILE])
    fields = COMPATIBILITY_METADATA | {"schemaVersion", "kind", "id", "target", "features"}
    require(isinstance(source, dict) and fields <= source.keys() <= fields | COMPATIBILITY_OPTIONAL_METADATA | {"sourceAttributions"}
            and type(source["schemaVersion"]) is int and source["schemaVersion"] == 1 and source["id"] == component_id and source["kind"] == "compatibility",
            "Invalid compatibility authoring manifest")
    validate_compatibility_metadata(source)
    target = source.pop("target")
    validate_target(target)
    capabilities = set(source["requiredCapabilities"])
    require(capabilities <= COMPATIBILITY_CAPABILITIES, "Unknown native compatibility capability")
    sections = {section["id"] for section in source["sections"]}
    features = source["features"]
    require(isinstance(features, list) and 0 < len(features) <= 1024, "Invalid compatibility features")
    feature_ids = set()
    feature_owners = {}
    profile_libraries = {profile["id"]: profile["librarySha256"] for profile in source.get("profileAdmission", {}).get("sourceProfiles", [])}
    profile_ids = set(profile_libraries)
    claimed_libraries = {}
    mounts = {}
    for feature in features:
        fields = {"id", "name", "description", "requiresAll", "mount", "defaultEnabled"}
        require(isinstance(feature, dict) and fields <= feature.keys() <= fields | {"requiresResources", "decode", "covers", "notice", "reviewedEquivalent", "sourceLibraries", "profiles", "unusedEnemyOpcode"}
                and valid_compatibility_id(feature["id"]) and type(feature["defaultEnabled"]) is bool,
                "Invalid or duplicate compatibility feature")
        feature_ids.add(feature["id"])
        if "profiles" in feature:
            profiles = feature["profiles"]
            require(isinstance(profiles, list) and 0 < len(profiles) <= len(profile_ids)
                    and all(isinstance(item, str) and item in profile_ids for item in profiles)
                    and len(profiles) == len(set(profiles)), "A feature requires distinct declared source profiles")
        scope = feature.get("profiles", profile_ids or {None})
        claimed = feature_owners.setdefault(feature["id"], set())
        require(claimed.isdisjoint(scope), "Invalid or duplicate compatibility feature")
        claimed.update(scope)
        if "sourceLibraries" in feature:
            libraries = feature["sourceLibraries"]
            require("profileAdmission" in source and SOURCE_LIBRARIES_CAPABILITY in capabilities
                    and isinstance(libraries, list) and 0 < len(libraries) <= 64, "Source libraries require profile admission and the source library capability")
            for path in libraries:
                compatibility_path(path)
                claimed_profiles = claimed_libraries.setdefault(path, set())
                require(path.endswith(".dll") and claimed_profiles.isdisjoint(scope), "Each source library must identify a distinct parent DLL in its profile")
                require(not profile_libraries or all(path in profile_libraries[key] for key in scope), "Each selected profile must pin the source library digest")
                claimed_profiles.update(scope)
        validate_compatibility_translations(feature["name"], "name")
        validate_compatibility_translations(feature["description"], "description")
        requirements = feature["requiresAll"]
        require(isinstance(requirements, list) and (requirements or "profileAdmission" in source)
                and all(isinstance(item, str) and item in sections for item in requirements)
                and len(requirements) == len(set(requirements)), "A compatibility feature requires distinct declared sections")
        if "covers" in feature:
            covers = feature["covers"]
            require(isinstance(covers, list) and all(isinstance(item, str) and item in requirements for item in covers)
                    and len(covers) == len(set(covers)), "Covered compatibility sections must be distinct required sections")
        resources = feature.get("requiresResources")
        require(resources is None or isinstance(resources, list) and len(resources) <= 64, "Invalid compatibility resource requirements")
        for resource in resources or []:
            require(isinstance(resource, dict) and {"path", "sha256"} <= resource.keys() <= {"path", "sha256", "alternateSha256"}
                    and valid_digest(resource["sha256"]), "Invalid compatibility resource requirement")
            alternatives = resource.get("alternateSha256")
            require(alternatives is None or isinstance(alternatives, list) and len(alternatives) <= 8
                    and all(valid_digest(item) for item in alternatives) and resource["sha256"].lower() not in {item.lower() for item in alternatives}
                    and len(alternatives) == len({item.lower() for item in alternatives}), "Invalid alternate compatibility resource digests")
            compatibility_path(resource["path"])
        feature_mounts = feature["mount"]
        decoders = feature.get("decode")
        if "unusedEnemyOpcode" in feature:
            check = feature["unusedEnemyOpcode"]
            require(UNUSED_ENEMY_OPCODE_CAPABILITY in capabilities and feature.get("reviewedEquivalent") is True
                    and not feature["requiresAll"] and not feature.get("requiresResources") and "sourceLibraries" not in feature
                    and isinstance(check, dict) and set(check) == {"documentSha256", "opcode"}
                    and valid_digest(check["documentSha256"]) and type(check["opcode"]) is int and 1 <= check["opcode"] <= 61,
                    "An unused enemy opcode requires a reviewed notice, document digest and valid opcode")
            require(profile_ids and all(check["documentSha256"].lower() in {digest.lower() for digest in profile["hextSha256"]}
                                        for profile in source["profileAdmission"]["sourceProfiles"] if profile["id"] in scope),
                    "Every selected source profile must pin the reviewed enemy opcode document")
        require("reviewedEquivalent" not in feature or ("notice" in feature and type(feature["reviewedEquivalent"]) is bool), "Reviewed equivalence requires a compatibility notice")
        require(isinstance(feature_mounts, list), "Invalid compatibility mounts")
        if "notice" in feature:
            validate_compatibility_translations(feature["notice"], "notice")
            require(not (feature["defaultEnabled"] or feature_mounts or decoders or feature.get("covers")), "A compatibility notice cannot enable a payload or claim coverage")
        else:
            require(feature_mounts or decoders, "A compatibility feature requires native payload mounts or approved decoders")
        used = set()
        for mount in feature_mounts:
            require(isinstance(mount, dict) and set(mount) == {"contract", "path"} and isinstance(mount["contract"], str)
                    and mount["contract"] != DRAW_POINT_DATA_CONTRACT
                    and mount["contract"] in COMPATIBILITY_CONTRACTS & capabilities, "A compatibility mount requires a declared native contract")
            path = mount["path"]
            compatibility_path(path)
            require(path not in {COMPATIBILITY_FILE, "mod.json"} and path.endswith(".json") and path in paths and path not in used
                    and (path not in mounts or mounts[path] == mount["contract"]), "Invalid, unavailable or conflicting compatibility mount path")
            used.add(path)
            mounts[path] = mount["contract"]
        require(decoders is None or isinstance(decoders, list) and len(decoders) <= 8, "Invalid compatibility decoders")
        used_decoders = set()
        for decoder in decoders or []:
            require(isinstance(decoder, dict) and isinstance(decoder.get("contract"), str)
                    and decoder["contract"] in COMPATIBILITY_DECODERS & capabilities
                    and isinstance(decoder.get("section"), str) and decoder["section"] in requirements, "A compatibility decoder requires a declared decoder contract and section")
            grouped = decoder["contract"] == DRAW_POINT_DATA_CONTRACT
            fields = {"contract", "section", "documentSha256"} if grouped else {"contract", "section"}
            require(set(decoder) == fields and (not grouped or valid_digest(decoder["documentSha256"])),
                    "A grouped compatibility decoder requires its exact source document fingerprint")
            key = (decoder["contract"], decoder["section"])
            require(key not in used_decoders, "Duplicate compatibility decoder")
            used_decoders.add(key)
    require((SOURCE_ATTRIBUTION_CAPABILITY in capabilities) == ("sourceAttributions" in source),
            "Source attribution metadata requires its native capability")
    if "sourceAttributions" in source:
        attributions = source["sourceAttributions"]
        require("profileAdmission" in source and isinstance(attributions, list) and 0 < len(attributions) <= 64,
                "Source attributions require an authenticated parent profile")
        attributed = set()
        for attribution in attributions:
            require(isinstance(attribution, dict) and set(attribution) == {"source", "requiresFeatures"}
                    and isinstance(attribution["source"], str) and 0 < len(attribution["source"]) <= 240
                    and attribution["source"].lower() not in attributed, "Invalid or duplicate compatibility source attribution")
            name = attribution["source"]
            attributed.add(name.lower())
            required = attribution["requiresFeatures"]
            require(isinstance(required, list) and 0 < len(required) <= 64 and
                    all(isinstance(item, str) and item in feature_ids for item in required) and len(set(required)) == len(required),
                    "A source attribution must name distinct features from this package")
            if name.startswith("LoadLibrary "):
                path = name[len("LoadLibrary "):]
                compatibility_path(path)
                require(path.endswith(".dll") and path == path.lower() and path not in claimed_libraries,
                        "A source attribution requires a distinct parent DLL")
            else:
                require(name in {"FFNx ff8_fps_limiter=2", "FFNx use_external_sfx=true"}, "Unsupported FFNx source attribution")
    require(set(paths) == set(mounts) | {COMPATIBILITY_FILE, "mod.json"}, "Compatibility payload contains unmounted files")
    for path, contract in mounts.items():
        payload = read_json(paths[path])
        require(isinstance(payload, dict), f"{path}: a native compatibility payload must be a JSON object")
        if contract == "native-battle-damage-stages-v1" and payload.get("stage") in ("ProtectCharges", "ReflectCharges", "ShellCharges"):
            require("native-battle-barrier-charges-v1" in capabilities, f"{path}: missing native-battle-barrier-charges-v1")
        if contract == "native-battle-damage-stages-v1" and payload.get("stage") == "DamageVarianceRadius":
            require("native-battle-damage-variance-v1" in capabilities, f"{path}: missing native-battle-damage-variance-v1")
        if contract == "native-battle-draw-v1" and isinstance(payload.get("cast"), dict) and payload["cast"].get("consumeRandom") is False:
            require("native-battle-draw-fixed-roll-v1" in capabilities, f"{path}: missing native-battle-draw-fixed-roll-v1")
    metadata = {key: source[key] for key in sorted(COMPATIBILITY_METADATA | (COMPATIBILITY_OPTIONAL_METADATA & source.keys()))}
    return target, metadata, json_bytes({**source, "version": version})


def read_release_configuration(root):
    path = root / RELEASE_CONFIG
    if not path.exists() and not path.is_symlink():
        return {}
    require(stat.S_ISREG(entry_mode(path)), f"Invalid release configuration: {path}")
    configuration = read_json(path)
    require(isinstance(configuration, dict), "Release configuration must be keyed by descriptor ID")
    for component_id, release in configuration.items():
        require(COMPONENT_ID.fullmatch(component_id) and isinstance(release, dict)
                and set(release) <= {"version", "engineVersionRange", "releaseNotes", "editions"}, f"Invalid release configuration for {component_id}")
        if "editions" in release:
            validate_target({"game": "FFVIII", "editions": release["editions"], "languages": ["*"]})
        if "version" in release:
            version_key(release["version"])
        if "engineVersionRange" in release:
            engine_range(release["engineVersionRange"])
        require(isinstance(release.get("releaseNotes", ""), str), f"{component_id}: releaseNotes must be text")
    return configuration


def digest_stream(stream, limit=None):
    digest = hashlib.sha256()
    size = 0
    for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
        size += len(chunk)
        require(limit is None or size <= limit, "File exceeds its declared size")
        digest.update(chunk)
    return size, digest.hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return digest_stream(stream)


def payload_files(folder):
    known_paths = set()
    files = {}
    notice = None
    pending = [folder]
    while pending:
        for path in sorted(pending.pop().iterdir()):
            relative = path.relative_to(folder)
            name = relative.as_posix()
            validate_path(name)
            require("mod.ini" not in name.casefold().split("/"), f"Player-owned mod.ini is forbidden in the payload: {name}")
            require(name.casefold() not in known_paths, f"Case-colliding payload entry: {name}")
            known_paths.add(name.casefold())
            mode = entry_mode(path)
            namespace = relative.parts[0]
            if namespace.casefold() == "items":
                require(namespace == "items" and (name != "items" or stat.S_ISDIR(mode)), f"Use the exact items/ directory: {name}")
            if name == "NOTICE.md":
                require(stat.S_ISREG(mode), f"Invalid notice in {folder}")
                notice = path
                continue
            if stat.S_ISDIR(mode):
                pending.append(path)
                continue
            require(stat.S_ISREG(mode) and path.suffix.lower() not in UNSUPPORTED_PAYLOAD_TYPES,
                    f"Unsupported payload entry: {name}")
            with path.open("rb") as stream:
                require(stream.read(len(LFS_POINTER)) != LFS_POINTER, f"Unhydrated Git LFS pointer: {name}")
            files[name] = path
    require("mod.json" in files, f"Missing exact-case mod.json in {folder}")
    return files, notice


def resolve_image(document, image):
    require(isinstance(image, str), f"{document}: image must be a resource path")
    parts = [] if image.startswith("/") else document.split("/")[:-1]
    for part in image.removeprefix("/").split("/"):
        if part == ".":
            continue
        if part == "..":
            require(parts, f"{document}: image path escapes the package: {image}")
            parts.pop()
        else:
            validate_path(part)
            parts.append(part)
    return "/".join(parts)


def validate_png(path, name):
    prefix = f"{name}: invalid PNG"
    file_size = path.stat().st_size
    require(file_size <= MAX_PNG_SIZE, f"{prefix}: file exceeds 64 MiB")
    with path.open("rb") as stream:
        require(stream.read(8) == PNG_SIGNATURE, f"{prefix}: incorrect signature")
        color = None
        palette = False
        image_data_size = 0
        reading_image_data = False
        image_data_ended = False
        while True:
            header = stream.read(8)
            require(len(header) == 8, f"{prefix}: missing IEND or incomplete chunk header")
            size, kind = unpack(">I4s", header)
            require(size <= file_size - stream.tell() - 4 and kind.isalpha() and kind[2:3].isupper(),
                    f"{prefix}: invalid chunk length or type")
            data = stream.read(size)
            checksum = stream.read(4)
            require(len(data) == size and len(checksum) == 4 and crc32(data, crc32(kind)) == int.from_bytes(checksum, "big"),
                    f"{prefix}: invalid {kind.decode('ascii')} CRC")
            require(color is not None or kind == b"IHDR", f"{prefix}: missing initial IHDR")
            if kind == b"IHDR":
                require(color is None and size == 13, f"{prefix}: invalid IHDR")
                width, height, depth, color, compression, filtering, interlace = unpack(">IIBBBBB", data)
                require(0 < width <= 8192 and 0 < height <= 8192 and width * height <= 32_000_000,
                        f"{prefix}: unsupported dimensions")
                require(depth in PNG_DEPTHS.get(color, ()) and compression == filtering == 0 and interlace in (0, 1),
                        f"{prefix}: unsupported IHDR fields")
            elif kind == b"PLTE":
                require(not palette and not reading_image_data and not image_data_ended and color not in (0, 4)
                        and 3 <= size <= 768 and size % 3 == 0 and (color != 3 or size // 3 <= 2**depth),
                        f"{prefix}: invalid PLTE")
                palette = True
            elif kind == b"IDAT":
                require(not image_data_ended and (color != 3 or palette), f"{prefix}: misplaced IDAT or missing PLTE")
                image_data_size += size
                reading_image_data = True
            elif kind == b"IEND":
                require(image_data_size > 0, f"{prefix}: missing image data")
                require(size == 0 and not stream.read(1), f"{prefix}: invalid IEND")
                return
            else:
                require(kind[:1].islower(), f"{prefix}: unknown critical chunk {kind.decode('ascii')}")
                if reading_image_data:
                    image_data_ended = True
                    reading_image_data = False


def validate_items(paths):
    item_ids = set()
    validated_images = set()
    for name, path in sorted(paths.items()):
        if not name.startswith("items/") or not name.lower().endswith(".json"):
            continue
        try:
            item = read_json(path)
        except ValueError as error:
            raise ValueError(f"{name}: invalid UTF-8 JSON: {error}") from error
        require(isinstance(item, dict) and "id" in item and {"type", "use"} & item.keys() and item.keys() <= {"id", "type", "use"},
                f"{name}: expected id and at least one of type and use")
        item_id = item["id"]
        require(type(item_id) is int and 1 <= item_id <= 255, f"{name}: id must be an integer from 1 through 255")
        require(item_id not in item_ids, f"{name}: duplicate item ID: {item_id}")
        item_ids.add(item_id)
        if "type" in item:
            require(item["type"] == "Magazine", f"{name}: unsupported item type")
        if "use" in item:
            use = item["use"]
            require(isinstance(use, dict) and set(use) == {"action", "image"} and use["action"] == "ShowImage",
                    f"{name}: expected a ShowImage action with an image path")
            image = resolve_image(name, use["image"])
            require(image.lower().endswith(".png") and image in paths,
                    f"{name}: image must name an exact-case PNG path in this package: {use['image']}")
            if image not in validated_images:
                validate_png(paths[image], image)
                validated_images.add(image)


def archive_entry(name, size, compression):
    entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    entry.file_size = size
    entry.compress_type = compression
    return entry


def validate_archive(path, manifest, notice_size):
    inventories = {f"payload/{item['path']}": item for item in manifest["files"]}
    names = ["mod.manifest.json", *inventories]
    if notice_size is not None:
        names.append("NOTICE.md")
    with ZipFile(path) as archive:
        require(archive.namelist() == names, f"Invalid ZIP inventory: {path}")
        require(json.loads(archive.read("mod.manifest.json")) == manifest, f"Invalid manifest: {path}")
        for name, item in inventories.items():
            with archive.open(name) as stream:
                actual = digest_stream(stream, item["size"])
            require(actual == (item["size"], item["sha256"]), f"Invalid archived payload: {name}")
        if notice_size is not None:
            with archive.open("NOTICE.md") as stream:
                require(digest_stream(stream, notice_size)[0] == notice_size, "Invalid notice size")
        return sum(item.file_size for item in archive.infolist())


def build(folder, output, descriptor, version, minimum, repository=REPOSITORY, release_notes="", editions=None):
    version_key(version)
    engine_range(minimum)
    paths, notice = payload_files(folder)
    validate_items(paths)
    component = catalog_metadata(descriptor)
    # The catalog target is the host installation. The category selects the game's library tab.
    if "ff7/Localization/localization.manifest.json" in paths and "Localization/localization.manifest.json" not in paths:
        component["category"] = "FFVII"
    if editions is not None:
        require("kind" not in descriptor, "Only ordinary mods can override the default editions in releases.json")
        component["target"]["editions"] = editions
        validate_target(component["target"])
    generated = {}
    compatibility = descriptor.get("kind") == "compatibility"
    if compatibility:
        target, match_metadata, generated[COMPATIBILITY_FILE] = read_compatibility(paths, descriptor["id"], version)
        component = {"id": descriptor["id"], "kind": "compatibility", "target": target, **match_metadata}
    inventory = []
    for name, path in sorted(paths.items()):
        if name in generated:
            data = generated[name]
            size, digest = len(data), hashlib.sha256(data).hexdigest()
        else:
            size, digest = file_digest(path)
        inventory.append({"path": name, "size": size, "sha256": digest, "mutable": False})
    manifest = {
        "schemaVersion": 1, "sourceId": SOURCE_ID, "componentId": descriptor["id"],
        "runtimePackageId": f"Memoria/{descriptor['id']}" if compatibility else component["runtimePackageId"], "version": version, "engineVersionRange": minimum,
        "target": component["target"], "files": inventory,
    }
    manifest_data = json_bytes(manifest)
    if compatibility:
        component["manifestSha256"] = hashlib.sha256(manifest_data).hexdigest()
    notice_size = notice.stat().st_size if notice is not None else None
    total_size = len(manifest_data) + sum(item["size"] for item in inventory) + (notice_size or 0)
    require(0 < total_size < MAX_ASSET_SIZE, f"{folder.name}: archive must fit the GitHub Release per-asset limit")
    if compatibility:
        require(total_size <= MAX_COMPATIBILITY_UNPACKED, f"{folder.name}: compatibility payload exceeds its expanded size limit")
    output.mkdir(parents=True, exist_ok=True)
    archive_path = output / f"{descriptor['id']}-{version}.zip"
    compression = ZIP_DEFLATED if descriptor.get("kind") in ("language", "dependency", "compatibility") else ZIP_STORED
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(archive_entry("mod.manifest.json", len(manifest_data), compression), manifest_data)
        for item in inventory:
            entry = archive_entry(f"payload/{item['path']}", item["size"], compression)
            if item["path"] in generated:
                archive.writestr(entry, generated[item["path"]])
            else:
                with paths[item["path"]].open("rb") as source, archive.open(entry, "w") as destination:
                    shutil.copyfileobj(source, destination, CHUNK_SIZE)
        if notice_size is not None:
            with notice.open("rb") as source, archive.open(archive_entry("NOTICE.md", notice_size, compression), "w") as destination:
                shutil.copyfileobj(source, destination, CHUNK_SIZE)
    unpacked_size = validate_archive(archive_path, manifest, notice_size)
    size, digest = file_digest(archive_path)
    require(0 < size < MAX_ASSET_SIZE, f"{archive_path.name}: archive must be smaller than 2 GiB")
    if compatibility:
        require(size <= MAX_COMPATIBILITY_ARCHIVE, f"{archive_path.name}: compatibility ZIP exceeds its size limit")
    tag = f"{descriptor['id']}-v{version}"
    component["latest"] = {
        "version": version, "engineVersionRange": minimum, "releaseTag": tag,
        "releaseNotes": release_notes.strip(),
        "artifact": {
            "url": f"https://github.com/{repository}/releases/download/{tag}/{archive_path.name}",
            "size": size, "unpackedSize": unpacked_size, "sha256": digest,
        },
    }
    return archive_path, component


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path, default=Path("artifacts"))
    parser.add_argument("--version", help="Build a specific version selected by publication")
    parser.add_argument("--engine-version-range", help="Build with a specific resolved engine requirement")
    args = parser.parse_args()
    descriptor = read_descriptor(args.folder)
    configuration = read_release_configuration(Path(__file__).resolve().parent.parent)
    release = configuration.get(descriptor["id"], {})
    version = args.version or release.get("version", "1.0.0")
    if descriptor.get("kind") == "compatibility":
        require(args.engine_version_range or release.get("engineVersionRange"), "Compatibility releases require an explicit engine capability floor")
    minimum = args.engine_version_range or release.get("engineVersionRange") or latest_engine_range()
    archive, component = build(args.folder, args.output, descriptor, version, minimum, release_notes=release.get("releaseNotes", ""), editions=release.get("editions"))
    if descriptor.get("dependencies"):
        component["dependencies"] = [{"id": dependency, "version": configuration.get(dependency, {}).get("version", "1.0.0")} for dependency in descriptor["dependencies"]]
    metadata = archive.with_suffix(".catalog-entry.json")
    metadata.write_bytes(json_bytes(component))
    print(f"Built {archive} and {metadata}")


if __name__ == "__main__":
    main()

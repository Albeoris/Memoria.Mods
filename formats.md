# Official metadata formats

The catalog at `catalog/catalog-v1.json` on GitHub has schema version `1`, source ID `memoria-official`, a numeric `revision`, a UTC `publishedAt` timestamp, and a `components` array. The publisher derives each component's metadata from `mod.json`. `package` supplies `groupId` and `category`, `id` supplies `settingsKey` and `Memoria/<id>` supplies `runtimePackageId`. The catalog uses the English description. Official packages declare format `memoria-native`, delivery `download`, and `defaultEnabled: true`. The engine applies the player's activation preferences. Each component's `latest` record contains the resolved version, engine version range, release tag, release notes and artifact metadata.

An ordinary descriptor can set `requiresExplicitEnable: true` to leave the package off after installation even when automatic activation is enabled globally. The publisher copies this flag to the catalog alongside the v1 `defaultEnabled` field. Set the minimum engine version to 0.9.29 or newer when using the flag. Upgrades preserve the player's activation preference.

Each artifact has a direct HTTPS Release URL, its ZIP's byte `size`, `unpackedSize` (the sum of all archive entries' uncompressed sizes), and its lowercase hexadecimal `sha256`. An official versioned tag is `<id>-v<version>` and the single asset for that release is `<id>-<version>.zip`.

The ZIP contains `mod.manifest.json` at its root, the mod's source files including `mod.json` under `payload/`, and an optional root `NOTICE.md`. The manifest contains `schemaVersion`, `sourceId`, `componentId`, `runtimePackageId`, `version`, `engineVersionRange`, `target`, and `files`. Every file record contains its payload-relative `path` with slash separators, byte `size`, lowercase `sha256`, and `mutable` set to `false`. The manifest inventory covers payload files. The player controls activation through local settings. The publisher rejects any payload path containing a `mod.ini` segment, regardless of casing.

Ordinary official packages target `FFVIII` Classic in every language (`["*"]`) by default. An optional `editions` list in the package's `releases.json` entry selects Classic, Remastered or both. The publisher accepts normalized NuGet engine ranges with an inclusive minimum and no upper bound.

Both generated documents conform to [the version 1 JSON Schema](schemas/official-v1.schema.json).

## Language catalog

The separate `catalog/languages-v1.json` index uses the same envelope, release data and download format. A language pack remains one component, with one asset, receipt and stable package identity. Its component uses `groupId: "Memoria"`, `category: "Localization"`, `defaultEnabled: false` and includes one or more `languageOffers`. Each offer declares a canonical display language tag, an edition label and a stable package option. The option can be a native Target label such as `ru (Literary edition)`.

Each offer declares specific edition and base-language pairs as `nativeVariants`. Clients match those pairs. The component and ZIP manifest targets summarize the union of editions and languages across offers for the existing installer. Use `ja` in catalog metadata for Japanese. Follow the [language catalog schema](schemas/languages-v1.schema.json).

```json
{
  "kind": "language",
  "package": "Localization",
  "languageOffers": [
    {
      "locale": "ru",
      "label": "FFRTT",
      "option": "ru",
      "nativeVariants": [
        { "edition": "Classic", "language": "en" },
        { "edition": "Remastered", "language": "en" }
      ]
    }
  ]
}
```

Add these fields alongside the normal descriptor fields. A language or dependency descriptor can list required package IDs in `dependencies`. A required package declares `kind: "dependency"`, `package: "Localization"` and its own `nativeVariants`. It appears in the language index's top-level `dependencies` pool. The publisher records exact `{id, version}` pins in each dependent component and updates them together with the dependency release. The installer resolves the complete dependency graph before switching the chosen language. Each dependency keeps its own verified version and package receipt.

FFRTT owns the opening subtitles and defines the movie component with `mediaDependency: "russian-ffrtt-opening"`. The dependency owns the video and matching camera, so a translation or subtitle update can reuse their installed release.

A language release moves between indexes in a single publication commit if its type changes. The two indexes maintain independent revisions.

## Compatibility companions

The hidden `catalog/compatibility-v2.json` index contains all companion releases. Each component is one immutable release. Multiple versions of the same companion ID can coexist to cover different parent versions and engine capabilities. Neither the ordinary Mods catalog nor the language catalog lists companions. The player supplies the Junction parent and controls the companion features from that parent’s settings.

Both compatibility indexes use the official `schemaVersion: 1` envelope. Older engines read `catalog/compatibility-v1.json`, which retains all releases with bounded parent ranges and no `sourceProfiles`. The publisher seeds the complete index from the existing legacy index on first use. It publishes compatible additions in both indexes in one catalog commit. Releases using open ranges or source profiles appear only in the complete index. The publisher checks that both indexes agree on every shared release and keeps the complete revision higher whenever the contents differ.

Declare `kind: "compatibility"` and `package: "Compatibility"` alongside the normal fields in `mod.json`. Add a `compatibility.json` authoring document with the fields of the [companion manifest schema](schemas/compatibility-v1.schema.json). In the source document, supply the destination `target` and omit `version`. The builder moves the target into the ZIP wrapper and the index, and writes the resolved companion version into the packaged manifest. Set an explicit `engineVersionRange` in `releases.json` using the first engine release with all declared native capabilities.

Junction parent versions compare as decimal numbers, so 2.13 precedes 2.9 and 2.10 equals 2.1. Use up to 19 integral and nine fractional digits. A `parent.versionRange` of `[1.1,2.13]` includes both bounds. Use `[1.1,)` to specify only the inclusive lower bound. Every candidate must still match the companion’s target, capabilities and applicable source checks.

The target profile and executable SHA-256 identify the reviewed HEXT source profile. The destination target names the editions and base languages supported by the native translation. Each section requirement specifies a write fingerprint, a directive fingerprint, or both, and repeats the inherited address-origin and protection context. The packaged manifest repeats the catalog identity and requirements. A feature uses `requiresAll` to identify its complete section group, and can require SHA-256 pins for selected parent resources. A resource with several reviewed variants can add up to eight `alternateSha256` values alongside its primary digest. Mounts associate a declared native contract with an exact immutable JSON payload path. Keep each file under `payload/` either a required manifest or part of a feature mount.

A feature can use `covers` to specify which of its required sections it fully implements. Omit it when the feature implements all required sections. A section used as evidence for one operation can remain unavailable if another operation in that section still needs an implementation.

A feature can document a behavioral difference through a localized `notice` object. The parent shows a read-only notice once the exact section requirements are found. Give the entry `defaultEnabled: false` and an empty `mount`. A notice leaves the parent partially compatible. For a reviewed section whose behavior the destination already supplies, set `reviewedEquivalent: true` to count the verified section as covered.

The publisher pins the ZIP size, expanded size, ZIP SHA-256 and exact `mod.manifest.json` SHA-256 in the hidden index. The engine verifies the wrapper inventory and each payload before preparing the companion. Source HEXT remains in the player's parent package and supplies identity and conflict information. Publish native JSON and any applicable notices with the companion.

A feature can use `decode` to apply a declared, reviewed native decoder to one of its required sections. Each entry supplies the decoder `contract` and section ID. The engine admits the decoded result through the same typed operation used by native JSON mounts. A feature with only decoded data supplies an empty `mount` array.

### Admitting a Classic English Junction profile

Declare `profileAdmission` and include `junction-profile-admission-v1` in `requiredCapabilities`. The builder copies the admission into the packaged manifest and the catalog release. Choose one admission form.

- For one exact archive, set `parentArchiveSha256` to the Junction archive digest and supply `substitutedRequirements` alongside it. Repeat the exact same version at both ends of the parent range, such as `[1.1,1.1]`.
- To recognize reviewed sources across parent releases, add `junction-source-profiles-v1` to `requiredCapabilities`. Give `profileAdmission` a single field, `sourceProfiles`, containing one to 16 profiles. Each profile needs a distinct `id`, a `hextSha256` array, a `librarySha256` object and its own `substitutedRequirements` array.

For each source profile, list the SHA-256 digests of the complete selected HEXT files in `hextSha256`. Use one to 128 distinct digests. The set must identify exactly one profile, independent of order and hex letter case. Adding or removing a selected document or changing any of its bytes requires fresh review. Map up to 128 lowercase, slash-separated DLL paths from the parent’s `LoadLibrary` declarations to reviewed SHA-256 digests in `librarySha256`. Use an empty object when no libraries are reviewed. The engine checks libraries separately from the HEXT set.

List the requirements covered by the companion as up to 64 distinct Junction UUIDs in `substitutedRequirements`. Each must be a requirement of the matching parent. Use an empty array when the original dependencies remain necessary. Document any remaining gaps in the companion.

A feature can use `profiles` to select a nonempty list of distinct IDs from `sourceProfiles`. Omit it for a feature shared by all profiles. Other requirements such as section and resource checks still apply. A feature that depends only on the admitted profile, such as a rule from a dependency setting forced by the parent, can use an empty `requiresAll` with its mount or notice.

Each profile selected by a feature must pin every one of that feature’s `sourceLibraries` in its `librarySha256`. Mount a `DamageVarianceRadius` stage through `native-battle-damage-stages-v1` and declare `native-battle-damage-variance-v1`. A `native-battle-draw-v1` payload with `cast.consumeRandom` set to false also requires `native-battle-draw-fixed-roll-v1` and a zero random mask.

For a patch that replaces one enemy AI instruction, declare `junction-unused-enemy-opcode-v1` and add `unusedEnemyOpcode` to a read-only notice with `reviewedEquivalent` set to `true`. Give the object an integer `opcode` from 1 through 61 and the full HEXT file’s `documentSha256`. Every applicable source profile must pin this digest. Leave `requiresAll` and `mount` empty and omit resource and library requirements.

The engine grants coverage for the whole document only if no script can reach that opcode. It checks all five entry points in each selected enemy DAT, including installed files and section replacements. A conditional branch contributes both paths regardless of battle state. A hit reports the enemy, instruction and byte offset within the callback. Failed inspection leaves the patch unverified. Neither outcome enables native writes.

To associate a feature with DLLs, declare `sourceLibraries` and add `junction-source-libraries-v1` to `requiredCapabilities`. Give complete lowercase, slash-separated paths from the parent’s `LoadLibrary` declarations. A library may belong to one feature per profile. Two features can use the same path when their explicit `profiles` lists are disjoint. A source attributed through `sourceAttributions` must stay separate from all feature library lists. If only some required libraries are selected, the feature is unavailable. A missing declaration or unmet resource requirement stays visible as a diagnostic. The original DLL is never mounted or executed.

## Compact localization payloads

FFRTT 3.20.7 uses localization schema 3 for its split JSON player package. Each payload declared in `Localization/localization.manifest.json` is a flat object that maps localization keys to translated strings. A key ending in `:classic` or `:remastered` supplies the value for that edition. When the edition-specific key is absent, the edition uses the unsuffixed value.

```json
{
  "$en_example_0000": "Общий текст",
  "$en_example_0000:classic": "Текст для классического издания"
}
```

This payload format requires Memoria FFVIII 0.9.34 or later.

## Mod descriptor

`mod.json` declares the stable lowercase hyphenated `id`, the display `name`, the display group in `package`, and a `description` object keyed by language code with an `en` entry. Mod IDs are globally unique among native mods; `package` is not an ID namespace. New Memoria-authored IDs begin with `memoria-`. Released third-party projects retain their existing IDs. Changing `package` moves the mod to the new group while retaining its identity. The installed descriptor includes every authored translation. Write descriptor and item documents as UTF-8 JSON without a byte order mark.

## Status overrides

Place one status definition in each JSON file under `statuses/`. The engine discovers these files recursively; the filename has no identity meaning. The native status `id` selects the target. Each entry in `statModifiers` supplies an `operation` and `value` for one supported stat. A numeric value is fixed; an object with `default` exposes a slider and can supply optional `min`, `max`, localized `label` and localized `description`. `ReducePercent` currently supports 0 through 100, which is also the default slider range. The optional status `name` uses the existing localized text-reference format.

See the [Meltdown payload](mods/meltdown/statuses/vit0.json) and the [engine's status authoring guide](https://github.com/Albeoris/Memoria.FF8/blob/main/docs/modding/behaviors.md). Both bundled and downloaded mods use the same loader and settings identity.

## Item overrides

Put one item override in each JSON document under `items/`. Subdirectories and filenames organize the files. The document's `id` identifies the item.

```json
{
  "id": 163,
  "type": "Magazine",
  "use": {
    "action": "ShowImage",
    "image": "./163-girl-next-door.png"
  }
}
```

Use each integer `id` from 1 through 255 at most once per package. Set `type` to `Magazine`, set `use` to a `ShowImage` action, or set both. A `ShowImage` action opens a PNG with the item name as its caption. Image paths without a leading slash resolve from the item document's directory. A leading `/` resolves from the package root. Use forward slashes, match the file's casing, and keep the path inside the package. The publisher checks PNG structure and size before packaging. Enabled packages apply normal mod priority to overlapping overrides.

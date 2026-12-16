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

The hidden `catalog/compatibility-v1.json` index uses the official envelope and a separate revision. Each component is one immutable companion release. Multiple versions of the same companion ID can coexist to cover different parent versions and engine capabilities. Neither the ordinary Mods catalog nor the language catalog lists companions. The player supplies the Junction parent and controls the companion features from that parent's settings.

Declare `kind: "compatibility"` and `package: "Compatibility"` alongside the normal fields in `mod.json`. Add a `compatibility.json` authoring document with the fields of the [companion manifest schema](schemas/compatibility-v1.schema.json). In the source document, supply the destination `target` and omit `version`. The builder moves the target into the ZIP wrapper and the index, and writes the resolved companion version into the packaged manifest. Set an explicit `engineVersionRange` in `releases.json` using the first engine release with all declared native capabilities. Junction parent versions compare as decimal numbers, so 2.13 precedes 2.9 and 2.10 equals 2.1. Use up to 19 integral and nine fractional digits. Pin only reviewed parent releases.

The target profile and executable SHA-256 identify the reviewed HEXT source profile. The destination target names the editions and base languages supported by the native translation. Each section requirement specifies a write fingerprint, a directive fingerprint, or both, and repeats the inherited address-origin and protection context. The packaged manifest repeats the catalog identity and requirements. A feature uses `requiresAll` to identify its complete section group, and can require SHA-256 pins for selected parent resources. A resource with several reviewed variants can add up to eight `alternateSha256` values alongside its primary digest. Mounts associate a declared native contract with an exact immutable JSON payload path. Keep each file under `payload/` either a required manifest or part of a feature mount.

A feature can use `covers` to specify which of its required sections it fully implements. Omit it when the feature implements all required sections. A section used as evidence for one operation can remain unavailable if another operation in that section still needs an implementation.

A feature can document a behavioral difference through a localized `notice` object. The parent shows a read-only notice once the exact section requirements are found. Give the entry `defaultEnabled: false` and an empty `mount`. A notice leaves the parent partially compatible. For a reviewed section whose behavior the destination already supplies, set `reviewedEquivalent: true` to count the verified section as covered.

The publisher pins the ZIP size, expanded size, ZIP SHA-256 and exact `mod.manifest.json` SHA-256 in the hidden index. The engine verifies the wrapper inventory and each payload before preparing the companion. Source HEXT remains in the player's parent package and supplies identity and conflict information. Publish native JSON and any applicable notices with the companion.

A feature can use `decode` to apply a declared, reviewed native decoder to one of its required sections. Each entry supplies the decoder `contract` and section ID. The engine admits the decoded result through the same typed operation used by native JSON mounts. A feature with only decoded data supplies an empty `mount` array.

A companion can admit an exact reviewed Classic English Junction archive by declaring `profileAdmission` in its authoring manifest and including `junction-profile-admission-v1` in `requiredCapabilities`. Use the SHA-256 of the Junction archive as `parentArchiveSha256`. List the parent requirements covered by this admission as `substitutedRequirements`, using their Junction UUIDs. The parent's version range must repeat one exact version. The builder copies the admission into both the packaged manifest and the catalog release. A feature that depends only on the exact admitted profile, such as a rule from a dependency setting forced by the parent, can use an empty `requiresAll` with its mount or notice. Document any remaining gaps in the companion.

An exact-profile feature can declare `sourceLibraries` with `junction-source-libraries-v1` in `requiredCapabilities`. Give the complete lowercase, slash-separated paths from the parent's `LoadLibrary` declarations. One feature describes each library and can supply several typed mounts. The engine considers that feature when its parent folders are selected. If only some required libraries are selected, the feature is unavailable. A missing declaration or unmet resource requirement stays visible as a diagnostic. The original DLL is never mounted or executed.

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

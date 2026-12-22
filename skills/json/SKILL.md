---
name: json
description: >
  JSON handling in a project that uses the Istarnova building blocks: Istarnova's JsonHelper instead of JsonSerializer,
  TryDeserialize for anything from outside the application, source-generated contexts (Json{Area}ModelsContext) for payloads
  with a shape of their own. Use before reading or writing JSON in code, a jsonb column, an import, or a Json*Context file.
---

# JSON

**`JsonHelper` (Istarnova, `Istarnova.Text.Json`) is the entry point - not `JsonSerializer`.**

**Reading anything that came from outside this application goes through `TryDeserialize`** - a database column, an
uploaded file, an import, an API response. It answers `false` instead of throwing; even `jsonb` only guarantees *valid JSON*,
not the shape you asked for.

**A payload with a shape of its own gets a source-generated context**, and its `JsonTypeInfo` is passed to `JsonHelper`:

```csharp
JsonHelper.Deserialize(json, JsonImportSettingsContext.Default.ImportSettings);
```

Two reasons, and the second is the one that bites: the serializer is written at compile time instead of being reflected
on first use, and **the context is where a naming policy lives** - so a second caller cannot quietly write a row in a
different shape from every other row. A context that picks a policy (`CamelCase`, say) says why in one line.

Contexts live in `{Project}/Models/Json/Json{Area}ModelsContext.cs`, named for the area rather than the type
(`JsonImporterModelsContext`, not `JsonImportRowContext`).

**Where a context buys nothing**: a bare `List<string>` or `Dictionary<string, string>` - no naming policy to carry. Use
`JsonHelper` without one. The rule is about payloads with a shape, not every call.

A `jsonb` column's content has to read without this application (self-describing keys, plain values); see `data-layer`.

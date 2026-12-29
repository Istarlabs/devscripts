#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks what `dotnet.py inspect` leaves out and which settings `jb` gets. Run after touching either:

    python3 ~/dev/tools/devscripts/shared/build/resharper.test.py

Neither `jb` nor Rider is needed for it.
"""

import importlib.util
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKOUT = os.path.dirname(os.path.dirname(HERE))

os.environ.setdefault("DEVSCRIPTS_PROJECT", CHECKOUT)
sys.path[:0] = [CHECKOUT, *(entry.path for entry in os.scandir(os.path.dirname(HERE)) if entry.is_dir())]

spec = importlib.util.spec_from_file_location("resharper", os.path.join(HERE, "resharper.py"))
resharper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resharper)

QUERY = "await using var context = await _factory.CreateDbContextAsync();\nvar orders = context.Orders.Where(o => context.Users.Any());"
STREAM = "using var stream = File.OpenRead(path);\nreturn Run(() => stream.Length);"

# --- What is left out: (rule, message, file, source, line, library, hidden?)
cases = [
    # A rule nobody has met yet is shown.
    ("SomethingNew", "Odd", "App/A.cs", "", 1, False, False),
    ("PossibleMultipleEnumeration", "Possible multiple enumeration", "App/A.cs", "", 1, False, False),
    ("CSharpWarnings::CS8602", "Dereference", "App/A.cs", "", 1, False, True),
    ("BL0016", "Unguarded JS interop call", "App/A.razor.cs", "", 1, False, True),
    ("xUnit1051", "Calls to methods", "App/A.cs", "", 1, False, True),
    ("PropertyCanBeMadeInitOnly.Global", "Init-only", "App/A.cs", "", 1, False, True),
    # Test projects and generated files, but not a file that only sounds like one.
    ("SomethingNew", "Odd", "App.Tests/A.cs", "", 1, False, True),
    ("SomethingNew", "Odd", "App/BloodTests.cs", "", 1, False, False),
    ("SomethingNew", "Odd", "App.EfCore/Migrations/1_Add.cs", "", 1, False, True),
    ("SomethingNew", "Odd", "App/Resources.Designer.cs", "", 1, False, True),
    # Unused is a finding in an application and the normal case in a library.
    ("UnusedMember.Global", "Method 'GetAsync' is never used", "App/A.cs", "", 1, False, False),
    ("UnusedMember.Global", "Method 'GetAsync' is never used", "App/A.cs", "", 1, True, True),
    ("UnusedMember.Global", "Property 'Name' is never used", "App/A.cs", "", 1, False, True),
    ("UnusedType.Global", "Class 'MainActivity' is never used", "App/Platforms/Android/MainActivity.cs", "", 1, False, True),
    ("AccessToDisposedClosure", "Captured variable is disposed", "App/A.cs", QUERY, 2, False, True),
    ("AccessToDisposedClosure", "Captured variable is disposed", "App/A.cs", STREAM, 2, False, False),
    ("InvocationIsCultureSensitive", "'DateTime.Parse' is culture-sensitive", "App/A.cs", "DateTime.Parse(text)", 1, False, False),
    ("InvocationIsCultureSensitive", "'Decimal.ToString' is culture-sensitive", "App/A.cs", 'value.ToString("N2")', 1, False, True),
    ("InvocationIsCultureSensitive", "'DateTime.ToString' is culture-sensitive", "App/A.cs", 'value.ToString("yyyy-MM")', 1, False, False),
    ("InvalidXmlDocComment", "Parameter 'a' has no matching param tag", "App/A.cs", "", 1, False, True),
    ("InvalidXmlDocComment", "Cannot resolve symbol 'A'", "App/A.cs", "", 1, False, False),
    ("UnusedAutoPropertyAccessor.Local", "Auto-property accessor 'Repository.get' is never used", "App/A.cs", "", 1, False, False),
    ("UnusedAutoPropertyAccessor.Local", "Auto-property accessor 'Id.set' is never used", "App/A.cs", "", 1, False, True),
]

with tempfile.TemporaryDirectory() as directory:
    for rule, text, relative, source, line, library, hidden in cases:
        path = os.path.join(directory, "source.cs")

        with open(path, "w", encoding="utf-8") as handle:
            handle.write(source)

        reason = resharper.hidden_reason(resharper.Finding(path, line, rule, "warning", text), relative, resharper.Sources(), library)
        assert (reason is not None) == hidden, f"{rule} in {relative} ({text}): {reason}"

    # --- Reading a report: a finding of a project built twice counts once, and the path is absolute and decoded.
    report = os.path.join(directory, "report.sarif")
    result = {"ruleId": "R", "level": "note", "message": {"text": "a\n  b"}, "locations": [
        {"physicalLocation": {"artifactLocation": {"uri": "App/My%20File.cs"}, "region": {"startLine": 7}}}]}

    with open(report, "w", encoding="utf-8-sig") as handle:
        json.dump({"runs": [{"tool": {"driver": {"rules": [{"id": "R", "shortDescription": {"text": "Rule"}}]}},
                             "results": [result, result]}]}, handle)

    findings, descriptions = resharper.read_report(report, "/repo")
    assert findings == [("/repo/App/My File.cs", 7, "R", "note", "a b")], findings
    assert descriptions == {"R": "Rule"}, descriptions

    # --- The settings: only the wanted ones, and no header step.
    profile = '<?xml version="1.0"?><Profile name="Mine"><CSUpdateFileHeader>True</CSUpdateFileHeader></Profile>'
    settings = {
        "/Default/CodeStyle/CodeCleanup/SilentCleanupProfile/@EntryValue": "Mine",
        "/Default/CodeStyle/CodeCleanup/Profiles/=Mine/@EntryIndexedValue": profile,
        "/Default/CodeStyle/CSharpFileLayoutPatterns/Pattern/@EntryValue": "<Patterns />",
        "/Default/Environment/RecentPath/@EntryValue": "E:\\data",
    }
    root = ElementTree.Element(f"{{{resharper.NAMESPACES['wpf']}}}ResourceDictionary")

    for key, value in settings.items():
        ElementTree.SubElement(root, resharper.STRING, {resharper.XAML_KEY: key}).text = value

    source, target = os.path.join(directory, "Rider.xml"), os.path.join(directory, "jb.xml")
    ElementTree.ElementTree(root).write(source, encoding="utf-8")
    assert resharper.write_settings(source, target) == "Mine"

    written = {entry.get(resharper.XAML_KEY): entry.text for entry in ElementTree.parse(target).getroot()}
    assert "/Default/Environment/RecentPath/@EntryValue" not in written
    assert "<CSUpdateFileHeader>False<" in written["/Default/CodeStyle/CodeCleanup/Profiles/=Mine/@EntryIndexedValue"]
    assert written["/Default/CodeStyle/CSharpFileLayoutPatterns/Pattern/@EntryValue"] == "<Patterns />"
    assert any(resharper.USINGS_PROFILE in key for key in written), list(written)

    # Without Rider there is still a file with the profile for the usings, and no profile to name.
    assert resharper.write_settings(None, target) is None

# --- Which files a cleanup is about. A path is a file or a folder, never the beginning of another name.
known = ["App/A.cs", "App/Sub/B.razor", "App2/C.cs", "App/Migrations/1_Add.cs"]
root = str(resharper.project.root)


def chosen(*paths, everything=False):
    paths = [os.path.join(root, path) for path in paths]

    return resharper.files_to_clean(SimpleNamespace(all=everything, paths=paths, against="master"), known)


assert chosen("App") == ["App/A.cs", "App/Sub/B.razor"], chosen("App")
assert chosen("App/A.cs", "App2") == ["App/A.cs", "App2/C.cs"]
assert chosen(everything=True) == ["App/A.cs", "App/Sub/B.razor", "App2/C.cs"]
assert chosen("Nowhere") == []

# --- Files another project compiles as well: a single one, a folder, and a project's own files, which are not.
with tempfile.TemporaryDirectory() as directory:
    resharper.project = SimpleNamespace(root=Path(directory))
    projects = {"App/App.csproj": '<Compile Include="Own.cs" /><Compile Update="Page.cs" DependentUpon="Page.razor" />',
                "Tests/Tests.csproj": '<Compile Include="..\\App\\Security\\Gate.cs" Link="Gate.cs"/>',
                "Generator/Generator.csproj": '<Compile Include="$(MSBuildThisFileDirectory)..\\Shared\\**\\*.cs" LinkBase="Shared" />'}

    for name, text in projects.items():
        os.makedirs(os.path.join(directory, os.path.dirname(name)))
        Path(directory, name).write_text(text, encoding="utf-8")

    resharper.git = lambda *arguments: "\n".join(projects)
    sources = ["App/Own.cs", "App/Page.cs", "App/Security/Gate.cs", "App/Gate.cs", "Shared/Text.cs", "Shared/Extensions/String.cs"]
    assert resharper.compiled_twice(sources) == {"App/Security/Gate.cs", "Shared/Text.cs", "Shared/Extensions/String.cs"}

print("all checks passed")

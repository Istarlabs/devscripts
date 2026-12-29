#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""JetBrains' ReSharper command line tools (`jb`), with the report cut down to what is worth reading.

`dotnet.py inspect` and `dotnet.py cleanup` are this script; it needs no shim of its own.

    python3 Scripts/dotnet.py inspect                    the whole solution: what is worth reading, the rest as counts
    python3 Scripts/dotnet.py inspect --changed          only findings on lines this branch changed
    python3 Scripts/dotnet.py inspect --last             the last report again, without running the tool
    python3 Scripts/dotnet.py inspect --last --rule RedundantCast UnusedMember.Global   every place, hidden ones too
    python3 Scripts/dotnet.py inspect --report res.log   a SARIF report from somewhere else
    python3 Scripts/dotnet.py cleanup                    Rider's cleanup profile on the C# files this branch changed
    python3 Scripts/dotnet.py cleanup PATH ...           ... on these files or folders
    python3 Scripts/dotnet.py cleanup --all              ... on the whole solution, from a clean working tree only
    python3 Scripts/dotnet.py cleanup --usings [...]     only remove and sort the usings

`jb` does not read what is set up in Rider. This script hands it a copy of Rider's global settings: code style, file
layout, severities. Only the step that writes the file header is switched off in it, because the header is spdx.py's.

A raw report is mostly noise: over four solutions it had 12,700 findings, and a few hundred of them were about the code.
`hidden_reason` says what is left out and why. It is a list of what is known to be noise, so a rule nobody has met yet
is shown.
"""
import argparse
import collections
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import gitdiff
from project import project

MAIN_BRANCH = project.get("repo.main_branch", "master")
ENGLISH = {**os.environ, "DOTNET_CLI_UI_LANGUAGE": "en", "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}

# Path first and line second: that is what gitdiff.split reads.
Finding = collections.namedtuple("Finding", "path line rule level text")

# Rules by the reason they say nothing about the code. The patterns are fnmatch's.
NOISE = {
    "reported by the compiler as well, see `dotnet.py warnings`; what only shows up here is a false alarm": (
        "CSharpWarnings::*", ".CSharpErrors", "[A-Z][A-Z]*[0-9][0-9][0-9]", "xUnit[0-9]*"),
    "used by a framework (JSON, EF Core, DI, Blazor, MVVM), which the analysis cannot see": (
        "UnusedAutoPropertyAccessor.Global", "NotAccessedPositionalProperty.*", "PropertyCanBeMadeInitOnly.*",
        "AutoPropertyCanBeMadeGetOnly.*", "ClassNeverInstantiated.*", "UnusedMethodReturnValue.Global",
        "UnusedParameter.Global", "UnusedParameterInPartialMethod", "UnusedMemberInSuper.Global", "MemberCanBePrivate.Global",
        "MemberCanBeProtected.Global", "VirtualMemberNeverOverridden.Global", "ClassWithVirtualMembersNeverInherited.Global"),
    "found at run time: a route, a merged resource dictionary": (
        "Html.PathError", "Xaml.StaticResourceNotResolved", "Xaml.StyleClassNotFound"),
    "a null check the annotations call superfluous; a navigation property that was not loaded is null all the same": (
        "ConditionalAccessQualifierIsNonNullableAccordingToAPIContract", "ConditionIsAlwaysTrueOrFalseAccordingToNullableAPIContract",
        "NullCoalescingConditionIsAlwaysNotNullAccordingToAPIContract", "ReturnTypeCanBeNotNullable"),
    "correct code in every case looked at": (
        "DefaultStringComparerUsage", "LocalizableElement", "MemberHidesStaticFromOuterClass", "MethodHasAsyncOverload",
        "UsingStatementResourceInitialization", "VariableHidesOuterVariable"),
}

# Public API is unused inside its own solution, which is what makes it a library.
LIBRARY_NOISE = ("UnusedMember.Global", "UnusedType.Global", "EventNeverSubscribedTo.Global")

# One decision for the whole code base rather than one per place, so they are counted and not listed.
STYLE = ("CheckNamespace", "ClassCanBeSealed.*", "InconsistentNaming", "PartialTypeWithSinglePart")

# What `cleanup` takes care of.
CLEANUP = ("Redundant*", "Empty*", "Xaml.Redundant*", "Arrange*")

# Suggestions are style and go with the counts, except for the ones that can be a bug.
SUGGESTIONS_WORTH_READING = ("AsyncVoid*", "MethodSupportsCancellation", "PossibleUnintended*", "UnusedMember.Global",
                             "UnusedType.Global")

GENERATED = re.compile(r"(^|/)Migrations/|\.(g|Designer)\.cs$")
GENERATED_FOR_JB = "**/Migrations/**;**/*.g.cs;**/*.Designer.cs"
TEST_PROJECT = re.compile(r"(^|[./])Tests?/")
LISTED_PER_RULE = 5


def matches(rule, patterns):
    return any(fnmatch.fnmatchcase(rule, pattern) for pattern in patterns)


def solution():
    return project.require_path("dotnet.solution")


def cache_folder():
    folder = Path.home() / ".cache" / "devscripts" / "resharper" / project.root.name
    folder.mkdir(parents=True, exist_ok=True)

    return folder


# --- Rider's settings ------------------------------------------------------------------------------------------------

XAML_KEY = "{http://schemas.microsoft.com/winfx/2006/xaml}Key"
STRING = "{clr-namespace:System;assembly=mscorlib}String"
NAMESPACES = {"wpf": "http://schemas.microsoft.com/winfx/2006/xaml/presentation", "s": "clr-namespace:System;assembly=mscorlib",
              "ss": "urn:shemas-jetbrains-com:settings-storage-xaml", "x": "http://schemas.microsoft.com/winfx/2006/xaml"}
PROFILES = "/Default/CodeStyle/CodeCleanup/Profiles/="
USINGS_PROFILE = "DevscriptsUsings"

# The rest of the file is windows, caches (with paths of another machine) and what has been clicked away.
WANTED_SETTINGS = ("/Default/CodeStyle/", "/Default/CodeInspection/", "/Default/UserDictionary/")


def rider_settings():
    """The global settings of the newest Rider on this machine, or None."""
    found = (Path.home() / ".config" / "JetBrains").glob("Rider*/resharper-host/GlobalSettingsStorage.DotSettings")

    return max(found, default=None, key=lambda path: [int(part) for part in re.findall(r"\d+", path.parts[-3])])


def write_settings(source, target):
    """Write the settings for `jb` to target and return the name of the profile Rider cleans up with, or None."""
    for prefix, uri in NAMESPACES.items():
        ElementTree.register_namespace(prefix, uri)

    profile = None
    result = ElementTree.Element(f"{{{NAMESPACES['wpf']}}}ResourceDictionary")

    for entry in ElementTree.parse(source).getroot() if source else []:
        key = entry.get(XAML_KEY, "")

        if not key.startswith(WANTED_SETTINGS):
            continue

        if key == "/Default/CodeStyle/CodeCleanup/SilentCleanupProfile/@EntryValue":
            profile = entry.text

        if key.startswith(PROFILES):
            entry.text = (entry.text or "").replace("<CSUpdateFileHeader>True<", "<CSUpdateFileHeader>False<")

        result.append(entry)

    usings = ElementTree.SubElement(result, STRING, {XAML_KEY: f"{PROFILES}{USINGS_PROFILE}/@EntryIndexedValue"})
    usings.text = (f'<?xml version="1.0" encoding="utf-16"?><Profile name="{USINGS_PROFILE}"><CSOptimizeUsings>'
                   "<OptimizeUsings>True</OptimizeUsings></CSOptimizeUsings></Profile>")
    ElementTree.ElementTree(result).write(target, encoding="utf-8")

    return profile


# --- Running jb ------------------------------------------------------------------------------------------------------

def run_jb(command, *options):
    """Run one of the tools on the solution. Ends the script with the build's errors when the solution does not build."""
    tool = shutil.which("jb") or shutil.which("jb", path=Path.home() / ".dotnet" / "tools")

    if tool is None:
        sys.exit("refused: `jb` is not installed - dotnet tool install -g JetBrains.ReSharper.GlobalTools")

    line = [tool, command, str(solution()), f"--caches-home={cache_folder() / 'caches'}", "--no-updates", *options]
    properties = [f"{key}={os.path.expanduser(str(value))}" for key, value in (project.get("dotnet.build_properties") or {}).items()]

    if properties:
        line.append("--properties:" + ";".join(properties))

    started = time.monotonic()
    # `jb` reads the projects before it restores them. Without the packages' targets a MAUI project still has the global
    # usings of the Android SDK, and the cleanup then removes `using Android.App;`, which the real build needs.
    restored = subprocess.run(["dotnet", "restore", str(solution()), *(f"-p:{value}" for value in properties)],
                              cwd=project.root, env=ENGLISH, capture_output=True, text=True, errors="replace")

    if restored.returncode != 0:
        print("\n".join((restored.stdout + restored.stderr).strip().splitlines()[-10:]))
        sys.exit("\nrestore FAILED")

    completed = subprocess.run(line, cwd=project.root, env=ENGLISH, capture_output=True, text=True, errors="replace")

    if completed.returncode != 0:
        # A build error comes on stderr with an [MsBuild] in front, the warnings of a build that worked as "Warning: [MsBuild]".
        problems = [text for text in completed.stderr.splitlines() if text.startswith("[MsBuild]")]
        print("\n".join(problems[:20] or (completed.stdout + completed.stderr).strip().splitlines()[-10:]))
        sys.exit(f"\n{command} FAILED (exit {completed.returncode})")

    return time.monotonic() - started


# --- inspect ---------------------------------------------------------------------------------------------------------

def read_report(path, root):
    """The findings of a SARIF report, each once, and the description of every rule."""
    with open(path, encoding="utf-8-sig") as handle:
        run = json.load(handle)["runs"][0]

    descriptions = {rule["id"]: rule.get("shortDescription", {}).get("text", "") for rule in run["tool"]["driver"].get("rules", [])}
    findings = set()

    for result in run["results"]:
        place = result["locations"][0]["physicalLocation"]
        file = os.path.normpath(os.path.join(root, urllib.parse.unquote(place["artifactLocation"]["uri"])))
        findings.add(Finding(file, place.get("region", {}).get("startLine", 0), result["ruleId"], result.get("level", "warning"),
                             " ".join(result["message"]["text"].split())))

    return sorted(findings), descriptions


class Sources:
    """The lines of the files findings are in, for the rules whose name alone does not decide."""

    def __init__(self):
        self._files = {}

    def text(self, path):
        if path not in self._files:
            try:
                self._files[path] = Path(path).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                self._files[path] = ""

        return self._files[path]

    def line(self, finding):
        lines = self.text(finding.path).splitlines()

        return lines[finding.line - 1] if 0 < finding.line <= len(lines) else ""


def hidden_reason(finding, relative, sources, library=False):
    """Why a finding is not worth reading, or None when it is."""
    if GENERATED.search(relative):
        return "in generated code"

    if TEST_PROJECT.search(relative):
        return "in a test project, `--tests` includes them"

    for reason, patterns in NOISE.items():
        if matches(finding.rule, patterns):
            return reason

    if library and matches(finding.rule, LIBRARY_NOISE):
        return "public API of a library, which its own solution does not use"

    return hidden_by_context(finding, relative, sources)


def hidden_by_context(finding, relative, sources):
    """The rules that are right in one place and wrong in another."""
    line = sources.line(finding)

    if finding.rule == "AccessToDisposedClosure":
        # A query is translated, not called later: `context.Orders.Where(order => context.Users.Any(...))`.
        contexts = re.findall(r"\bvar (\w+) = [^;]*DbContext", sources.text(finding.path))

        if any(re.search(rf"\b{name}\b", line) for name in contexts):
            return "a DbContext inside its own query"

    if finding.rule == "InvocationIsCultureSensitive" and (relative.endswith(".razor") or "Parse" not in finding.text
                                                           and re.search(r'ToString\("[A-Za-z]\d*"\)', line)):
        return "text for the reader, in the reader's culture"

    if finding.rule == "InvalidXmlDocComment" and "no matching param tag" in finding.text:
        return "a parameter without a <param> tag"

    if finding.rule == "UnusedAutoPropertyAccessor.Local" and not re.search(r"\.get'", finding.text):
        return "a setter only EF Core or a serializer uses"

    # An enum member is a value somebody stores, and a property may be bound by name; a method or a type is just unused.
    if finding.rule == "UnusedMember.Global" and not finding.text.startswith("Method "):
        return "an unused member that is not a method"

    if finding.rule == "UnusedType.Global" and "/Platforms/" in f"/{relative}":
        return "started by the platform"

    return None


def print_rules(findings, descriptions, limit, again="--last"):
    """Every rule with its places, the rarest first: one odd finding says more than the fiftieth of a kind."""
    by_rule = collections.defaultdict(list)

    for finding in findings:
        by_rule[finding.rule].append(finding)

    for rule, places in sorted(by_rule.items(), key=lambda item: (len(item[1]), item[0])):
        print(f"\n{rule} ({len(places)})  {descriptions.get(rule, '')[:100]}")

        for finding in places[:limit]:
            print(f"  {os.path.relpath(finding.path, project.root)}:{finding.line}  {finding.text[:140]}")

        if limit is not None and len(places) > limit:
            print(f"  ... {len(places) - limit} more: inspect {again} --rule {rule}")


def print_counts(title, counts):
    if counts:
        print(f"\n{title}")

        for name, count in counts.most_common():
            print(f"  {count:>5}  {name}")


def command_inspect(arguments):
    report = Path(arguments.report) if arguments.report else cache_folder() / "report.sarif"

    if arguments.report or arguments.last:
        if not report.is_file():
            sys.exit(f"refused: there is no report at {report}")

        print(f"Report of {time.strftime('%Y-%m-%d %H:%M', time.localtime(report.stat().st_mtime))}: {report}")
    else:
        settings = cache_folder() / "Rider.DotSettings"
        source = rider_settings()
        write_settings(source, settings)
        # A run that fails writes no report, and the one before must not pass for it.
        report.unlink(missing_ok=True)
        print(f"Inspecting {solution().name} with {'the rules of ' + source.parts[-3] if source else 'the default rules'}, "
              "this takes minutes the first time ...", flush=True)
        seconds = run_jb("inspectcode", f"--output={report}", *([f"--settings={settings}"] if source else []))
        print(f"  {seconds:.0f} s, report: {report}")

    findings, descriptions = read_report(report, solution().parent)

    if arguments.rule:
        chosen = [finding for finding in findings if matches(finding.rule, arguments.rule)]
        print_rules(chosen, descriptions, None)
        print(f"\n{len(chosen)} finding(s)")

        return 0

    total = len(findings)

    if arguments.changed:
        split = gitdiff.split(str(project.root), arguments.against, findings)

        if split is None:
            sys.exit(f"refused: there is no {arguments.against} here to compare with")

        findings = split[0]
        print(f"  {len(findings)} of {total} finding(s) are on lines changed against {arguments.against}")

    print_findings(findings, descriptions, arguments.tests, f"--report {arguments.report}" if arguments.report else "--last")

    return 0


def print_findings(findings, descriptions, tests=False, again="--last"):
    sources = Sources()
    library = project.get("nuget") is not None
    worth_reading, style, cleanup, hidden = [], collections.Counter(), collections.Counter(), collections.Counter()

    for finding in findings:
        relative = os.path.relpath(finding.path, project.root).replace(os.sep, "/")

        # Without its folder a test file is judged like any other.
        reason = hidden_reason(finding, TEST_PROJECT.sub("/", relative) if tests else relative, sources, library)

        if reason:
            hidden[reason] += 1
        elif matches(finding.rule, CLEANUP) and relative.endswith(".cs"):
            cleanup[finding.rule] += 1
        elif matches(finding.rule, (*STYLE, *CLEANUP)) or finding.level == "note" and not matches(finding.rule, SUGGESTIONS_WORTH_READING):
            style[finding.rule] += 1
        else:
            worth_reading.append(finding)

    print(f"\n{len(worth_reading)} of {len(findings)} finding(s) worth reading:")
    print_rules(worth_reading, descriptions, LISTED_PER_RULE, again)
    print_counts("Style, by rule:", style)
    print_counts("What `dotnet.py cleanup` removes:", cleanup)
    print_counts("Left out:", hidden)


# --- cleanup ---------------------------------------------------------------------------------------------------------

def git(*arguments):
    return subprocess.run(["git", *arguments], cwd=project.root, capture_output=True, text=True, errors="replace").stdout


def source_files():
    """Every C# file git knows or would add, with the digest of its content.

    No .razor files: `jb` misreads them. It took a cast out of an attribute that the component needed, and laid out the
    markup anew everywhere.
    """
    names = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.cs").split("\0")

    return {name: hashlib.sha256((project.root / name).read_bytes()).digest()
            for name in names if name and (project.root / name).is_file()}


def compiled_twice(known):
    """The files a project compiles from another folder: `<Compile Include="..\\Shared\\**\\*.cs" />`.

    `jb` cleans them once per project. The last element of a list got two commas, and a `using` was removed that only one
    of the projects has as a global one.
    """
    patterns = set()

    for name in git("ls-files", "*.csproj", "*.props", "*.targets").splitlines():
        text = (project.root / name).read_text(encoding="utf-8-sig", errors="replace")

        for include in re.findall(r'<Compile\s[^>]*?Include="([^"]+)"', text):
            for part in include.replace("$(MSBuildThisFileDirectory)", "").replace("\\", "/").split(";"):
                path = os.path.normpath(os.path.join(os.path.dirname(name), part.strip()))

                if part.strip().startswith("../"):
                    patterns.add(path.replace("**/", "*"))

    return {name for name in known if matches(name, patterns)}


def files_to_clean(arguments, known):
    """The files the command is about, relative to the repository. Generated ones are never among them."""
    if arguments.all:
        asked = [project.root]
    elif arguments.paths:
        asked = arguments.paths
    elif gitdiff.has_revision(str(project.root), arguments.against):
        # A new folder is one entry here, so what changed can be a folder as well.
        asked = gitdiff.changed_files(str(project.root), arguments.against)
    else:
        sys.exit(f"refused: there is no {arguments.against} here to compare with")

    asked = [os.path.relpath(os.path.abspath(path), project.root) for path in asked]

    return sorted(name for name in known if not GENERATED.search(name)
                  and any(path in (name, ".") or name.startswith(path + os.sep) for path in asked))


def for_jb(names):
    """`jb` reads a path from the folder of the solution."""
    return sorted(os.path.relpath(project.root / name, solution().parent) for name in names)


def command_cleanup(arguments):
    if arguments.all and (arguments.paths or arguments.against != MAIN_BRANCH):
        sys.exit("refused: --all is the whole solution; leave it out to clean up paths or what changed")

    if arguments.all and git("status", "--porcelain", "--untracked-files=no").strip():
        sys.exit("refused: --all rewrites files everywhere; commit first, so that `git restore .` can take it back")

    before = source_files()
    shared = compiled_twice(before)
    files = [name for name in files_to_clean(arguments, before) if name not in shared]

    if not files:
        print("No source files to clean up.")

        return 0

    settings = cache_folder() / "Rider.DotSettings"
    rider_profile = write_settings(rider_settings(), settings)
    profile = USINGS_PROFILE if arguments.usings else arguments.profile or rider_profile

    if profile is None:
        sys.exit("refused: Rider has no cleanup profile set on this machine; name one with --profile, or use --usings")

    print(f"Cleaning up {len(files)} file(s) with {profile} ...", flush=True)

    if shared:
        print(f"  left out: {len(shared)} file(s) that more than one project compiles")

    include = "**/*.cs" if arguments.all else ";".join(for_jb(files))
    seconds = run_jb("cleanupcode", f"--settings={settings}", f"--profile={profile}", f"--include={include}",
                     f"--exclude={';'.join([GENERATED_FOR_JB, *for_jb(shared)])}")
    changed = sorted(name for name, digest in source_files().items() if before.get(name) != digest)
    print(f"  {seconds:.0f} s, {len(changed)} file(s) changed")

    for name in changed[:40]:
        print(f"    {name}")

    if len(changed) > 40:
        print(f"    ... {len(changed) - 40} more")

    if changed:
        print("\nRead the diff and run `python3 Scripts/dotnet.py verify`: a cleanup can change what the code does.")

    return 0


def add_commands(subparsers):
    """The two commands, for `dotnet.py` and for this script on its own."""
    inspect = subparsers.add_parser("inspect", help="ReSharper's code inspection, noise left out")
    inspect.add_argument("--changed", action="store_true", help="Only findings on lines this branch changed")
    inspect.add_argument("--against", default=MAIN_BRANCH, help=f"What --changed compares with (default: {MAIN_BRANCH})")
    inspect.add_argument("--last", action="store_true", help="Read the last report again instead of running the tool")
    inspect.add_argument("--report", metavar="FILE", help="Read this SARIF report instead")
    inspect.add_argument("--rule", nargs="+", metavar="RULE", help="Every place of these rules, hidden or not; * is a wildcard")
    inspect.add_argument("--tests", action="store_true", help="Include the test projects")
    inspect.set_defaults(handler=command_inspect)

    cleanup = subparsers.add_parser("cleanup", help="ReSharper's code cleanup with the profile set up in Rider")
    cleanup.add_argument("paths", nargs="*", help="Files or folders; default: the files this branch changed")
    cleanup.add_argument("--all", action="store_true", help="The whole solution, from a clean working tree only")
    cleanup.add_argument("--usings", action="store_true", help="Only remove unused usings and sort the rest")
    cleanup.add_argument("--profile", help="Another profile than the one Rider uses")
    cleanup.add_argument("--against", default=MAIN_BRANCH, help=f"What counts as changed (default: against {MAIN_BRANCH})")
    cleanup.set_defaults(handler=command_cleanup)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_commands(parser.add_subparsers(dest="command", required=True))
    arguments = parser.parse_args()

    return arguments.handler(arguments)


if __name__ == "__main__":
    sys.exit(main())

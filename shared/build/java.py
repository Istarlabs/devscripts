#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""One entry point for the routine Java chores in a project without a build tool.

For the shape an Eclipse project has: sources in src/, tests in test/, the libraries as .jar files in
lib/, and `javac` from the JDK. The same reasoning as `rust.py` and `cpp.py`: fixed flags, English
diagnostics on a German machine, one command. A Maven or Gradle project is refused, not half-built.

    python3 Scripts/java.py verify                    clean build + tests + licence lines
    python3 Scripts/java.py verify --quick            build only
    python3 Scripts/java.py verify --against master   diff base for "warnings on changed lines"
    python3 Scripts/java.py warnings                  warnings by lint, most frequent first
    python3 Scripts/java.py warnings --code rawtypes  every occurrence of one lint
    python3 Scripts/java.py test [filter] [--details] the test classes, with their output
    python3 Scripts/java.py run [--main CLASS] -- ARGS    build, then run [java] main_class
    python3 Scripts/java.py jar                       a jar that runs with `java -jar`, the libraries beside it
    python3 Scripts/java.py packages                  the libraries and the version each one states
    python3 Scripts/java.py packages --missing        packages the libraries use that neither they nor the JDK
                                                      have (jdeps); a NoClassDefFoundError before it happens
    python3 Scripts/java.py toolchain                 the JDK this runs, and what the project asks of it

A test is a class in the test folders whose name ends in Test and which has a main method: it passes when
it exits with 0. Assertions are on (-ea).

`verify` reports warnings on the lines this branch changed separately from the ones that were already
there. Exit code is non-zero when the build, a test or the licence check fails.

    [java]
    main_class = "com.example.Main"     # run and jar need it
    sources = ["src"]                   # everything in them that is not .java is copied beside the classes
    tests = ["test"]
    libraries = ["lib"]                 # searched for .jar files, *-javadoc.jar and *-sources.jar left out
    build_dir = "build"
    release = 17                        # javac --release; default: the version of the JDK
    lint = "all,-serial"                # javac -Xlint; default "all"
    jvm_args = []                       # for run
    test_jvm_args = []                  # for test, e.g. ["-Djava.awt.headless=true"]
"""
import argparse
import collections
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import gitdiff
from project import project

REPO = str(project.root)

MAIN_CLASS = project.get("java.main_class", "")
SOURCES = [project.root / folder for folder in project.get("java.sources", ["src"])]
TESTS = [project.root / folder for folder in project.get("java.tests", ["test"])]
LIBRARIES = [project.root / folder for folder in project.get("java.libraries", ["lib"])]
BUILD_DIR = project.root / project.get("java.build_dir", "build")
RELEASE = project.get("java.release")
LINT = project.get("java.lint", "all")
JVM_ARGS = project.get("java.jvm_args", [])
TEST_JVM_ARGS = project.get("java.test_jvm_args", [])

CLASSES = BUILD_DIR / "classes"
TEST_CLASSES = BUILD_DIR / "test-classes"

BUILD_TOOLS = ("pom.xml", "build.gradle", "build.gradle.kts")

# JAVA_TOOL_OPTIONS makes every JDK tool print "Picked up JAVA_TOOL_OPTIONS: ..." in front of its answer. The
# tools whose output is read here do without it; a program that is run or tested keeps it.
TOOL_ENV = {name: value for name, value in os.environ.items() if name != "JAVA_TOOL_OPTIONS"}

DIAGNOSTIC = re.compile(r"^(?:(?P<path>.+?\.java):(?P<line>\d+): )?(?P<level>warning|error): "
                        r"(?:\[(?P<code>[\w.-]+)\] )?(?P<text>.+)$")
HAS_MAIN = re.compile(r"\bstatic\s+void\s+main\s*\(")
PACKAGE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.MULTILINE)
JDEPS_MISSING = re.compile(r"^\s+\S+\s+->\s+(?P<name>\S+)\s+not found$")
JDEPS_JAR = re.compile(r"^(?P<jar>\S+\.jar) -> ")


def refuse(message):
    sys.stderr.write(f"refused: {message}\n")
    sys.exit(2)


def run(command):
    return subprocess.run(command, cwd=REPO, env=TOOL_ENV, capture_output=True, text=True, errors="replace")


def relative(path):
    return os.path.relpath(path, REPO)


def java_files(folders):
    return sorted(path for folder in folders if folder.is_dir() for path in folder.rglob("*.java"))


def libraries():
    return sorted(path for folder in LIBRARIES if folder.is_dir() for path in folder.rglob("*.jar")
                  if not path.name.endswith(("-javadoc.jar", "-sources.jar")))


def classpath(*entries):
    return os.pathsep.join(str(entry) for entry in entries)


def diagnostics(output):
    """(errors, warnings) out of javac's English output, each entry (absolute path, line, lint, message).

    An entry without a position belongs to the whole build, such as a bad --release; its path is "".
    """
    errors, warnings = [], []

    for line in output.splitlines():
        match = DIAGNOSTIC.match(line)

        if not match:
            continue

        path = os.path.normpath(os.path.join(REPO, match["path"])) if match["path"] else ""
        entry = (path, int(match["line"] or 0), match["code"] or "", match["text"].strip())
        (errors if match["level"] == "error" else warnings).append(entry)

    return errors, sorted(set(warnings))


def compile_folders(folders, target, compile_classpath):
    """Compile every source of these folders into an emptied `target`, and copy the other files beside them.

    Always all of it: javac takes about a second for a project of this kind, and a class whose source is
    gone would otherwise stay behind and keep the build green.
    """
    files = java_files(folders)
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)

    # The list goes through a file because the command line has a length limit. Quoted, for a path with a space.
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as listing:
        listing.write("".join('"' + str(path).replace("\\", "\\\\") + '"\n' for path in files))
        listing.flush()
        command = ["javac", "-J-Duser.language=en", "-encoding", "UTF-8", f"-Xlint:{LINT}",
                   "-Xmaxerrs", "10000", "-Xmaxwarns", "10000", "-d", str(target)]

        if compile_classpath:
            command += ["-cp", compile_classpath]

        if RELEASE:
            command += ["--release", str(RELEASE)]

        completed = run(command + [f"@{listing.name}"])

    errors, warnings = diagnostics(completed.stdout + completed.stderr)

    # A failure without a diagnostic is a broken invocation, not a clean build.
    if completed.returncode != 0 and not errors:
        sys.stderr.write((completed.stderr or completed.stdout).strip() + "\n")
        sys.exit(completed.returncode)

    for folder in folders:
        for path in folder.rglob("*") if folder.is_dir() else ():
            if path.is_file() and path.suffix != ".java":
                copy = target / path.relative_to(folder)
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, copy)

    return errors, warnings


def build(with_tests=True):
    """Compile the sources and then the tests; returns (errors, warnings) of both."""
    if tool := next((name for name in BUILD_TOOLS if (project.root / name).is_file()), None):
        refuse(f"{tool} belongs to a build tool, and java.py builds with javac alone")

    if shutil.which("javac") is None:
        refuse("javac not found - 'sudo dnf install java-latest-openjdk-devel'")

    if not java_files(SOURCES):
        refuse(f"no .java file in {', '.join(relative(folder) for folder in SOURCES)} - set [java] sources")

    print("Building (javac) ...")
    errors, warnings = compile_folders(SOURCES, CLASSES, classpath(*libraries()))

    if not errors and with_tests and java_files(TESTS):
        errors, more = compile_folders(TESTS, TEST_CLASSES, classpath(CLASSES, *libraries()))
        warnings = sorted({*warnings, *more})

    return errors, warnings


def show(entries, limit=20):
    for path, line, code, text in entries[:limit]:
        where = f"{relative(path)}:{line}" if path else "(no position)"
        print(f"    {where}  {code}  {text}")

    if len(entries) > limit:
        print(f"    ... and {len(entries) - limit} more")


def build_or_report(with_tests=True):
    """The warnings of a build that worked, or None after its errors were printed."""
    errors, warnings = build(with_tests)

    if errors:
        print(f"\nBUILD FAILED - {len(errors)} error(s):\n")
        show(errors)

        return None

    return warnings


def command_verify(arguments):
    warnings = build_or_report()

    if warnings is None:
        return 1

    print(f"  no errors, {len(warnings)} warning(s)")
    split = gitdiff.split(REPO, arguments.against, warnings)

    if split is not None:
        introduced, nearby, touched = split

        if introduced:
            print(f"\n  {len(introduced)} warning(s) ON LINES THIS BRANCH CHANGED:")
            show(introduced, limit=len(introduced))
        else:
            print(f"  no warnings on changed lines ({len(touched)} file(s) touched vs {arguments.against})")

        if nearby:
            print(f"  ({len(nearby)} pre-existing warning(s) elsewhere in those files)")
    elif warnings:
        print(f"  ({arguments.against} does not exist here - listing every warning instead)")
        show(warnings)

    if arguments.quick:
        return 0

    return run_tests(None, arguments.details) or check_spdx(arguments)


def check_spdx(arguments):
    """Report source files without the SPDX licence lines, in a project that has an [spdx] block."""
    if arguments.no_spdx_check or project.get("spdx") is None:
        return 0

    # spdx.py asks git which files are the project's own.
    if not (project.root / ".git").exists():
        print("\nNo SPDX check: not a git repository")

        return 0

    # No sys.path juggling: the project's Scripts folder holds a *shim*, and importing that runs it
    # as __main__ against this command's argv. The shim already put this checkout on the path.
    import spdx

    print("\nChecking SPDX licence lines ...")
    found = spdx.missing()

    if not found:
        print("  every source file carries them")

        return 0

    print(f"  {len(found)} file(s) without them:")

    for path in found[:20]:
        print(f"    {path}")

    print("\n  python3 Scripts/spdx.py apply adds them.")

    return 1


def command_warnings(arguments):
    warnings = build_or_report()

    if warnings is None:
        return 1

    if arguments.code:
        matching = [warning for warning in warnings if warning[2] == arguments.code]
        print(f"\n{arguments.code}: {len(matching)} occurrence(s)\n")
        show(matching, limit=len(matching))

        return 0

    print(f"\n{len(warnings)} warning(s), by lint:\n")

    for code, count in collections.Counter(code or "(no lint)" for _, _, code, _ in warnings).most_common():
        print(f"  {code:<40} {count:>4}")

    return 0


def class_name(text, stem):
    """The full name of the class a source file is named after."""
    package = PACKAGE.search(text)

    return f"{package[1]}.{stem}" if package else stem


# ponytail: main methods only, which is what the projects here have. JUnit needs its console launcher in a
# library folder and one more branch in run_tests; until a project uses it, its tests are named, not run.
def find_tests():
    """(test classes with a main method, files that need JUnit)."""
    runnable, junit = [], []

    for path in java_files(TESTS):
        text = path.read_text(encoding="utf-8", errors="replace")

        if path.stem.endswith("Test") and HAS_MAIN.search(text):
            runnable.append(class_name(text, path.stem))
        elif "import org.junit." in text or "import static org.junit." in text:
            junit.append(relative(path))

    return runnable, junit


def run_tests(name_filter, details):
    runnable, junit = find_tests()

    if junit:
        print(f"\n{len(junit)} JUnit test file(s), which java.py cannot run:")

        for path in junit:
            print(f"    {path}")

        return 1

    chosen = [name for name in runnable if not name_filter or name_filter in name]

    if not chosen:
        print(f"\nNo test class{f' matching {name_filter!r}' if name_filter else ''} in "
              f"{', '.join(relative(folder) for folder in TESTS)}")

        # Nothing to run is fine for a project without tests, and a typing mistake when a name was given.
        return 1 if name_filter else 0

    print("\nTesting ...")
    failed = []

    for name in chosen:
        completed = subprocess.run(["java", "-ea", *TEST_JVM_ARGS, "-cp",
                                    classpath(TEST_CLASSES, CLASSES, *libraries()), name],
                                   cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   errors="replace")

        if completed.returncode != 0:
            failed.append(name)

        if completed.returncode != 0 or details:
            print(f"\n  {name}: {'FAILED' if completed.returncode else 'passed'}")
            lines = [line for line in completed.stdout.splitlines()
                     if not line.startswith("Picked up JAVA_TOOL_OPTIONS")]

            for line in lines if details else lines[-5:]:
                print(f"    {line}")

    print(f"\n  {len(chosen) - len(failed)} passed, {len(failed)} failed")

    if failed and not details:
        print("  'test --details' prints the whole output")

    return 1 if failed else 0


def command_test(arguments):
    return 1 if build_or_report() is None else run_tests(arguments.filter, arguments.details)


def main_class():
    return MAIN_CLASS or refuse('no main class: set [java] main_class = "com.example.Main" in Scripts/project.toml')


def command_run(arguments):
    name = arguments.main or main_class()

    if build_or_report(with_tests=False) is None:
        return 1

    # argparse.REMAINDER keeps the `--` that separates this script's flags from the program's.
    passed = arguments.arguments[1:] if arguments.arguments[:1] == ["--"] else arguments.arguments

    # Not captured: the output belongs on the terminal as it happens.
    return subprocess.run(["java", *JVM_ARGS, "-cp", classpath(CLASSES, *libraries()), name, *passed],
                          cwd=REPO).returncode


def manifest(main, jars):
    """A jar manifest. A line holds 72 bytes at most, and a longer one goes on in the next after a space."""
    text = ""

    for line in (f"Main-Class: {main}", "Class-Path: " + " ".join(f"lib/{jar}" for jar in jars)):
        while len(line) > 70:
            text, line = text + line[:70] + "\n", " " + line[70:]

        text += line + "\n"

    return text


def command_jar(_arguments):
    """build/dist/<name>.jar with the libraries in build/dist/lib, where its manifest looks for them."""
    main, jars = main_class(), libraries()

    if doubled := [name for name, count in collections.Counter(jar.name for jar in jars).items() if count > 1]:
        refuse(f"more than one library is called {', '.join(doubled)}")

    if build_or_report(with_tests=False) is None:
        return 1

    dist = BUILD_DIR / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    (dist / "lib").mkdir(parents=True)

    for jar in jars:
        shutil.copy2(jar, dist / "lib")

    target = dist / f"{project.name}.jar"

    with tempfile.NamedTemporaryFile("w", suffix=".mf", encoding="utf-8") as handle:
        handle.write(manifest(main, [jar.name for jar in jars]))
        handle.flush()
        completed = run(["jar", "--create", "--file", str(target), "--manifest", handle.name, "-C", str(CLASSES), "."])

    if completed.returncode != 0:
        sys.stderr.write((completed.stderr or completed.stdout).strip() + "\n")

        return completed.returncode

    print(f"  {relative(target)} and {len(jars)} librar{'y' if len(jars) == 1 else 'ies'} in {relative(dist / 'lib')}")
    print(f"  java -jar {relative(target)}")

    if JVM_ARGS:
        print(f"  a manifest cannot carry [java] jvm_args, so they go in front of -jar: {' '.join(JVM_ARGS)}")

    return 0


def library_version(jar):
    """What the manifest says, or "-". A file name is no proof: jaxb-impl.jar carries none."""
    try:
        with zipfile.ZipFile(jar) as archive:
            text = archive.read("META-INF/MANIFEST.MF").decode("utf-8", errors="replace")
    except (KeyError, zipfile.BadZipFile):
        return "-"

    for key in ("Implementation-Version", "Bundle-Version", "Specification-Version"):
        if match := re.search(rf"^{key}: *(.+?)\s*$", text, re.MULTILINE):
            return match[1]

    return "-"


def missing_packages(output):
    """{package: number of missing classes per jar} out of `jdeps --missing-deps`."""
    missing, jar = collections.defaultdict(collections.Counter), ""

    # A set: two classes of a jar that need the same missing one are one missing class.
    for line in dict.fromkeys(output.splitlines()):
        if match := JDEPS_JAR.match(line):
            jar = match["jar"]
        elif match := JDEPS_MISSING.match(line):
            missing[match["name"].rpartition(".")[0]][jar] += 1

    return missing


def command_packages(arguments):
    jars = libraries()

    if not jars:
        print(f"No .jar file in {', '.join(relative(folder) for folder in LIBRARIES)}")

        return 0

    if not arguments.missing:
        print(f"{len(jars)} librar{'y' if len(jars) == 1 else 'ies'}:\n")

        for jar in jars:
            print(f"  {relative(jar):<44} {library_version(jar)}")

        return 0

    completed = run(["jdeps", "-J-Duser.language=en", "--multi-release", "base", "--missing-deps",
                     "-cp", classpath(*jars), *map(str, jars)])

    if completed.returncode != 0:
        sys.stderr.write((completed.stderr or completed.stdout).strip() + "\n")

        return completed.returncode

    missing = missing_packages(completed.stdout)

    if not missing:
        print("The libraries find every class they refer to.")

        return 0

    print("Neither the libraries nor this JDK have these. Many are optional features nobody uses; a\n"
          "NoClassDefFoundError at runtime is one that is not.\n")

    for package, users in sorted(missing.items()):
        print(f"  {package:<44} used by {', '.join(sorted(users))}")

    return 0


def command_toolchain(_arguments):
    for tool in ("java", "javac"):
        if shutil.which(tool) is None:
            print(f"{tool} not found")
            continue

        completed = run([tool, "--version"])
        print((completed.stdout or completed.stderr).splitlines()[0])

    print(f"\n[java] release: {RELEASE or 'not set - the version of the JDK above'}")
    installed = sorted(path.name for path in Path("/usr/lib/jvm").glob("*")
                       if path.is_dir() and not path.is_symlink())
    print(f"Installed in /usr/lib/jvm: {', '.join(installed) or 'none'}")

    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest="command")
    main_branch = project.get("repo.main_branch", "master")

    verify = subparsers.add_parser("verify", help="Clean build, tests and the licence lines")
    verify.add_argument("--quick", action="store_true", help="Build only, skip the tests")
    verify.add_argument("--against", default=main_branch, help=f"Diff base (default: {main_branch})")
    verify.add_argument("--details", action="store_true", help="Print the whole output of the tests")
    verify.add_argument("--no-spdx-check", action="store_true", help="Skip the check for SPDX licence lines")
    verify.set_defaults(handler=command_verify)

    warnings = subparsers.add_parser("warnings", help="Warnings by lint, most frequent first")
    warnings.add_argument("--code", help="List every occurrence of one lint, e.g. rawtypes")
    warnings.set_defaults(handler=command_warnings)

    tests = subparsers.add_parser("test", help="Build and run the test classes")
    tests.add_argument("filter", nargs="?", help="Only test classes whose full name contains this")
    tests.add_argument("--details", action="store_true", help="Print the whole output, of a passing test too")
    tests.set_defaults(handler=command_test)

    run_command = subparsers.add_parser("run", help="Build, then run the main class")
    run_command.add_argument("--main", metavar="CLASS", help="Another class than [java] main_class")
    run_command.add_argument("arguments", nargs=argparse.REMAINDER, help="Passed to the program unchanged")
    run_command.set_defaults(handler=command_run)

    subparsers.add_parser("jar", help="A runnable jar with the libraries beside it") \
        .set_defaults(handler=command_jar)

    packages = subparsers.add_parser("packages", help="The libraries and their versions")
    packages.add_argument("--missing", action="store_true", help="Packages the libraries use that nothing provides")
    packages.set_defaults(handler=command_packages)

    subparsers.add_parser("toolchain", help="The JDK, and the version the project asks for") \
        .set_defaults(handler=command_toolchain)

    arguments = parser.parse_args()

    if arguments.command is None:
        parser.print_help()

        return 0

    return arguments.handler(arguments)


if __name__ == "__main__":
    sys.exit(main())

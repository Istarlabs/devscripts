#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""One entry point for the routine Java chores: javac alone, or Maven where there is a pom.xml.

Without a pom.xml it expects the shape an Eclipse project has: sources in src/, tests in test/, the
libraries as .jar files in lib/, and `javac` from the JDK. The same reasoning as `rust.py` and `cpp.py`:
fixed flags, English diagnostics on a German machine, one command. A Gradle project is refused.

    python3 Scripts/java.py verify                    clean build + tests + licence lines
    python3 Scripts/java.py verify --quick            build only
    python3 Scripts/java.py verify --against master   diff base for "warnings on changed lines"
    python3 Scripts/java.py warnings                  warnings by lint, most frequent first
    python3 Scripts/java.py warnings --code rawtypes  every occurrence of one lint
    python3 Scripts/java.py test [filter] [--details] the test classes, with their output
    python3 Scripts/java.py run [--main CLASS] -- ARGS    build, then run [java] main_class
    python3 Scripts/java.py jar [--main CLASS]        a jar that runs with `java -jar`, the libraries beside it
    python3 Scripts/java.py packages                  the libraries and the version each one states
    python3 Scripts/java.py packages --missing        packages the libraries use that neither they nor the JDK
                                                      have (jdeps); a NoClassDefFoundError before it happens
    python3 Scripts/java.py packages --outdated       Maven only: libraries and plugins with a newer release
    python3 Scripts/java.py toolchain                 the JDK this runs, and what the project asks of it

A test is a class in the test folders whose name ends in Test and which has a main method: it passes when
it exits with 0. Assertions are on (-ea).

With a pom.xml everything is built by Maven, into target/. `run` and `jar` start the result with the local
java, with the libraries Maven copied to target/lib. Maven is the wrapper of the project (./mvnw, which
fetches the version it names), else the installed `mvn`. With [java] image it is a throw-away podman
container instead: a project that asks for Java 6 or 7 needs a JDK no distribution ships any more, and
docker.io/library/maven:3.9-eclipse-temurin-8 has one. Its downloads stay in a podman volume.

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
    encoding = "windows-1252"           # of the sources, for Eclipse on an old Windows; default "UTF-8"
    jvm_args = []                       # for run
    test_jvm_args = []                  # for test, e.g. ["-Djava.awt.headless=true"]
    server = ["./mvnw", "-f", "server", "exec:java"]    # what the program talks to: run starts it first, and
                                        # stops it with the program; its output goes to server.log in the build folder
    server_port = 1099                  # run waits until it is open, and starts no server when it already is
    image = ""                          # Maven only: the container to build in
    run_goals = ["package", "-DskipTests", "wildfly:run"]    # Maven only: what run does when there is no main
                                        # class, as for a web application that an application server runs
"""
import argparse
import collections
import contextlib
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import gitdiff
from project import project

REPO = str(project.root)

MAIN_CLASS = project.get("java.main_class", "")
SOURCES = [project.root / folder for folder in project.get("java.sources", ["src"])]
TESTS = [project.root / folder for folder in project.get("java.tests", ["test"])]
MAVEN = (project.root / "pom.xml").is_file()
BUILD_DIR = project.root / ("target" if MAVEN else project.get("java.build_dir", "build"))
RELEASE = project.get("java.release")
LINT = project.get("java.lint", "all")
ENCODING = project.get("java.encoding", "UTF-8")
JVM_ARGS = project.get("java.jvm_args", [])
TEST_JVM_ARGS = project.get("java.test_jvm_args", [])
SERVER = project.get("java.server", [])
SERVER_PORT = project.get("java.server_port")
SERVER_START_SECONDS = 180  # the first start may download libraries

LIBRARIES = [BUILD_DIR / "lib"] if MAVEN else [
    project.root / folder for folder in project.get("java.libraries", ["lib"])]

CLASSES = BUILD_DIR / "classes"
TEST_CLASSES = BUILD_DIR / "test-classes"

MAVEN_IMAGE = project.get("java.image", "")
RUN_GOALS = project.get("java.run_goals", [])
GRADLE_FILES = ("build.gradle", "build.gradle.kts")

# In the JDK up to Java 10 and gone with 11, so code from before then compiles without a library there.
LEFT_THE_JDK = ("javax.xml.bind", "javax.activation", "javax.annotation", "javax.jws", "javax.xml.ws",
                "javax.xml.soap", "javax.transaction", "org.omg")

# JAVA_TOOL_OPTIONS makes every JDK tool print "Picked up JAVA_TOOL_OPTIONS: ..." in front of its answer. The
# tools whose output is read here do without it; a program that is run or tested keeps it.
TOOL_ENV = {name: value for name, value in os.environ.items() if name != "JAVA_TOOL_OPTIONS"}

DIAGNOSTIC = re.compile(r"^(?:(?P<path>.+?\.java):(?P<line>\d+): )?(?P<level>warning|error): "
                        r"(?:\[(?P<code>[\w.-]+)\] )?(?P<text>.+)$")
MAVEN_DIAGNOSTIC = re.compile(r"^\[(?P<level>WARNING|ERROR)\] (?P<path>/.+?\.java):\[(?P<line>\d+),\d+\] "
                              r"(?:\[(?P<code>[\w.-]+)\] )?(?P<text>.+)$")
SYMBOL = re.compile(r"^(?:\[ERROR\])?\s+symbol:\s+(?P<symbol>.+)$")
NO_PACKAGE = re.compile(r"^package (?P<name>\S+) does not exist$")
MAVEN_RESULT = re.compile(r"Tests run:|Tests are skipped|No tests to run|Building (?:jar|war|ear):")
MAVEN_LIBRARY = re.compile(r"^\[INFO\]\s+(?P<name>[^\s:]+:[^\s:]+):[^\s:]+:(?P<version>[^\s]+):(?P<scope>\w+)\b")
MAVEN_UPDATE = re.compile(r"^\[INFO\]\s+(?P<name>[^\s:]+:[^\s:]+) \.+\s*(?P<versions>\S+ -> \S+)$")
# Since Java 25 a main method needs neither static nor a parameter.
HAS_MAIN = re.compile(r"\bvoid\s+main\s*\(")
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
    """(errors, warnings) out of the English output of javac or Maven, each entry (absolute path, line, lint,
    message).

    An entry without a position belongs to the whole build, such as a bad --release; its path is "".
    "cannot find symbol" gets the symbol, which javac prints a few lines further down.
    """
    errors, warnings = [], []

    for line in output.splitlines():
        if (symbol := SYMBOL.match(line)) and errors and errors[-1][3] == "cannot find symbol":
            errors[-1] = (*errors[-1][:3], f"cannot find symbol: {' '.join(symbol['symbol'].split())}")

        match = DIAGNOSTIC.match(line) or MAVEN_DIAGNOSTIC.match(line)

        if not match:
            continue

        path = os.path.normpath(os.path.join(REPO, match["path"])) if match["path"] else ""
        entry = (path, int(match["line"] or 0), match["code"] or "", match["text"].strip())
        (errors if match["level"].lower() == "error" else warnings).append(entry)

    # Maven prints every error a second time in its summary.
    return list(dict.fromkeys(errors)), sorted(set(warnings))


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
        command = ["javac", "-J-Duser.language=en", "-encoding", ENCODING, f"-Xlint:{LINT}",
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


def maven_command(*goals):
    """Maven, in the container of [java] image when there is one. The project is mounted at its own path, so what
    Maven says about a file is true outside as well."""
    wrapper = project.root / "mvnw"
    command = [str(wrapper) if wrapper.is_file() and not MAVEN_IMAGE else "mvn",
               "--batch-mode", "--no-transfer-progress", *goals]

    if MAVEN_IMAGE:
        command = ["podman", "run", "--rm", "-v", f"{REPO}:{REPO}:Z", "-v", "devscripts-maven:/root/.m2",
                   "-w", REPO, MAVEN_IMAGE, *command]

    if shutil.which(command[0]) is None:
        refuse(f"{command[0]} not found - 'sudo dnf install {'podman' if MAVEN_IMAGE else 'maven'}'" + (
            "" if MAVEN_IMAGE else ", or give the project a wrapper: mvn wrapper:wrapper -Dtype=only-script"))

    return command


def maven(*goals):
    return subprocess.run(maven_command(*goals), cwd=REPO, env={**TOOL_ENV, "MAVEN_OPTS": "-Duser.language=en"},
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")


def show_maven_errors(output):
    lines = [line for line in output.splitlines() if line.startswith("[ERROR]") and "[Help" not in line]
    print("\n".join(f"    {line}" for line in (lines or output.splitlines())[:20]))


def build_with_maven(with_libraries):
    print("Building (mvn) ...")
    copy = ["dependency:copy-dependencies", "-DincludeScope=runtime",
            f"-DoutputDirectory={LIBRARIES[0]}"] if with_libraries else []
    completed = maven("clean", "test-compile", *copy, "-Dmaven.compiler.showWarnings=true",
                      "-Dmaven.compiler.showDeprecation=true")
    errors, warnings = diagnostics(completed.stdout)

    if completed.returncode != 0 and not errors:
        show_maven_errors(completed.stdout)
        sys.exit(completed.returncode)

    return errors, warnings


def build(with_tests=True):
    """Compile the sources and then the tests; returns (errors, warnings) of both.

    Without the tests it is a program about to run, which needs its libraries next to it.
    """
    if MAVEN:
        return build_with_maven(with_libraries=not with_tests)

    if tool := next((name for name in GRADLE_FILES if (project.root / name).is_file()), None):
        refuse(f"{tool} belongs to Gradle, and java.py builds with javac or Maven")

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


def show_causes(errors):
    """What stands behind a wall of errors: one missing library causes hundreds of them."""
    missing = collections.Counter(match["name"] for *_, text in errors if (match := NO_PACKAGE.match(text)))

    if missing:
        print("\n  Packages that no library has:")

    for name, count in missing.most_common():
        left = any(f"{name}.".startswith(f"{gone}.") for gone in LEFT_THE_JDK)
        print(f"    {name:<44} {count:>4}{'  left the JDK with Java 11, needs a library now' if left else ''}")

    if marked := sorted({relative(path) for path, *_, text in errors if r"'\ufeff'" in text}):
        print("\n  These start with a byte order mark, which javac refuses. Save them as UTF-8 without one:")
        print("\n".join(f"    {path}" for path in marked))


def build_or_report(with_tests=True):
    """The warnings of a build that worked, or None after its errors were printed."""
    errors, warnings = build(with_tests)

    if errors:
        print(f"\nBUILD FAILED - {len(errors)} error(s):\n")
        show(errors)
        show_causes(errors)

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


def run_maven_tests(name_filter, details):
    """All of `mvn verify`, so the .jar or .war is built too; with a filter only the matching tests."""
    print("\nTesting (mvn) ...")
    completed = maven("test", f"-Dtest=*{name_filter}*") if name_filter else maven("verify")

    if details:
        print(completed.stdout)
    elif completed.returncode != 0:
        show_maven_errors(completed.stdout)
    else:
        # A line per class carries its time, the total of the unit tests and that of the integration tests do not.
        print("\n".join(f"  {line.removeprefix('[INFO] ')}" for line in completed.stdout.splitlines()
                        if MAVEN_RESULT.search(line) and "Time elapsed" not in line))

    return 1 if completed.returncode else 0


def run_tests(name_filter, details):
    if MAVEN:
        return run_maven_tests(name_filter, details)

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


def main_class(arguments):
    return arguments.main or MAIN_CLASS or refuse('no main class: set [java] main_class = "com.example.Main" in Scripts/project.toml')


def is_listening(port):
    with contextlib.suppress(OSError), socket.create_connection(("localhost", port), timeout=1):
        return True

    return False


@contextlib.contextmanager
def server():
    """The [java] server while the program runs, unless there is none or one listens already."""
    if not SERVER:
        yield
        return

    if SERVER_PORT and is_listening(SERVER_PORT):
        print(f"Using the server that listens on port {SERVER_PORT} already", flush=True)
        yield
        return

    log = BUILD_DIR / "server.log"
    print(f"Starting the server ({' '.join(SERVER)}), its output is in {relative(log)} ...", flush=True)

    # A closed terminal has to stop the server too, so its signals run through the `finally` below.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(1))

    with log.open("wb") as output:
        # A session of its own: the command may be a wrapper, and all of its processes have to go.
        process = subprocess.Popen(SERVER, cwd=REPO, stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.STDOUT, start_new_session=True)

    try:
        deadline = time.monotonic() + SERVER_START_SECONDS

        while SERVER_PORT and not is_listening(SERVER_PORT):
            if process.poll() is not None or time.monotonic() > deadline:
                print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]))
                refuse(f"the server did not open port {SERVER_PORT}")

            time.sleep(0.2)

        yield
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)

        process.wait()


def in_foreground(command):
    """Run it on this terminal. Ctrl+C reaches it as well, so it is given the time to end by itself."""
    process = subprocess.Popen(command, cwd=REPO)

    try:
        return process.wait()
    except KeyboardInterrupt:
        return process.wait()
    except SystemExit:
        process.terminate()
        process.wait()
        raise


def command_run(arguments):
    name = None if RUN_GOALS and not arguments.main else main_class(arguments)

    if build_or_report(with_tests=False) is None:
        return 1

    # argparse.REMAINDER keeps the `--` that separates this script's flags from the program's.
    passed = arguments.arguments[1:] if arguments.arguments[:1] == ["--"] else arguments.arguments

    # Not captured: the output belongs on the terminal as it happens, after what was printed so far.
    sys.stdout.flush()

    with server():
        return in_foreground(["java", *JVM_ARGS, "-cp", classpath(CLASSES, *libraries()), name, *passed] if name
                             else maven_command(*RUN_GOALS, *passed))


IN_MANIFEST = {"--enable-native-access": "Enable-Native-Access", "--add-opens": "Add-Opens", "--add-exports": "Add-Exports"}


def split_jvm_args(arguments):
    """(manifest lines, the arguments a manifest has no word for)."""
    lines, rest = {}, []

    for argument in arguments:
        option, _, value = argument.partition("=")

        if value and option in IN_MANIFEST:
            lines.setdefault(IN_MANIFEST[option], []).append(value.removesuffix("=ALL-UNNAMED"))
        else:
            rest.append(argument)

    return [f"{name}: {' '.join(values)}" for name, values in lines.items()], rest


def manifest(main, jars, extra=()):
    """A jar manifest. A line holds 72 bytes at most, and a longer one goes on in the next after a space."""
    text = ""

    for line in (f"Main-Class: {main}", "Class-Path: " + " ".join(f"lib/{jar}" for jar in jars), *extra):
        while len(line) > 70:
            text, line = text + line[:70] + "\n", " " + line[70:]

        text += line + "\n"

    return text


def command_jar(arguments):
    """dist/<name>.jar with the libraries in dist/lib, where its manifest looks for them, in the build folder.

    With --main it is named after that class, so a project with two programs gets two jars.
    """
    main = main_class(arguments)
    lines, left_over = split_jvm_args(JVM_ARGS)
    dist = BUILD_DIR / "dist"
    # Maven empties the whole folder before it builds, and with it the jar of another program.
    others = {jar: jar.read_bytes() for jar in dist.glob("*.jar")}

    if build_or_report(with_tests=False) is None:
        return 1

    # Asked for after the build: Maven brings them along.
    jars = libraries()

    if doubled := [name for name, count in collections.Counter(jar.name for jar in jars).items() if count > 1]:
        refuse(f"more than one library is called {', '.join(doubled)}")

    shutil.rmtree(dist / "lib", ignore_errors=True)
    (dist / "lib").mkdir(parents=True)

    for jar, content in others.items():
        jar.write_bytes(content)

    for jar in jars:
        shutil.copy2(jar, dist / "lib")

    target = dist / f"{arguments.main.rpartition('.')[2] if arguments.main else project.name}.jar"

    with tempfile.NamedTemporaryFile("w", suffix=".mf", encoding="utf-8") as handle:
        handle.write(manifest(main, [jar.name for jar in jars], lines))
        handle.flush()
        completed = run(["jar", "--create", "--file", str(target), "--manifest", handle.name, "-C", str(CLASSES), "."])

    if completed.returncode != 0:
        sys.stderr.write((completed.stderr or completed.stdout).strip() + "\n")

        return completed.returncode

    print(f"  {relative(target)} and {len(jars)} librar{'y' if len(jars) == 1 else 'ies'} in {relative(dist / 'lib')}")
    print(f"  java -jar {relative(target)}")

    if left_over:
        print(f"  a manifest cannot carry these [java] jvm_args, so they go in front of -jar: {' '.join(left_over)}")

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


def command_maven_updates():
    """Releases only: an alpha, beta, milestone or release candidate is not an update."""
    completed = maven("versions:display-dependency-updates", "versions:display-plugin-updates",
                      "-DprocessDependencyManagementTransitive=false",
                      "-Dmaven.version.ignore=(?i).*[.-](alpha|beta|m|rc|cr|ea|snapshot|b)[.-]?[0-9]*.*")

    if completed.returncode != 0:
        show_maven_errors(completed.stdout)

        return completed.returncode

    # A long name and its versions are printed on two lines.
    lines = re.sub(r" \.+\n\[INFO\]\s+", " ... ", completed.stdout).splitlines()
    found = sorted({match.groups() for line in lines if (match := MAVEN_UPDATE.match(line))})
    print(f"{len(found)} newer release(s)" + (":\n" if found else ""))

    for name, versions in found:
        print(f"  {name:<64} {versions}")

    return 0


def command_maven_packages():
    completed = maven("dependency:list")
    found = sorted({match.groups() for line in completed.stdout.splitlines()
                    if (match := MAVEN_LIBRARY.match(line))})

    if completed.returncode != 0:
        show_maven_errors(completed.stdout)

        return completed.returncode

    print(f"{len(found)} librar{'y' if len(found) == 1 else 'ies'}, those of the libraries included:\n")

    for name, version, scope in found:
        print(f"  {name:<64} {version:<24} {scope}")

    return 0


def command_packages(arguments):
    if MAVEN:
        if arguments.missing:
            refuse("Maven resolves what the libraries need; --missing is for a lib folder")

        return command_maven_updates() if arguments.outdated else command_maven_packages()

    if arguments.outdated:
        refuse("a .jar in a folder does not say where it came from; --outdated is for Maven projects")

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
    if MAVEN:
        print(maven("--version").stdout.strip())

        return 0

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

    jar = subparsers.add_parser("jar", help="A runnable jar with the libraries beside it")
    jar.add_argument("--main", metavar="CLASS", help="Another class than [java] main_class; it names the jar")
    jar.set_defaults(handler=command_jar)

    packages = subparsers.add_parser("packages", help="The libraries and their versions")
    packages.add_argument("--missing", action="store_true", help="Packages the libraries use that nothing provides")
    packages.add_argument("--outdated", action="store_true", help="Maven only: what has a newer release")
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

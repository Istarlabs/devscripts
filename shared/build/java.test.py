#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks how java.py reads javac and jdeps, and builds a small project with the real JDK when there is one:

    python3 ~/dev/tools/devscripts/shared/build/java.test.py
"""

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKOUT = os.path.dirname(os.path.dirname(HERE))
PATHS = [CHECKOUT, *(entry.path for entry in os.scandir(os.path.dirname(HERE)) if entry.is_dir())]

# Importing the module looks up its project; this checkout carries its own Scripts/project.toml.
os.environ.setdefault("DEVSCRIPTS_PROJECT", CHECKOUT)
sys.path[:0] = PATHS

spec = importlib.util.spec_from_file_location("java_script", os.path.join(HERE, "java.py"))
java = importlib.util.module_from_spec(spec)
spec.loader.exec_module(java)

# The source line and the caret below a finding are not findings, a repeated one counts once, and a warning
# about the whole build has no position.
errors, warnings = java.diagnostics("""src/a/Main.java:53: warning: [rawtypes] found raw type: JComboBox
\tJComboBox comboBox = new JComboBox();
\t^
  missing type arguments for generic class JComboBox<E>
src/a/Main.java:53: warning: [rawtypes] found raw type: JComboBox
warning: [options] source value 8 is obsolete and will be removed in a future release
src/a/Main.java:86: error: incompatible types: String cannot be converted to int
src/a/Main.java:90: error: cannot find symbol
	foo(new Bar());
	        ^
  symbol:   class Bar
  location: class Main
Note: src/a/Main.java uses unchecked or unsafe operations.
1 error
2 warnings
""")
main_file = os.path.join(java.REPO, "src/a/Main.java")
assert errors == [(main_file, 86, "", "incompatible types: String cannot be converted to int"),
                  (main_file, 90, "", "cannot find symbol: class Bar")], errors
assert warnings == [("", 0, "options", "source value 8 is obsolete and will be removed in a future release"),
                    (main_file, 53, "rawtypes", "found raw type: JComboBox")], warnings

# Maven names the column too, and repeats every error in its summary.
errors, warnings = java.diagnostics("""[WARNING] /p/A.java:[3,8] [deprecation] stop() in Thread has been deprecated
[WARNING] bootstrap class path not set in conjunction with -source 1.6
[ERROR] /p/A.java:[40,42] constant string too long
[ERROR] /p/A.java:[41,2] cannot find symbol
[ERROR]   symbol:   class Bar
[ERROR] Failed to execute goal org.apache.maven.plugins:maven-compiler-plugin:3.15.0:compile
[ERROR] /p/A.java:[40,42] constant string too long
""")
assert errors == [("/p/A.java", 40, "", "constant string too long"),
                  ("/p/A.java", 41, "", "cannot find symbol: class Bar")], errors
assert warnings == [("/p/A.java", 3, "deprecation", "stop() in Thread has been deprecated")], warnings

library = java.MAVEN_LIBRARY.match("[INFO]    org.primefaces:primefaces:jar:4.0:compile -- module primefaces")
assert library.groups() == ("org.primefaces:primefaces", "4.0", "compile"), library

update = java.MAVEN_UPDATE.match("[INFO]   ch.qos.logback:logback-classic ......................... 1.5.0 -> 1.6.10")
assert update.groups() == ("ch.qos.logback:logback-classic", "1.5.0 -> 1.6.10"), update

assert java.HAS_MAIN.search("public static void main(String[] args)") and java.HAS_MAIN.search("void main() {")

assert java.class_name("// x\npackage a.b;\nclass CTest {}", "CTest") == "a.b.CTest"
assert java.class_name("class CTest {}", "CTest") == "CTest"

# No manifest line may be longer than 72 bytes, and joining the continuations gives the value back.
text = java.manifest("com.example.Main", [f"library-number-{number}.jar" for number in range(20)])
assert all(len(line.encode()) <= 72 for line in text.splitlines()), text
assert text.replace("\n ", "").splitlines()[1].split()[-1] == "lib/library-number-19.jar", text

missing = java.missing_packages("""jaxb-impl.jar -> not found
   com.sun.A                    -> javax.activation.DataSource            not found
   com.sun.B                    -> javax.activation.DataHandler           not found
logback.jar -> not found
   ch.qos.C                     -> javax.activation.DataSource            not found
""")
assert missing == {"javax.activation": {"jaxb-impl.jar": 2, "logback.jar": 1}}, missing

FILES = {
    "Scripts/project.toml": 'name = "demo"\n[java]\nmain_class = "app.Main"\nlibraries = ["my libs"]\n',
    "src/app/Main.java": """package app;
public class Main {
    public static String text() throws Exception {
        try (var in = Main.class.getResourceAsStream("/greeting.txt")) { return new String(in.readAllBytes()); }
    }
    public static void main(String[] args) throws Exception {
        System.out.println(text() + lib.Helper.name() + String.join(",", args));
    }
}
""",
    "src/greeting.txt": "hello ",
    "test/app/MainTest.java": """package app;
public class MainTest {
    public static void main(String[] args) throws Exception { assert Main.text().equals("hello ") : Main.text(); }
}
""",
}


def build_a_project(root):
    """A folder with a space, a library, a resource, a test, and a run from the finished jar."""
    for name, content in FILES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content, encoding="utf-8")

    helper = root / "helper" / "lib" / "Helper.java"
    helper.parent.mkdir(parents=True)
    helper.write_text('package lib; public class Helper { public static String name() { return "world "; } }')
    (root / "my libs").mkdir()
    subprocess.run(["javac", "-d", root / "helper", helper], check=True, capture_output=True)
    subprocess.run(["jar", "--create", "--file", root / "my libs" / "helper.jar", "-C", root / "helper", "lib/Helper.class"],
                   check=True, capture_output=True)

    def script(*arguments):
        completed = subprocess.run([sys.executable, os.path.join(HERE, "java.py"), *arguments], cwd=root, text=True,
                                   env={**os.environ, "DEVSCRIPTS_PROJECT": str(root), "PYTHONPATH": os.pathsep.join(PATHS)},
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return completed.returncode, completed.stdout

    code, output = script("verify")
    assert code == 0 and "1 passed, 0 failed" in output, output

    config = root / "Scripts" / "project.toml"
    config.write_text(FILES["Scripts/project.toml"] + "[spdx]\nholder = \"me\"\n", encoding="utf-8")
    code, output = script("verify")
    assert code == 0 and "not a git repository" in output, output
    subprocess.run(["git", "init", "-q", root], check=True)
    code, output = script("verify")
    assert code == 1 and "src/app/Main.java" in output.partition("Checking SPDX")[2], output
    config.write_text(FILES["Scripts/project.toml"], encoding="utf-8")

    code, output = script("run", "--", "a", "--b")
    assert code == 0 and "hello world a,--b" in output, output

    # The server is there while the program runs and gone afterwards; one that listens already is left alone.
    with socket.socket() as free:
        free.bind(("localhost", 0))
        port = free.getsockname()[1]
    command = [sys.executable, "-m", "http.server", str(port)]
    with_server = FILES["Scripts/project.toml"] + f"server = {json.dumps(command)}\nserver_port = {port}\n"
    config.write_text(with_server, encoding="utf-8")
    code, output = script("run", "--", "a")
    assert code == 0 and "Starting the server" in output and "hello world a" in output, output
    assert not java.is_listening(port)
    running = subprocess.Popen(command, cwd=root / "src", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while not java.is_listening(port):
            assert running.poll() is None
        code, output = script("run", "--", "a")
        assert code == 0 and "Starting the server" not in output and java.is_listening(port), output
    finally:
        running.terminate()
        running.wait()
    config.write_text(with_server.replace("http.server", "no.such.server"), encoding="utf-8")
    code, output = script("run")
    assert code == 2 and "did not open port" in output and "no.such" in output and "hello" not in output, output
    config.write_text(FILES["Scripts/project.toml"], encoding="utf-8")

    code, output = script("jar")
    assert code == 0, output
    started = subprocess.run(["java", "-jar", root / "build" / "dist" / "demo.jar", "x"], cwd="/", capture_output=True, text=True)
    assert started.stdout.strip() == "hello world x", started

    # A class whose source is gone must not keep the build green.
    (root / "src" / "app" / "Gone.java").write_text("package app; class Gone {}", encoding="utf-8")
    assert script("verify", "--quick")[0] == 0 and (root / "build/classes/app/Gone.class").is_file()
    (root / "src" / "app" / "Gone.java").unlink()
    assert script("verify", "--quick")[0] == 0 and not (root / "build/classes/app/Gone.class").exists()

    (root / "src" / "greeting.txt").write_text("bye ", encoding="utf-8")
    code, output = script("verify")
    assert code == 1 and "app.MainTest: FAILED" in output and "AssertionError: bye" in output, output

    assert script("test", "NoSuchName")[0] == 1

    (root / "src" / "app" / "Broken.java").write_text("package app; class Broken { int x = ; }", encoding="utf-8")
    code, output = script("verify")
    assert code == 1 and "src/app/Broken.java:1" in output and "BUILD FAILED" in output, output

    # The cause is named, not only the hundred places it shows up in.
    (root / "src" / "app" / "Broken.java").write_text(
        "package app; import javax.xml.bind.JAXBContext; class Broken { JAXBContext context; }", encoding="utf-8")
    code, output = script("verify")
    assert code == 1 and "left the JDK" in output and "cannot find symbol: class JAXBContext" in output, output

    (root / "src" / "app" / "Broken.java").write_text("\ufeffpackage app; class Broken { }", encoding="utf-8")
    code, output = script("verify")
    assert code == 1 and "byte order mark" in output, output
    (root / "src" / "app" / "Broken.java").unlink()

    # Sources from an old Windows: refused as UTF-8, read with the encoding they have.
    (root / "src" / "app" / "Broken.java").write_bytes('package app; class Broken { String s = "Größe"; }'.encode("cp1252"))
    code, output = script("verify", "--quick")
    assert code == 1 and "unmappable character" in output, output
    config.write_text(FILES["Scripts/project.toml"] + 'encoding = "windows-1252"\n', encoding="utf-8")
    assert script("verify", "--quick")[0] == 0
    config.write_text(FILES["Scripts/project.toml"], encoding="utf-8")
    (root / "src" / "app" / "Broken.java").unlink()

    # A second program gets its own jar, and the first one stays.
    code, output = script("jar", "--main", "app.Other")
    assert code == 0 and {path.name for path in (root / "build/dist").glob("*.jar")} == {"demo.jar", "Other.jar"}, output

    (root / "build.gradle").write_text("", encoding="utf-8")
    code, output = script("verify")
    assert code == 2 and "Gradle" in output, output

    assert script("packages", "--outdated")[0] == 2
    # The wrapper of the project comes before an installed Maven.
    (root / "mvnw").write_text("#!/bin/sh\necho Maven of the project\n", encoding="utf-8")
    (root / "mvnw").chmod(0o755)
    (root / "pom.xml").write_text("<project/>", encoding="utf-8")
    code, output = script("toolchain")
    assert code == 0 and "Maven of the project" in output, output
    (root / "pom.xml").write_text("<project/>", encoding="utf-8")
    code, output = script("packages", "--missing")
    assert code == 2 and "Maven" in output, output

    # A web application has no main class; Maven starts it.
    config.write_text(FILES["Scripts/project.toml"] + 'run_goals = ["package", "app:run"]\n', encoding="utf-8")
    (root / "mvnw").write_text('#!/bin/sh\necho "goals: $*"\n', encoding="utf-8")
    code, output = script("run", "--", "-Dport=1")
    assert code == 0 and output.rstrip().endswith("package app:run -Dport=1"), output
    config.write_text(FILES["Scripts/project.toml"], encoding="utf-8")

    # Maven's clean takes the whole folder along, and still the jar of the first program stays.
    (root / "mvnw").write_text('#!/bin/sh\ncase "$*" in *clean*) rm -rf target; mkdir -p target/classes;; esac\n',
                               encoding="utf-8")
    for main in ("app.Main", "app.Other"):
        code, output = script("jar", "--main", main)
        assert code == 0, output
    assert {path.name for path in (root / "target/dist").glob("*.jar")} == {"Main.jar", "Other.jar"}, output


if shutil.which("javac"):
    with tempfile.TemporaryDirectory(prefix="java test ") as folder:
        build_a_project(Path(folder))
else:
    print("no javac here - the project build was not checked")

lines, left_over = java.split_jvm_args(["--enable-native-access=ALL-UNNAMED", "--add-opens=java.base/java.lang=ALL-UNNAMED", "-Xmx1g"])
assert lines == ["Enable-Native-Access: ALL-UNNAMED", "Add-Opens: java.base/java.lang"], lines
assert left_over == ["-Xmx1g"], left_over

print("ok")

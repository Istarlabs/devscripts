# Shared guidelines: Java

## Standards

- `python3 Scripts/java.py verify` is the gate, and it runs before every commit; it separates the warnings on
  the lines this branch changed from the ones that were already there. With a `pom.xml` it runs Maven;
  without one it expects sources in `src/`, tests in `test/` and libraries as `.jar` files in `lib/`.
- **Decision logic is a class of its own that knows nothing about the framework around it** (an agent
  platform, a window, a socket), so a test can drive it without starting one.
- Without Maven, a test is a class `SomethingTest` with a `main` method that throws when a check fails.
- An image or another large file is a resource next to the classes, never a string constant: javac allows
  65535 bytes in one.
- A value type is a `record`. A mutable object is never a key in a map or an element of a set.
- Anything from outside (a message, a file, a library's answer) may be `null` or malformed: checked where it
  comes in, and logged with what it was.
- Logging goes through SLF4J with `{}` placeholders, never `printStackTrace()`.
- A library is added when it replaces real work. Without Maven it is a `.jar` that someone has to update by hand,
  with its version in the file name; with Maven, `packages --outdated` lists what is behind.

## Scripts

| Task | Command |
| --- | --- |
| Clean build, tests, licence lines | `python3 Scripts/java.py verify` |
| Warnings by lint, or every hit of one lint | `python3 Scripts/java.py warnings [--code rawtypes]` |
| Tests, with their output | `python3 Scripts/java.py test [NAME] [--details]` |
| Run it, with the `[java] server` it talks to | `python3 Scripts/java.py run -- ARGS` |
| A runnable jar | `python3 Scripts/java.py jar [--main CLASS]` |
| Libraries and versions; newer releases (Maven) | `python3 Scripts/java.py packages [--outdated]` |
| What the jars in `lib/` need and nobody has | `python3 Scripts/java.py packages --missing` |
| JDK | `python3 Scripts/java.py toolchain` |

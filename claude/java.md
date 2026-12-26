# Shared guidelines: Java

## Standards

- A project without a build tool: sources in `src/`, tests in `test/`, libraries as `.jar` files in `lib/`.
  `python3 Scripts/java.py verify` is the gate, and it runs before every commit; it separates the warnings on
  the lines this branch changed from the ones that were already there. Maven and Gradle projects are refused.
- **Decision logic is a class of its own that knows nothing about the framework around it** (an agent
  platform, a window, a socket), so a test can drive it without starting one.
- A test is a class `SomethingTest` with a `main` method that throws when a check fails.
- A value type is a `record`. A mutable object is never a key in a map or an element of a set.
- Anything from outside (a message, a file, a library's answer) may be `null` or malformed: checked where it
  comes in, and logged with what it was.
- Logging goes through SLF4J with `{}` placeholders, never `printStackTrace()`.
- A library is a `.jar` that someone has to update by hand: added when it replaces real work, with its version
  in the file name.

## Scripts

| Task | Command |
| --- | --- |
| Clean build, tests, licence lines | `python3 Scripts/java.py verify` |
| Warnings by lint, or every hit of one lint | `python3 Scripts/java.py warnings [--code rawtypes]` |
| Tests, with their output | `python3 Scripts/java.py test [NAME] [--details]` |
| Run it | `python3 Scripts/java.py run -- ARGS` |
| A runnable jar | `python3 Scripts/java.py jar` |
| Libraries and versions, or what they need and nobody has | `python3 Scripts/java.py packages [--missing]` |
| JDK | `python3 Scripts/java.py toolchain` |

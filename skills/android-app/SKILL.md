---
name: android-app
description: >
  How an Android app is built, tried in the emulator, compared with its drawing and published to an F-Droid repository with the shared
  scripts (`dotnet.py android`, `godot.py publish`, `cpp.py android`, `emulator.py`, `logs.py --android`). Use before changing or
  reviewing an Android or MAUI app, when starting or operating the emulator, taking screenshots, testing against a local API, reading a
  crash, releasing or publishing an APK, or when an update does not arrive on the phone. Holds the .NET MAUI traps that the build does
  not report.
---

# Android apps: try, check, publish

Everything goes through the scripts; a missing step is added there, not typed as an `adb` chain. `--help` lists the commands.

| Task | Command |
| --- | --- |
| Debug APK (MAUI) | `python3 Scripts/dotnet.py android build` |
| APK for the emulator (Kirigami) | `python3 Scripts/cpp.py android build --emulator` |
| Start, install, operate, photograph | `python3 Scripts/emulator.py ...` |
| The app's log, its last crash | `python3 Scripts/logs.py --android [--crash]` |
| XAML keys nobody defines | `python3 .claude/skills/android-app/check_xaml_keys.py <MAUI project>` |
| Publish a release | `python3 Scripts/dotnet.py android publish [--dry-run]` |

Settings are in `Scripts/project.toml`: `[android]`, `[android.emulator]`, `[android.signing]`, `[android.publish.NAME]`.

**Designing or changing a page of a MAUI app: read [references/maui-style.md](references/maui-style.md) first** - sizes, colour names,
page structure and states that all our apps share. **Of a Kirigami app: `~/dev/tools/devscripts/claude/kde-android-style.md`.**

## The loop

1. Change the code, then `check_xaml_keys.py`: a missing `StaticResource` builds and crashes when the page opens.
2. `dotnet.py android build`. **Stop when it fails** - the old APK is still there and would be installed and tested instead.
3. `emulator.py stop`, `start --discard`, `install --fresh --grant`.
4. One `emulator.py do "..." "..."` for the whole walk, with a `shot` at each state worth seeing.
5. `emulator.py sheet OUT.png A.png B.png ...` and **look at it**. A step that worked says nothing about how the page looks.
6. Compare with the drawing, if there is one: correct the app, or the drawing where the app is right. Neither may drift silently.

Keep steps 2 and 3 in a small script while working; they repeat dozens of times.

### Emulator

- **Never software rendering.** `start` uses the graphics card and refuses otherwise.
- **`--discard` unless the emulator belongs to this app alone.** It leaves no trace in an AVD that holds another app's data. It also cures
  a full disk: each install leaves over 100 MB behind and Android keeps 500 MB in reserve, so restart before each install.
- Stop only the emulator you started, and stop it when done.
- `tap`, `type` and `wait` look for a text for 10 seconds; no `sleep`. When one fails, the message lists what *is* on screen.
- `type --into X` matches a part of the label. A field with content is named "Label, value", so `--into 'Price, 7,25'` is exact.
- Do not press Enter after typing an unusual word: the keyboard corrects typed hardware input ("youchien" became "you given").
- Secrets go in with `type --file F`, never on the command line.

### Against a local API

- The emulator reaches this machine at `10.0.2.2`. Point the **Debug** settings there while testing, and **back before every commit**;
  cleartext HTTP needs the app's network security configuration to allow that address.
- Start the API in the background against the **test** database, never production. After a change to it: stop, build, start.
- Create a token of its own for the test and delete it afterwards, with every file that held it.
- Real data finds what invented data does not (closed orders with volumes that were sold, hyphens in every ISBN). Use a copy of it.

### What to try on each page

- Data, empty, loading, failure without data, failure beside data that is still there.
- `set network off`: does a failed save say so, keep the input, and does "Try again" repeat **the save**?
- `set font 1.5`: nothing cut off. A fixed `HeightRequest` around text is the usual cause; use `MinimumHeightRequest`.
- Keyboard open: is the button to save still in reach?
- The arrow and the system's back gesture: same result, and unsaved input is asked about.
- Leave the page and return: input, ticks and scroll position.
- Undo, and what it undoes elsewhere (an order it had closed).

## Kirigami traps

- **The emulator needs its own build.** It is x86_64, our `.apk` is arm64, and the translation layer in between has no Vulkan: the
  normal `.apk` dies at start (`Failed to create Vulkan instance: -3`). `cpp.py android build --emulator` configures with
  `ANDROID_EMULATOR=ON`, for which the app selects OpenGL. A phone has Vulkan, so this never leaves the machine. Rendering
  itself is therefore only tested on a phone.
- **An icon that is not packed is an empty gap, without a message.** Every name in the QML, and every one KDE's own parts draw, stands
  in `kirigami_package_breeze_icons`. Look for empty buttons and indented rows.
- `set theme` and `set font` while the app runs: neither reaches it today. Restart with `do "close" "open"` for the theme; the
  phone's font size is not followed at all unless the app does it itself.
- `input swipe` is not a finger. What a gesture does not do in the emulator is checked on a phone before it is called broken.
- A Kirigami app is in front seconds before it has drawn anything (3 to 6 s in the emulator): `wait` for a text of the page before a
  tap or a `shot`. And check that it still is in front before a tap by position: after Back that is the home screen.
- `screen` reads names only from what QML gives an `Accessible.name`; a field without one is tapped with `--at X,Y`.

## .NET MAUI traps

None of these is reported by the build.

- **`RefreshView` runs its `Command` when `IsRefreshing` turns true**, by code as well. Bind it to "loading", never to a general "busy":
  otherwise each save also reloads the page, and a failed reload replaces the failure to save.
- **An `AsyncRelayCommand` is disabled while it runs.** Do not await a notice's display time in it. Where quick taps must all count, set
  `AllowConcurrentExecutions = true`.
- **Soft input mode:** MAUI sets it at runtime, so the attribute on the `Activity` has no effect. Use
  `Application.Current.On<Android>().UseWindowSoftInputModeAdjust(...)`: `Resize` on forms, `Pan` elsewhere, where the tab bar would
  climb above the keyboard. With `Resize` the page also needs `SafeAreaEdges="All"`.
- **`DisplayAlert` answers `false` when dismissed by the back gesture**, so `false` has to be the harmless choice.
- `Shell.ForegroundColor` colours the back arrow, not a text `ToolbarItem`.
- A tab's counter is `BaseShellItem.BadgeText` with `BadgeColor` and `BadgeTextColor` (MAUI 11); `null` hides it.
- A colour and a style must not share a key.
- `Stroke` takes a brush, not a colour resource.
- Community Toolkit `Popup` treats a margin of 0 on every side and `Fill` as "not set". A sheet across the full width at the bottom:
  `WidthRequest="4000"`, `VerticalOptions="End"`, `Margin="0,1,0,0"`.
- A change of font size rebuilds the window: what must survive belongs in a singleton, not in the page.
- An element that takes taps through a gesture gets a `SemanticProperties.Description` that includes its state ("selected").
- A linked Release build keeps only what it sees used: JSON through a source-generated context, every payload type listed in it.

## Publishing to F-Droid

**Only when the user asks for it.** Phones offer the new version from then on, and a published version is not taken back.

1. **What the app talks to goes first.** If it calls a new or changed API, deploy that and check that the *installed* version still works
   with it. Phones update late.
2. Merge, and be on the clean main branch: `versionCode` comes from the git height, so an uncommitted build has the code of the last release.
3. The settings point to the real server, not to the emulator's address.
4. `dotnet.py android publish --dry-run`: builds the release and names the signer and the file `{application id}_{versionCode}.apk`.
   The code must be **higher** than the published one. The signer must be the app's own key; a debug signature is refused.
5. Try the **release** APK once in the emulator. Linking and signing differ from Debug.
6. `dotnet.py android publish`. It copies the APK to `incoming/` on the server and runs `publish.sh` there, which updates and signs the
   index. The repository key never leaves the server.
7. Look at the repository's page: new version, today's date. On the phone, refresh F-Droid, update, open the app.

A **new app** needs `[android.signing]` with a key of its own, `[android.publish.NAME]` with `type = "fdroid"` and
`repository = "host:path"`, and a `versionCode` from the git height (no `android:versionCode` in the manifest: it wins over the property).
The first publish creates a metadata skeleton on the server, where name and summary are filled in. **Back up the key**: without it every
phone has to uninstall the app, and its data, to take another update.

| What goes wrong | Why |
| --- | --- |
| F-Droid offers no update | the `versionCode` did not rise: published before the commit, or fixed in the manifest |
| "App not installed" on the phone | another signature, mostly a Debug APK installed by hand: uninstall it first |
| The repository cannot be reached, a browser can | Android 17: grant F-Droid the local network permission |
| `entry.jar` answers 403 | SELinux label from the container; `publish.sh` sets it, so run that and not `fdroid update` by hand |

## Before calling it done

- The pages were seen in the emulator, including failure, empty and font 1.5, and compared with the drawing.
- Debug settings point back to where they belong, the test token is deleted, emulator and local API are stopped.
- The pull request names what has to be deployed before the app.

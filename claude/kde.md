# Shared guidelines: Qt and KDE (Kirigami)

`~/dev/istarlabs/kde/istar-wheelstar` is the project to model a new program on: its CMake layout, its
`main.cpp`, how it registers QML types. Look there before inventing a structure.

**Designing or changing a window: read `~/dev/tools/devscripts/claude/kde-style.md` first** - spacing, colours, structure, states,
shortcuts and words that all our apps share. For a page on a phone read
`~/dev/tools/devscripts/claude/kde-android-style.md` as well: what differs there.

## Use what KDE already has

Reach for the KDE or Qt building block before drawing or writing one. `python3 Scripts/cpp.py kde`
lists the KDE libraries on this machine and which of them the project uses.

| For | Use |
| --- | --- |
| Pages, cards, actions, placeholders | Kirigami (`org.kde.kirigami`) |
| The About page | `FormCard.AboutPage` from Kirigami Addons, fed by `KAboutData` |
| Charts | KQuickCharts (`org.kde.quickcharts`), not a hand-drawn `Canvas` or `Shape` |
| Notifications | `KNotification::event` with a `<program>.notifyrc` named after the application |
| Crashes | `KCrash::initialize()`, with a bug address that is not bugs.kde.org |
| Settings | KConfig (`.kcfg`), and `KConfig.WindowStateSaver` for the window |
| Text the user reads | `i18n()`, English as the argument, German in `po/de` |
| Style, Vulkan, About data, raising the window, the bar on the task, the version and ECM set-up | [istar-common](https://github.com/Istarlabs/istar-common)'s `Istar::Kirigami` and `cmake/IstarProject.cmake` |
| What two of our apps would both write | istar-common, once, as Istarnova is for .NET: small, self-contained, with a test. Its QML parts (search field, question, readable text colour) are planned in Istarlabs/istar-common#10 |

A QML module that is only loaded at run time still gets its `find_package(... REQUIRED)`: a build that
cannot find it would produce a program whose window fails.

## Standards

- ECM with `KDEInstallDirs`, `KDECMakeSettings`, `KDECompilerSettings`; the C++ standard is set after
  `KDECompilerSettings`, which pins it otherwise. No `KDEClangFormat`: it overwrites `.clang-format`.
- QML types are registered with `QML_ELEMENT` through `qt_add_qml_module`; no context properties. The
  folder of a registered class's header is an include directory.
- **Qt Quick renders through Vulkan**, selected in `main()` before the window loads with istar-common's
  `Istar::Kirigami::preferVulkan()`. No `QVulkanInstance` probe around it; `QSG_RHI_BACKEND` still wins.
- **A model never holds the live values.** An array or list that is rebuilt with every update makes a
  `Repeater` or `ListView` destroy and recreate its delegates, which flickers and loses the scroll
  position. The model holds what is constant; the values reach the delegate through bindings, or the
  model is a `QAbstractListModel`.
- **Inside a `Repeater`'s delegate a bare `i18n()` is not found**: the model's data object becomes the
  delegate's context object and hides the `KLocalizedQmlContext` on the root context. A window with
  delegates declares `KI18n.KI18nContext { id: translations }` (`import org.kde.ki18n as KI18n`) and calls
  `translations.i18n(...)`; extraction still finds it.
- **No `Kirigami.FormLayout` inside a delegate**: it reads `FormData.label` while the delegate is still
  being built, before the file's names resolve, and the label stays empty. A `GridLayout` with its own
  `Label`s instead.
- A binding has to read the property it depends on: `controller.revision;` as a statement of its own is
  dropped by qmlcachegen, and the binding never updates again.
- The desktop file's `Exec` is the full installed path: a Plasma session started by systemd does not
  have `~/.local/bin` in its `PATH`. The same holds for a helper program the application starts.
- The icon is the program's own SVG under `hicolor/scalable/apps`, named like the desktop file.
- What the program shows as missing is "n/a", never a zero that looks measured.

## Checks

- `python3 Scripts/i18n.py update` after touching an `i18n()` text, `… status` for what is untranslated.
- **`python3 Scripts/cpp.py qmllint` after changing what C++ offers to QML** - a renamed property, method,
  signal or enum. The build cannot see a QML file that still uses the old name; the page only fails when
  it is opened, and then quietly. Unqualified access (`i18n()`) is left out unless `--all`.
- **QML errors go to the journal, not to stderr**: an off-screen run with an empty stderr proves nothing.
  `python3 ~/dev/tools/devscripts/system.py logs --process <binary> --since -1min` shows them.
- A window is checked by looking at it. An off-screen run (`QT_QPA_PLATFORM=offscreen`) proves that the
  QML loads, not that it looks right, and shader-based items such as KQuickCharts stay empty there.
- What was only compiled, such as a notification nobody triggered, is reported as not tested.

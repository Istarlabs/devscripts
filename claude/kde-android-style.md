# Style of our Kirigami apps on Android

What differs from `kde-style.md`; everything not named here (colour roles, questions, words, Undo instead of a question) holds unchanged.
Drawn in Penpot: file "Kirigami/QtQuickAndroid". When app and drawing differ, correct one of them. Building and trying it:
the `android-app` skill.

Sizes are device-independent pixels, which is what QML counts in on Android.

## Look

| What | Value |
| --- | --- |
| Anything that is tapped | at least 48 high **and** wide: `Layout.minimumHeight`, never a fixed height. Breeze draws buttons and fields 42, tool buttons 38 |
| Page margin, padding of a card, space between cards | 16; within a group 8 |
| Row | form 56, list with two lines of text 64 |
| Corner | `Kirigami.Units.cornerRadius` |
| Icon | 22, single-coloured. Packed with the app: a missing name is an empty gap without a message |
| Colours | Breeze Light and Dark, following the phone, also while the app runs |
| Text on `highlightColor` | none: 2.4:1. What is chosen is a tinted area with normal, bold text |

| Text | Size |
| --- | --- |
| Page title | 20 |
| Empty page, dialog title | 18, bold |
| Row, input, button | 16 |
| Secondary text, label above a field, section (bold) | 14 |
| Tab | 12, bold when active |

- **The base font is 16 times the phone's font size setting**, set once before the window loads. Qt takes neither by itself: it gave 19
  with a `smallFont` of 12, and ignored a setting of 1.5.
- The family is the phone's; never name one.

## Structure

- **Tab bar with three to five entries** (`Kirigami.NavigationTabBar`), the last is **More**: settings, about, what is needed rarely. From
  40 `gridUnit` of width (landscape, tablet) it is the sidebar with the same entries in the same order.
- **List**: a tap does the most frequent thing, and nothing final. Everything else is behind a "more" button in the row; a long press opens
  the same menu, from below: **one `BottomDrawer` that is kept**. A `ConvergentContextMenu` is destroyed on closing, and with a screen reader
  on, Qt 6.11 crashed in every second try. **No `SwipeListItem`**: its handle lies where Android reads "Back".
- "New" on a list is a `FloatingButton` at the bottom right, one per page, and not on the empty page, which has the button already. The list
  has enough margin at the end that it covers no row.
- **A form is a page, not a dialog**: Save at the top right, where it stays in reach with the keyboard open, no Cancel, no tab bar. The arrow
  and Back leave, and ask when something was changed.
- A page that shows one thing: the value large on top, the one main action across the full width below it, settings in a card.
- A form card gives every row an icon or none, otherwise the texts jump.
- Date and time are picked in the phone's own dialogs. Numbers get the number keyboard (`inputMethodHints`), Enter goes to the next field.
- There is no tooltip. A button without text is fine only for search, more and back, and still has its `Accessible.name`.

## Back

| Open | Back |
| --- | --- |
| Keyboard | closes only the keyboard |
| Menu, dialog, question | closes it and changes nothing |
| Search | empties and closes it |
| Form | back to the list; asks first when changed: Save, Discard, Cancel |
| Page below another | one up, the list stands where it was |
| Another tab | the first tab |
| First tab | leaves the app; what runs, goes on |

For an app with `targetSdk` 36 the manifest needs `android:enableOnBackInvokedCallback="false"`: without it Back closes the app from
everywhere, an open dialog included. With it dialog, menu and layer close by themselves; **the drawer and the last two lines of the table
are the app's own work** (Qt 6.11, KF 6.32). Take the key on the page stack, `pageStack.Keys.onShortcutOverride` and `onBackPressed`, as
istar-countdown's `Main.qml` does. A `Shortcut` does not work: Kirigami 6.32 has one for Back that is always on, and of two neither is
activated. Leaving is `moveTaskToBack()`; `Qt.quit()` ends what runs.

**The outer 24 at the left and right belong to Back**: nothing there has to be dragged. No gesture is the only way to anything.

## States that only a phone has

| State | Shown as |
| --- | --- |
| Permission missing | asked for with the action that needs it, not at the first start. Refused: the app goes on, an `InlineMessage` says what is missing, with "Allow" |
| Ended by Android | tab, running timer and typed text are back at the next start |
| Due while the app is closed | a notification through Android's alarm (istar-countdown's `CountdownAlarm.java`); a Qt timer sleeps with the app |
| Not visible | draws and measures nothing |

A message or button sits below its text, not beside it. A passive notification stands above the tab bar.

## Checks

- Back in every place of the table, with the keyboard and with a dialog open.
- Light, dark, and the change while the app runs. Font size 1.5: nothing cut off.
- Keyboard open: the field and Save are visible. `windowSoftInputMode="adjustResize"` makes the page smaller, but a dialog still
  slides under the keyboard.
- Everything works without a swipe and without a long press. No empty button.
- TalkBack once through the page. Once on a real phone: the emulator has no Vulkan for our `.apk`.

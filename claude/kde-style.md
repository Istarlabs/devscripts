# Style of our Kirigami apps

Shape, spacing, states, words and shortcuts are the same in all of them. The **colours and the font belong to the desktop**, not to
the app. Drawn in Penpot: file "Kirigami/QtQuick-Styleguide". When app and drawing differ, correct one of them.

An existing app moves to this when a window is touched anyway; a new one starts with it. What two apps would both write goes into
istar-common once (see `kde.md`), not into each of them.

## Look

| What | Value |
| --- | --- |
| Sizes and spacing | `Kirigami.Units`, never pixels: `largeSpacing` between cards and at the edge, `smallSpacing` within a group |
| Row | dense table 24, `ItemDelegate` 36 |
| Form | `FormCard`, at most 30 `gridUnit` wide |
| Sidebar | closes below 40 `gridUnit` (`wideScreen`) |
| Font | never a family or a `pixelSize`; widths are not counted for Noto Sans, another distribution or user has another one |
| Text sizes | `Heading` level 1 page, 2 dialog, 4 card; bold for a section or the main value; `smallFont` only for what nobody has to read |
| Numbers that change or stand in a column | `font.features: { "tnum": 1 }`, right-aligned, unit in the column header |

### Colours

- Only `Kirigami.Theme` roles. The one exception is a measured quantity (GPU, VRAM, temperature, power): the same fixed colour in every
  window, with its name and value beside it.
- **Secondary text is `textColor` at an opacity of 0.7**, not less (5.3:1 on Breeze Light; 0.6 is about 4:1).
- **`disabledTextColor` is for what is disabled only**: 3.6:1 on Breeze Light.
- **`positive`, `neutral`, `negative` and `linkColor` are too weak as text on a light scheme** (2.4 to 3.7:1). As text they are mixed
  with black or white until they reach 4.5:1; as an icon, border or bar they stay as they are.
- A line in a chart has 3:1. Colour is never the only signal.
- Look at every window in Breeze Light, Breeze Dark and the user's own scheme.

## Structure

- **Watching**: overview on top, then search, then the table, and below it what is selected with its actions. The age of the values is
  shown. The table gets all the space that is left.
- **Setting up**: sidebar and forms, one topic per card. Two or three views of one thing are tabs, four or more areas a sidebar.
- **List**: a click does the most frequent thing. The other actions appear on hover *and* keyboard focus, and in the context menu.
- When it gets narrow, columns go by rank and the name never does; a card loses details first, then charts; actions move to the menu.
- Page actions are on the right of the header, the most important first. The main action comes first instead of looking different:
  `highlighted` is drawn by the KDE style like the keyboard focus.
- A label stands above its field and stays. The error stands right below the field and says what helps. Optional fields are marked,
  not required ones.
- A switch acts at once; a check box belongs to a form with Save.
- `FormButtonDelegate` always draws an arrow. It stands only where a page or dialog opens, otherwise `trailingLogo.visible: false`.
  "…" at the end of a text means the same: something follows.
- A button without visible text keeps its `text` (the screen reader reads it) and has a tooltip. A chart, a drawing and a row built by
  hand need `Accessible.name`.
- Remembered: window size, tab, filter, sort order.

## States

| State | Shown as |
| --- | --- |
| Loading | nothing up to a second, then a sentence on what is awaited; a percentage only when it is measured |
| Empty | what belongs here, and the first step as a button |
| Nothing found | names the search or filter, with a button that lifts it |
| Something hidden | a filter the user did not set is always named, with its count |
| Value missing | "n/a" with the reason in the tooltip, never 0; a measured zero is dimmed |
| Failed, nothing to show | what happened, what helps now, try again; technical detail in the log or behind "Details" |
| Failed, older data there | `InlineMessage` that stays, the data with its age |
| Not possible | the control says why, before a click |
| Done and reversible | do it at once, `showPassiveNotification` with Undo for eight seconds, instead of a question beforehand |
| Final | question, see below |
| Partly worked | `InlineMessage` with what did not work and why; never reported as a success |
| Unsaved on closing | Save, Discard, Cancel; Escape means Cancel |

A failure is never a passive notification: it disappears unread.

**A question comes only before something final.** The title names the thing, the text the consequence, the button the verb, never "Yes"
or "OK". KDE's order: the verb left, Cancel right. Both are `customFooterActions` for that: an action of one's own next to
`standardButtons: Cancel` turns the order around. Enter does not trigger the verb; the focus is on Cancel.

## Keys

| Key | Does |
| --- | --- |
| Ctrl+F | search (`StandardKey.Find`); Escape empties it first, then closes the dialog |
| F5 | refresh |
| Ctrl+N, Ctrl+S, Ctrl+Z | new, save, undo |
| Delete, F2, Enter | delete or quit (with a way back), rename, open the row or confirm |
| Menu, Shift+F10 | context menu of the row |
| Ctrl+P | pause, where values run |

The shortcut is shown in the tooltip or menu. After a dialog the focus returns to where it was.

## Words

| English | German | Means |
| --- | --- | --- |
| Delete | Löschen | it is gone |
| Remove | Entfernen | from this list only, the thing itself stays |
| Quit, Force Quit | Beenden, Beenden erzwingen | asks the program to close; at once, without saving |
| Cancel | Abbrechen | leaves an input, changes nothing |
| Close | Schließen | closes what only shows something |
| Save | Speichern | for what was typed; switches act at once |
| Refresh, Try Again | Aktualisieren, Erneut versuchen | reads again; the same after a failure |
| Undo | Rückgängig | brings the last thing back |

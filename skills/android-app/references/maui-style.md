# Style of our MAUI apps

An app keeps its **own colours, logo and words**. Shape, spacing, sizes, states and behaviour are the same in all of them.
Drawn in Penpot: project "Istarlabs-Androidapps", file "Styleguide". When app and drawing differ, correct one of them.

An existing app moves to this when a page is touched anyway; a new one starts with it.

## Look

| What | Value |
| --- | --- |
| Page margin, padding of a card | 16 |
| Corner | field and undo bar 8, card and notice 12, button 24 (a pill) |
| Anything that is tapped | at least 48 high: `MinimumHeightRequest`, never `HeightRequest` around text |
| Card | filled with `Surface`, no border. A border belongs to fields and buttons only, which tells them apart |
| Icon | 24 x 24, stroke 1.8, round caps and joins, a `Path`, hidden from the screen reader |
| Active tab | pill behind the icon, colour and semibold label: colour is never the only signal |
| Strip behind the clock | colour of the page |
| Font | the system's; nothing to ship |

| Text | Size | Weight |
| --- | --- | --- |
| Page title | 21 | semibold |
| Title of an empty or failed page | 18 | semibold |
| Row or card title | 16 | semibold |
| Button | 15 | semibold |
| Section title, in `Muted` | 14 | semibold |
| Text and input | 14 | regular |
| Secondary text, in `Muted` | 13 | regular |
| Tab, badge | 12 | regular, semibold when active |

### Colours

Named by meaning, never by hue. The app supplies the values, for a light and a dark theme or for one of them.

| Name | For |
| --- | --- |
| `Page`, `Surface` | the page; cards and the tab bar |
| `PageText`, `Muted` | text; secondary text and icons |
| `Line`, `Outline` | dividers; the border of a field or button |
| `Primary` | the filled button, with white text |
| `Accent` | text that can be tapped |
| `Error` | a failure, at the field and on the page |
| `Active`, `ActiveText` | what is chosen |
| `Positive` | done, connected |
| `Notice`, `NoticeText` | a notice above the data |

- Text has a contrast of at least 4.5:1 to its ground, the border of a field 3:1. Calculate it, do not guess.
- `Error` is a name of its own even where it equals `Accent`: in a blue app an error in `Accent` looks like a selected field.
- The selected field has a border of 2 in `PageText`, so that it differs from an error in every palette.
- A colour used by a `Stroke` also exists as a brush.

## Structure

- Tab bar with three to five entries. The last is **More**: settings, about, and what is needed rarely.
- A menu row has an icon, a title and one line of explanation. The arrow stands only where a page opens, not where a tap acts at once.
- At most one filled button per page; the others are outlined or text only.
- **A form saves in the title bar, top right**, where it is in reach with the keyboard open. There is no Cancel button: the arrow and
  the back gesture leave, and ask when something was changed. The tab bar is hidden.
- Labels stand above the fields and stay there. The error stands below its field, with an icon and an example.
- Settings take effect at once, except where text is typed.
- About names version and commit, licence and source.

## States

| State | Shown as |
| --- | --- |
| Loading | the pull-to-refresh indicator; data that is there stays |
| Empty | icon, title, one sentence on what belongs here, the action that helps |
| Failed, nothing to show | full page: what happened, what to do, try again, details |
| Failed, older data there | notice above the data, with its age |
| Saving failed | notice, the input stays, "try again" repeats the save |
| Done and reversible | bar at the bottom with Undo for eight seconds, instead of a question beforehand |
| Final | question that names the object and the consequence; the button carries the verb, never "Yes" or "OK" |

Notices and failures are announced to the screen reader.

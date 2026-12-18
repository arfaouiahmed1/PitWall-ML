# PitWall design

A timing screen you can read at a glance, then one driver's forecast checked against what happened.

## Colour

Tokens live in `apps/web/app/globals.css` as RGB channels and follow the system's light or dark setting.

| Token | Use |
|---|---|
| `bg`, `surface`, `raised` | page, controls, selected or hovered row |
| `ink`, `muted`, `line` | text, supporting text, dividers |
| `forecast` | anything the model predicted, plus focus and the active page |
| `soft`, `medium`, `hard`, `inter`, `wet` | tyre compounds only, always with the initial |
| `good`, `caution`, `danger` | state; never decoration |

## Type

IBM Plex Sans for text. Barlow Semi Condensed (`font-display`) for headings, names and timing figures, with `tabular-nums`.

## Layout

One header (Race, Strategy, Accuracy), `max-w-6xl`, content left aligned. Tables and dividers instead of cards. Sentence case, no uppercase labels.

## Missing and uncertain values

A missing value shows a dash or says why. A forecast carries its 80% range. A race the model trained on says so.

# Dashboard design

The dashboard was designed in Figma before any front-end code was written. The React build
follows this file.

- **Figma file:** <https://www.figma.com/design/6oUW67vWP3U8z93ccs1Wl0> ("Market Intel - Dashboard",
  in the owner's Figma drafts)
- **Status:** design done for three screens, and the front end is built from it (`web/`).

## What the design is trying to do

Every number in this tool has a different amount of evidence behind it, and none of the labels
is a forecast. The design makes that visible instead of hiding it:

- An **evidence chip** (observed, derived, inferred, hypothesis) sits next to every sentence of
  an explanation and next to every counter. The same four colours are used everywhere.
- A **demo banner** is always on screen while the data is synthetic.
- **Missing data is shown as a gap** in a line, never as zero.
- The game chart **shades the two windows** growth is measured between (recent R and baseline
  B), so the growth figure can be checked by eye.
- A game's **confidence** (high, medium, low) and its **flags** (unconfirmed, update bump, daily
  data) are in the list itself, not only on the game page.

## Screens

| Screen | Shows |
|---|---|
| ![Overview](design/overview.png) | **Overview.** Counts, the market index, how far to trust each kind of number, and the top three of every category |
| ![Category](design/category.png) | **Category list.** The rule in words with its thresholds, the ranked table, and one row opened to show why the game is listed |
| ![Game](design/game.png) | **Game page.** Headline numbers, the player chart with R and B shaded, the explanations, counters and score components |

Compare, Search, Watchlist and Health are not drawn. They reuse the same table, chart, chip and
tile components, so they were built directly in code from this system. The same goes for the
Phase 3 screens (Tags, Journal, and the tag, play-note and prediction panels on the game page).

## Where the build differs from the drawing

- **Numbers are in the normal text colour**, not green or red. Direction is carried by the
  sparkline and the sign. A green or red figure reads as a verdict, and a rise is not one.
- **Three time ranges** (14, 30, 90 days) on the game chart instead of two.
- **The sidebar lists the seven categories** with their counts under "Categories".
- **Compare has an Indexed view** (each line starts at 100) so games of very different size can
  share one axis. A second y-axis is never used.
- **Charts have a "View as table" link**, so every number is reachable without the chart.
- The market index is computed from the stored data now, so it shows its weekly rhythm (weekends are higher).
- The dashboard has a light theme only.

## Tokens and components (in the Figma file)

- **Variables** (collection "MI Tokens"): 30 colours (backgrounds, text, borders, accent, up,
  down, warning, the four evidence levels and their tints, chart) and 4 radii. Spacing is a 4 px
  scale.
- **Text styles:** Display 28, H2 18, H3 14, Body 14, Small 12, Label 11, Metric 24. Typeface:
  Inter.
- **Components:** evidence chip (4), confidence badge (3), tag (3), navigation item (2), button
  (2), stat tile.

The numbers on the screens are taken from a real run on the demo database, so the examples are
internally consistent. All game names are fictional.

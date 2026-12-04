# Design system

The dashboard should read like a tool a QA lead uses for eight hours a day: calm, dense enough to scan,
and honest about what the AI did. Tokens live at the top of `web/src/styles.css`; this file is the rules
for using them.

## Principles

1. **Colour means status.** Green = passed / resolved, red = failed / high risk, amber = needs a look,
   blue = the one action on the screen (or a link). Nothing is coloured for decoration.
2. **Only show what's waiting.** No permanent "all good" lines, no zero badges. Sidebar counts appear
   only when something is waiting on *this* person (open disputes for managers, sessions to sign off for
   agents) and disappear at zero.
3. **Evidence beside every AI claim.** A summary fact, a score, a moment or a flag carries the
   timestamps it came from; clicking one plays that line. AI output is labelled as AI, and a reviewer's
   change sits next to the original instead of replacing it.
4. **One primary button per view.** Everything else is `quiet` (outlined) or a text link.
5. **Sentence case everywhere.** Headings, buttons, table headers. The only uppercase is the sidebar
   group labels.

## Layout

- Left sidebar (navy in both themes), no top bar. Groups: workspace (Overview, Calls, Review queue,
  Search), *Quality* (Agents, Coaching, Scorecards), *Insights* (Reports, Themes, Moments,
  Repeat contacts), Settings at the bottom. Agents see My calls, My report, My coaching, Search,
  Scorecards.
- Pages: `PageHeader` (title, one-line description, actions on the right), then stat tiles
  (`.stat-grid`, 3 to 5 tiles), then cards. Page gap 20px; card padding 18–22px.
- Detail pages use a breadcrumb above the title.
- Tables live in `.card.table-card` with an optional `.toolbar` on top. Rows that open something get
  `.row-link` and a chevron in the last cell. Numbers are right-aligned (`.num`).
- Under 900px, two-column layouts stack; tables scroll sideways inside the card.

## Type

- Inter (bundled, no network). Body 14px; tables 13.5px; small 12.5px; page title 24px/650.
- Urdu script uses Noto Nastaliq Urdu at a larger size with taller lines. Mark Urdu text with
  `lang={scriptLang(text)}` (from `format.ts`); English and Roman Urdu stay in Inter. Never hard-code
  `lang="ur"` on mixed content.

## Components

| Need | Use |
|---|---|
| Status of a thing | `.badge` + tone (`ok`, `bad`, `warn`, `busy`, `muted`), with `.badge-dot` |
| A label on content (category, "inferred") | `.tag` |
| Timestamp that plays audio | `.ev` button |
| A headline number | `Stat` (label, value, hint; `tone` only when the value is a warning) |
| An empty list | `.empty-state` with an icon, a bold line, one sentence of what to do next |
| An inline edit | `.override-form` (grey panel) or `.inline-form` (single row) |
| A choice between policies | `.choice-list` radio cards with one-line consequences |
| Section switch inside a page | `.tabs` (links for routes, `button.tab` for in-page state) |

## Writing

- Say what happens, not what the system is: "Upholding marks the criterion as passed", not
  "Dispute resolution workflow".
- Help text explains a consequence the user can't see (who is notified, what is logged, what is
  never changed).
- Dates via `dateTime()`; durations via `clock()`. No raw ISO strings or snake_case values on screen
  (flag types have server labels; unknown ones are humanised).

## Checking a change

Run the demo (`scripts/demo_seed.py`, see the README) and look at the page at 1440×900 and 375×812, in
light and dark. Check that nothing new is permanently coloured, that every new AI claim has evidence, and
that an agent account sees only what it should.

# JobPilot design

How the app should look and behave. The palette and shapes follow the Jobright analysis in
[VoltAgent/awesome-design-md](https://github.com/VoltAgent/awesome-design-md) (a job-hunting platform: spring mint
against black and white), adapted from a marketing site to a working tool. Interface rules come from the
[Web Interface Guidelines](https://github.com/vercel-labs/web-interface-guidelines) and the dashboard guidance in
[taste-skill](https://github.com/Leonxlnx/taste-skill).

## Character

A career cockpit, not a document. Each screen starts inside the task, shows the answer next to its evidence, and
has one obvious action.

## Color

| Token | Value | Use |
|---|---|---|
| ink | `#0b1410` | sidebar, text, primary buttons |
| mint | `#00f0a0` | the one accent: active navigation, accent buttons, marks on ink |
| mint-soft | `#e4fbf0` | hero and highlight bands |
| canvas | `#f3f7f5` | page |
| surface | `#ffffff` | cards, fields |
| bar | `#008f5d` | chart marks on white (mint is too light there) |

Amber means "check this", rose means "problem", and both always come with words. Mint is never text on white.

The `slate`, `white`, `emerald`, `amber` and `rose` scales are redefined in `frontend/src/index.css`, so
`text-slate-100` is primary text on the light canvas. Inside `.theme-ink` they flip back for dark surfaces.

## Type

Titillium Web (600, 700) for headings and big numbers. Inter for everything else. Numbers in columns use
`tabular-nums`. Nothing below 12px.

## Shape and depth

Buttons are pills. Cards are 12px with a header row (`.section-title`) and hairline dividers between rows. Depth is a
hairline plus one faint shadow. No banners, glows or decorative gradients; dark fill is only for the sidebar and
primary buttons.

## Parts

- **Score ring** (`components/ui/score-ring.tsx`): every match score, everywhere.
- **Company tile** (`components/ui/company-tile.tsx`): initials on a soft tint fixed by the company name.
- **Dates and codes** (`lib/format.ts`): every date and internal status goes through it. Server times without a zone are UTC.
- **Charts** (`components/charts.tsx`): one series, one hue, rounded ends, value on hover and focus. Only real data.

## Rules

- No invented numbers, badges or eyebrows.
- Lists of comparable things are rows, not card grids. Jobs is a split view that fills the window on wide screens.
- Every control has a label and a visible focus ring. Destructive actions ask first.
- Motion moves `transform` and `opacity`, and stops under `prefers-reduced-motion`.
- Loading text ends with "…". Buttons say what they do.

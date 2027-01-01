# The RedeliverBench website

One static page, built with [Astro](https://astro.build). Needs Node 22.23.4 or newer.

```
npm ci
npm run dev      # http://localhost:4321
npm run build    # writes dist/, ready for any static host
npm test         # the playback of a recorded run, its words, and the globe in the logo
```

The page expects to stand at the top of its domain. To serve it from a folder, set
[`base`](https://docs.astro.build/en/reference/configuration-reference/#base) in `astro.config.mjs`: the fonts and scripts that
Astro writes have absolute paths, everything else is relative.

The site is on Vercel: `vercel build --prod --yes && vercel deploy --prebuilt --prod`, in this folder, puts the current state online.

## Numbers

Every number comes from `src/data/results.json`. `export.py` writes that file from the recordings in `results/`:

```
uv run python site/export.py    # from the repo root
```

- The constants at the top of `export.py` choose the recordings. `WITHHELD` names the models whose results stay off the page.
- The replay shows runs of those recordings. A copy of this repository without `results/` can build the page, but cannot export
  the numbers again.
- `SAID` in `src/components/Report.astro` lists what the report says in words about the numbers. The build stops when they no longer
  fit one of these statements.

- `public/share.png`, the picture in link previews, has two of these numbers drawn into it. The build stops when they change, and
  the picture has to be drawn again. The page names it once `site` in `astro.config.mjs` holds the address of the domain.

## Motion

- Something moves to answer an action, to show where a thing went, or to explain a value. The sphere and the globe in the logo
  are the exceptions.
- The replay and the pictures of the tests run in a loop, and there is no button to pause it. The mouse on it, a finger and the
  keyboard inside stop it, and it goes on when they leave: `live()` in `src/scripts/motion.ts`. After a click that starts a run
  the mouse has to move 24 px before it stops that run.
- The sphere turns without an end. It stands still under the mouse or a finger, and while a link beside it has the keyboard's
  focus: `src/scripts/orb.ts`. The globe in the logo does the same: `src/components/Logo.astro`.
- The durations and curves that parts share are tokens at the top of `src/styles/global.css`, and the scripts read the same ones.
- With reduced motion nothing travels or loops, and every part is in its final state. Fades and changes of colour stay.
- A move that a second click can interrupt goes on from where it is. The keyboard moves the marker of a row without a slide.
- Without JavaScript the page shows every part in its final state.

## Marks and logos

The shapes are in `src/data/icons.ts` and `src/data/logos.ts`. `src/components/Sprite.astro` puts them into the page, and `mark()`
from `src/data/marks.ts` points to them. Browser code imports only `marks.ts`, so the shapes are not in the scripts as well.

RedeliverBench's own logo is `src/components/Logo.astro`. After a change to it, `node icons.mjs` draws the icons in `public/` again. The
ones for a browser tab leave out the dots on the globe, which would not read at 16 px.

## Design and licences

The layout, the styles and the hero sphere come from [ADEMark](https://ademark.dev/), whose [code](https://github.com/zqkra/ademark) is under Apache-2.0. The full text is in [LICENSE-ADEMARK](LICENSE-ADEMARK). Each file that builds on that code says so at the top, and every one of them was changed. ADEMark's name, logo, texts and data are not used.

What else this folder borrows, for motion, components, logos and fonts, is in [THIRD_PARTY.md](THIRD_PARTY.md). The page serves both
files as `notices.txt`.

The rest of this folder is under the [licence of this repository](../LICENSE). The fonts Host Grotesk, Doto, Geist and Geist Mono are under the SIL Open Font License 1.1 and come from [Fontsource](https://fontsource.org).

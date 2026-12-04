# Internationalization and Bidirectional Layout

Apply these rules whenever the repository has a localization setup — a translation library, locale
files, or a `dir` attribute — not only when the task names a language. Inspect that setup and follow its
conventions.

## Strings

- No user-visible literal in source. Every string goes through the translation layer, including
  accessible names, `alt` text, placeholders, `title`, empty states, and validation messages.
- Interpolate values into one complete phrase. Never assemble a sentence from translated fragments;
  word order differs by language.
- Use the library's plural categories. A language may have up to six — `zero`, `one`, `two`, `few`,
  `many`, `other` — and Arabic, Polish, and Russian need more than two. Never branch on `count === 1`.
- Keep one key per meaning, not per appearance. Do not share a key because the English text happens to
  match.
- Give the translator context through the key path or a comment when the source term is ambiguous.

## Formatting

- Format dates, times, numbers, currency, percentages, units, and lists through the locale, using `Intl`
  or the project's date library. Never hand-build a separator, currency symbol, or digit grouping.
- Pass the active locale explicitly to the date library. `date-fns` formats in English without the
  `locale` option, with no error.
- Resolve the locale object from the active language through one map with an explicit fallback.
- Keep machine-readable values unlocalized: exchange ISO strings and raw numbers with the backend and
  localize only at render. Keep the raw value in the `dateTime` attribute of `time`.
- Localize digits through `Intl.NumberFormat` for locales that use their own numerals.

## Bidirectional Layout

- Never use a physical direction property. Use logical ones — `padding-inline-start`,
  `margin-inline-end`, `inset-inline-start`, `border-inline-end`, `text-align: start`. In Tailwind that
  is `ps-`/`pe-`, `ms-`/`me-`, `start-`/`end-`, `text-start`/`text-end`.
- Set `dir` from the active locale on the document or on the subtree that owns it, and let layout follow
  it instead of branching in component code.
- Mirror directional icons — chevrons, arrows, back controls, directional progress — with an RTL rule.
  Leave non-directional glyphs alone, such as clocks, media play, checkmarks, and logos.
- Keep numbers, code, URLs, and identifiers left-to-right inside right-to-left text, and wrap user
  content of unknown direction in `bdi` so it cannot reorder the surrounding line.
- Follow the writing direction in horizontal gestures, drag directions, carousels, and arrow-key
  handling.

## Text Expansion

- Let containers grow. German and Russian run materially longer than English, so avoid fixed widths and
  avoid truncating a label that carries meaning.
- Keep the layout working at a long translation and at an increased font size; wrap rather than clip.

## Example

```tsx
// ❌ a sentence built from fragments, and a relative time that is silently English
<p>{t("cart.youHave") + " " + count + " " + t("cart.items")}</p>
<time>{formatDistanceToNow(created, { addSuffix: true })}</time>

// ✅ one interpolated phrase with plural categories, and an explicit locale
<p>{t("cart.itemCount", { count })}</p>
<time dateTime={createdAt}>
  {formatDistanceToNow(created, { addSuffix: true, locale: DATE_LOCALES[language] ?? enUS })}
</time>

// ✅ logical sides, a mirrored chevron, and isolated user content
<li className="ps-4 pe-2 text-start">
  <bdi className="truncate">{item.name}</bdi>
  <ChevronIcon className="rtl:-scale-x-100" aria-hidden="true" />
</li>
```

## Check

Render the changed flow in a right-to-left locale and in a long-text locale. Confirm no physical
direction properties, no literal user-visible strings, correct plural forms for the active language, and
locale-formatted dates, numbers, and currency.

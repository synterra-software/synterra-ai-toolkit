# Accessibility

Native semantics first; add ARIA only where no element already carries the meaning. Check the design
system for an accessible primitive before hand-building a control.

## Accessible Names

- Name icon-only and ambiguous controls. Keep the name action-oriented and short, such as "Open menu" or
  "Dismiss notification: {title}".
- Never put `aria-label` on a control that already shows a text label. The label replaces the visible
  text, so voice control no longer matches what the user reads.
- Extend a visible label instead of replacing it: add a visually hidden span inside the control, or
  describe it with `aria-describedby`.
- Point `aria-labelledby` at existing visible text rather than duplicating that text in a second
  translation key.
- Mark decorative icons, badges, and status dots `aria-hidden`, and carry their meaning in text the
  accessible name already includes.

## Semantics and Roles

- Use the native element first: `button`, `a`, `input`, `label`, `ul`/`li`, `time`, `dialog`.
- A non-semantic interactive element needs `role`, `tabindex="0"`, and Enter and Space handling.
  Replacing it with a `button` is almost always the smaller change.
- Give a control the role its behavior has, not the role its container resembles. A popover is a
  disclosure with `aria-expanded` and `aria-controls`, or a `menu`; it is not a `region` landmark.
- Reserve landmarks for page structure. Do not add one per widget.
- Hide collapsed content from both assistive technology and the tab order. The `hidden` attribute loses
  to a `display` utility class, so verify the computed style or unmount the content.
- Do not nest interactive elements. Place a row's secondary action beside its link, not inside it.

## Focus

- Keep a visible focus indicator; never remove an outline without replacing it.
- When the focused element disappears — a dismissed row, a removed line — move focus deliberately to the
  neighbouring item or the owning control. Focus otherwise falls silently to `body`.
- Return focus to the trigger when a popover or dialog closes, and handle Escape.
- Move focus into a modal dialog, contain it while open, and restore it on close. Do not trap focus in a
  non-modal popover.
- Keep DOM order equal to reading order; never reorder with CSS what the keyboard must follow.

## Async State

- Mount a live region before it has content. A `role="status"` or `role="alert"` node that enters the DOM
  together with its text frequently never announces.
- Keep one stable live region per concern and write into it: `aria-live="polite"` for progress and
  success, `role="alert"` for errors that need attention.
- Announce the outcome of a mutation, not only its visual effect — item removed, changes saved, retry
  failed.
- Tie a field error to its input with `aria-invalid` and `aria-describedby`.
- Expose pending controls through `disabled` or `aria-busy`, and keep the accessible name stable while
  the request is in flight.

## Visual

- Take every color from theme tokens. Meet contrast for text, icons, and focus indicators.
- Never encode state in color alone; pair it with text, shape, or an icon.
- Honour `prefers-reduced-motion` for transitions, parallax, and autoplay.
- Keep hit targets large enough to press, and let text reflow and scale without clipping.

## Example

```tsx
// ❌ aria-label replaces the visible text: "click Apply" stops matching this button
<button aria-label={t("cart.promo.applyAria")}>{t("cart.promo.apply")}</button>

// ✅ the visible text is the name; extra context is appended, never substituted
<button>
  {t("cart.promo.apply")}
  <span className="sr-only"> {t("cart.promo.applyContext")}</span>
</button>

// ✅ icon-only control: this name is the only one the control has
<button aria-label={t("notifications.dismissOne", { title })}>
  <CloseIcon aria-hidden="true" />
</button>

// ✅ focus survives removing the row that held it
const next = rowRefs.current[index + 1] ?? rowRefs.current[index - 1] ?? listRef.current;
dismiss.mutate(id, { onSuccess: () => next?.focus() });
```

## Check

Operate the changed flow with the keyboard alone. Confirm every control's accessible name matches its
visible label, collapsed content is unreachable, focus lands somewhere deliberate after each removal,
and each async outcome reaches a live region that already existed.

---
name: frontend-engineering
description: Always use for any frontend application work — application shell, routing, design system, client state, data access, accessibility, internationalization, bidirectional layout, performance, components, or shared frontend boundaries. Load it together with `software-engineering`, and load `react-engineering` and `nextjs-engineering` on top whenever those technologies are involved.
---

# Frontend Engineering

Apply `software-engineering` first, then this skill for every frontend change. Preserve the
application's framework, design system, dependency stack, architecture, and repository conventions. Always
load the matching framework skill on top when the work touches React, Next.js, or another framework — this
skill does not replace it.

## Before Implementation

- Inspect the framework, project structure, application shell, routing, state, data access, design system, dependencies, and established feature patterns.
- Inspect the accessibility and localization setup: the design system's accessible primitives, the translation layer, locale files, and how `dir` is applied.
- Trace the affected user flow, UI states, failures, and integration boundaries.
- Do not rewrite working architecture without a concrete requirement.

## Read when relevant

- Platform, shared-capability, or product ownership: [Frontend Boundaries](references/frontend-boundaries.md)
- Interactive controls, accessible names, roles, focus, or async state reaching assistive technology: [Accessibility](references/accessibility.md)
- User-visible text, locale formatting, right-to-left layout, or text expansion: [Internationalization and Bidirectional Layout](references/internationalization.md)

Read every matching reference.

## Implementation

- Follow repository and framework conventions.
- Reuse the design system, shared modules, and installed dependencies where they fit.
- Prefer framework-native capabilities before adding custom infrastructure.
- Add a dependency only when the existing stack does not cover the requirement and dependency changes are
  within scope.
- Keep product-specific behavior in product code instead of forcing a generic abstraction.
- Build on native semantics and the localization layer as the work proceeds, not as a pass afterward.
- Make the smallest coherent change that preserves existing architecture and behavior.

## Verification

- Verify the user-visible flow, state transitions, failure behavior, and integration boundaries.
- Operate the changed flow from the keyboard, and confirm the accessible names, focus placement, and announcements of the controls it touches.
- Check the flow in a right-to-left locale and a long-text locale when the repository is localized.
- Run the framework and repository checks relevant to the changed area.
- Confirm reuse and ownership decisions still match the implemented behavior.

---
name: qa-test-plan
description: Always use when asked how QA should verify a ticket or PR — "write a test plan", "explain how QA should check this", "test instructions for the tester", "розпиши як тестувальнику перевірити", or `/qa-test-plan PROJ-XXX`. Produces a short plan a tester without code knowledge can run on stage, built on the acceptance criteria: one short block per criterion with its own preconditions, steps, expected result and screenshot, at most three extra cases, and an explicit out-of-scope list. Posted on the parent Story. The plan itself is written in Ukrainian unless the user asks for another language.
---

# QA test plan

Produce a plan that lets a tester verify one change on a test environment
without reading code. **Write the plan in Ukrainian** unless the user asks for
another language; keep UI labels, field names and identifiers exactly as they
appear in the app.

The plan is built on the **acceptance criteria**: they are what the ticket
promises and what the tester signs off. Everything else is secondary. Keep it
short and concrete — every sentence the tester has to read and decode costs
time, and long plans get skimmed.

Input: a Jira key (`PROJ-XXX`) and, if one exists, the PR. With no PR given,
look for one whose head branch or title contains the key
(`gh pr list --search PROJ-XXX --state all`).

## 1. Gather facts first — never invent behaviour

1. **Ticket and its family.** Read the Jira issue: description, acceptance
   criteria, attachments (screenshots often define the expected look). If it is
   a subtask (`[FE]`, `[BE]` …), read the parent Story and its other subtasks
   too: the plan covers the Story as a whole. Read the tickets it builds on
   (named in the description or linked) together with their comments, and note
   what QA already verified there.
2. **Diff and PR description.** Read every PR of the Story (`gh pr diff <n>` or
   `git diff <base>...HEAD`) and its body (`gh pr view <n> --json body`).
   Screenshots in the description show the intended result, so collect their
   URLs and note which state each one shows. From the code, establish:
   - what **changed**: new or altered screens, states, messages, rules. Note
     what was reused unchanged (a production form wired to new endpoints, an
     existing dialog) — it is not under test;
   - where the change shows up: which roles, pages, public or anonymous flows;
   - the state each check depends on: logged-in role, an open session on the
     same device, data created earlier, a flag;
   - exact user-facing strings, from the project's translation files;
   - what the change deliberately does **not** do;
   - how the UI really behaves (one long scrolling form or separate pages,
     a toast or an inline message) — confirm from a screenshot or a running
     build, not from component names.
3. **Cross-check the acceptance criteria against the code.** If an item is not
   implemented, or is implemented differently, list it under the out-of-scope
   section with the reason, or ask the user. Never write a case that is bound
   to fail.

## 2. What gets a case

**Acceptance criteria first.** Walk the criteria in the ticket's order and
give each one a case; merge two criteria into one case only when one pass
checks both. Group the cases under the ticket's own criteria headings.

- **A criterion that cannot be checked by hand** (database tables, a code
  generator's rule, a timeout of days) → no case; one line under «Що не входить
  у задачу» saying how it is covered (autotests, another ticket).
- **A criterion that needs a real counterpart**, such as a production code in
  the demo → use real data from the app, not an invented value.

**Then, at most three extra cases** under «Додатково», only where the diff
creates a risk no criterion names: a shared component that production also
uses, new strings in other languages, a condition that makes a case fail for
a reason that is not a bug. Keep each to two or three lines.

Nothing else gets a case:

- **Reused without change** (autosave, navigation, language switch of a form
  that was only rewired) → no case; one line under «Що не входить у задачу»,
  saying it is unchanged.
- **Already verified in an earlier ticket** → no case; one line in the same
  section with that ticket's key.
- **Mobile width, other roles, persistence** → no case unless a criterion
  asks for it.

IDs are `TC-01`, `TC-02`, … in reading order.

## 3. Document structure

Use these sections in this order (headings in the plan's language):

1. **Title** `<STORY-KEY>: як перевірити <feature>`, date, then one sentence on
   what is being verified, with links to the Story, its subtasks and the PRs.
2. **Передумови** — at most four bullets that hold for every case:
   environment and build (with how to make sure the new build is loaded),
   accounts and roles, devices. Data several cases share (one demo, one
   published flow) gets one line here with how to create it. No separate
   test-data section.
3. **Кейси за критеріями** — one block per case, under the ticket's criteria
   headings, then **Додатково** for the extra cases:

   ```
   ### TC-03. На формі клієнта є банер Demo
   **Передумови:** посилання клієнта відкрито на смартфоні.
   1. Прокрути форму до кінця.
   **ОР:** під логотипом жовтий банер `Demo` з текстом `…`; полів для менеджера немає.
   <screenshot of this state>
   ```

4. **Що не входить у задачу** — things that may look like bugs but are not,
   plus what is unchanged or already verified, each with a short reason.

## 4. Writing rules

- The heading of a case is **what is checked**, as a statement the tester can
  confirm or refute: «Посилання клієнта не відкриває кабінет менеджера», not
  «Початковий стан /demo» or «Повторне відкриття посилання».
- **Передумови** of a case name the exact state before step 1: role, device,
  which link was opened on it, which earlier case produced the data. A
  condition without which the case fails for a reason that is not a bug (an
  active demo session on the phone that scans the QR) goes here, in bold —
  not only in the out-of-scope list.
- An expected result is something **visible**: text, colour, position, count,
  "immediately, without reload". Never "works correctly".
- **Size limits:** preconditions one line; at most four steps, one short
  action each; the expected result one or two sentences. Quote only the UI text
  the tester has to compare; leave out the rest. No asides, notes or captions
  between cases. A case that needs more is two cases or a sign the criterion
  is unclear.
- Quote UI text verbatim, as rendered.
- Leave out implementation details the tester doesn't need (class names,
  hooks, internal properties, endpoints). Values the tester types or sees are
  fine.
- No filler: no restating the ticket, no paragraph where a line will do. If a
  sentence does not change what the tester does or expects, cut it.

## 5. Output and delivery

- **Screenshots sit with their case**, under its expected result. Never gather
  them at the end of the plan.
- **Reuse screenshots that already exist.** If the PR description or the
  ticket shows a state, use that image; do not retake it.
- Capture the key states they leave uncovered from a running build, only for
  cases whose expected look is not obvious from text. A local dev server with
  mocked data is fine.
- No summary table and no status column: the plan is the cases only.
- Create the plan as a shared document when a docs connector is available.
  Otherwise write Markdown and show it to the user.
- **Ask before posting anywhere.** On the user's yes, post the plan as a
  comment on the **parent Story** when the key is a subtask, so the Story,
  its criteria and the cases are in one place; on the subtask leave one line
  linking to it. Put the screenshots inline next to their cases. Jira may
  reorder pasted images, so check the posted comment and fix any image that
  landed under the wrong case. Report the comment link afterwards.

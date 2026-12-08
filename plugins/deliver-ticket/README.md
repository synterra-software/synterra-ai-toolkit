# deliver-ticket

Takes a Jira ticket with acceptance criteria to pull requests that are ready for review:

```bash
deliver TAPLO-100
```

Claude Code writes failing tests, then the code, proves every criterion on the exact commit, reviews the
change, opens draft pull requests, waits for CI, marks them ready and leaves a test plan for QA in the Jira
ticket. It stops only when the pull requests are ready or when it cannot go on without a person. It never
merges, never pushes to `main` and never moves a ticket to Done.

It starts only when a person types `deliver` in a terminal. Claude never starts it by itself: not from a chat,
not from another session, not on a schedule.

It works with all Taplo repositories: backend, desktop, mobile and extension. One ticket may change several.

## Set up once

You need macOS, Python 3.8+, Node 22+, Git, the [GitHub CLI](https://cli.github.com) and Claude Code.

1. **Plugins.** In Claude Code:

   ```
   /plugin marketplace update synterra-marketplace
   /plugin install synterra-dev@synterra-marketplace
   /plugin install deliver-ticket@synterra-marketplace
   ```

2. **The `deliver` command:**

   ```bash
   python3 ~/.claude/plugins/cache/synterra-marketplace/deliver-ticket/*/scripts/deliver --install
   ```

3. **Claude.** Run `claude`, then `/login`, and choose your subscription, not an API account. Keep **Usage
   credits** turned off in the Claude settings: then Claude stops at the plan limit instead of charging you.

4. **GitHub:** `gh auth login`.

5. **Jira.** Create an [API token](https://id.atlassian.com/manage-profile/security/api-tokens), copy it and
   save it in the Keychain. The command takes it from the clipboard, so it does not stay in the shell history;
   typed into the prompt of `security`, a token this long would be cut off.

   ```bash
   security add-generic-password -U -a you@example.com -s jira-api-token -w "$(pbpaste)"
   ```

6. **Discord.** Someone who manages the channel creates a webhook: Edit Channel → Integrations → Webhooks →
   New Webhook → Copy URL. The URL is a secret. Save it the same way, then send a test message:

   ```bash
   security add-generic-password -U -a deliver-ticket -s deliver-ticket-discord -w "$(pbpaste)"
   ```

   ```bash
   deliver --test-discord
   ```

   Without Discord everything else still works.

7. **Auto mode.** Let Claude Code work in the Taplo repositories without asking. Add this to
   `~/.claude/settings.json` yourself; if `autoMode.environment` is already there, add only the two lines.

   ```json
   { "autoMode": { "environment": ["$defaults",
     "Source control: github.com/synterra-software; trusted repos taplo-backend, taplo-desktop, taplo-mobile, taplo-extension. Pushing ticket branches and opening pull requests there is routine.",
     "Key internal services: synterrasoftware.atlassian.net (Jira comments and status changes)."] } }
   ```

8. **Backend tickets only.** Put a local `.env` at `~/.deliver-ticket/taplo/env/taplo-backend.env`, with
   databases on this computer and no real keys of paid services, and keep Docker running.

Once per organization: the GitHub owner checks that the Actions budget is $0, so CI stops after the free
minutes instead of costing money.

## Run

```bash
deliver TAPLO-100
```

The first run asks you to trust `~/.deliver-ticket/taplo` and downloads the repositories. After that leave
the terminal open and the Mac plugged in; it will not fall asleep while the ticket is in progress.

A ticket can be taken if it is free or assigned to you, and nobody else has a branch or pull request for it.
Everything happens under your own GitHub and Jira accounts.

| Discord says | What to do |
|---|---|
| ❓ needs an answer | Answer in the Jira comment, then run `deliver TAPLO-100` again |
| ⏸ plan limit | Usually nothing: Claude waits for the reset. If the terminal was closed, run it again |
| ⏸ waits for permission | Look at the terminal |
| 🛑 stopped | Read the reason, fix it, run it again |
| 🎉 ready | Review the pull requests |

Running the command again always continues from the step where it stopped. Press Esc to interrupt.

You may push to the ticket branch too, for example to resolve a conflict with `main`: the next run takes your
commits and tests everything again.

After three failed fixes the ticket stops for good. To allow three more:

```bash
deliver TAPLO-100 --allow-more-fixes
```

## Skills

The work follows the skills of `synterra-dev`, and the plugin checks that they were loaded:

| Where | Skills |
|---|---|
| All four roles | The engineering skills of the repository, listed in `projects/` |
| Review | `pr-review`, after Claude Code's own `code-review` |
| Pull request description | `pr-description` |
| Comment in Jira after the ticket is ready for review | `qa-test-plan` |

`deliver` does not start while one of them is missing.

The changes are reviewed twice. `code-review` looks for defects. Then the reviewer confirms what it found and
checks the ticket, the contracts and the project rules by `pr-review`. The reviewer does not begin before
`code-review` has reported on the same commit. `code-review` uses your plan's limits; Claude cannot start its
paid cloud version, `ultra`.

## Models

The orchestrator is Fable where the plan includes it (Max, Ultra) and Opus everywhere else. The four roles
always run on Opus with extra-high effort; `code-review` runs on the orchestrator's model with the same effort.
If `claude auth status` does not show your plan, write it in `~/.deliver-ticket/config.json`:

```json
{ "plan": "max" }
```

On Team premium seats that include Fable, use `{ "plan": "team", "allow_fable": true }`.

## Limits

- It protects against mistakes, not against an attacker: shell commands are checked as text.
- The state is one file, `~/.deliver-ticket/taplo/<ticket>/state.json`. If the Mac dies at the wrong moment,
  a Discord message may be lost or repeated; commits, pull requests and Jira comments are not.
- When the Mac is off, nobody updates Discord: the last message keeps its time.

## Development

```bash
python3 -m unittest discover -s plugins/deliver-ticket/tests
```

Python 3.8+, standard library only. Tests never touch the network or the Keychain. Run the plugin from a
checkout with `plugins/deliver-ticket/scripts/deliver TAPLO-100` while it is not installed. Project settings
are in `projects/`.

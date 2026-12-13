# Token cost

ISEE adds a small, mostly cached amount of context to each model request:
about 1,000 input tokens when the plugin is installed, and about 3,000 when the
`isee` agent drives the work.

## Measurements

Measured on 13 December 2026 with GitHub Copilot CLI 1.0.125-1, model
`claude-sonnet-5` and `isee-suite` 0.6.4. Each run asked the same one-line
question about a small file in a new repository and made three model requests.
Other plugins were turned off (`COPILOT_PLUGIN_DIR_ONLY=true`) and `isee-suite`
was loaded with `--plugin-dir`. The figures are the input tokens the model
provider reported for the first request of each run.

| Setup | Input tokens | Added by ISEE |
|---|---|---|
| No plugins | 39,688 | none |
| `isee-suite` plugin installed | 40,655 | +967 (2.4%) |
| Plugin plus the instructions `isee init` writes | 41,213 | +1,525 (3.8%) |
| Plugin, instructions and the `isee` agent (`/agent isee`) | 42,704 | +3,016 (7.6%) |

Where the extra tokens come from:

- **Plugin:** the ISEE agents listed in the agent tool's description, and the
  skill list.
- **`isee init`:** the generated `.github/instructions/isee.instructions.md`.
- **`isee` agent:** the agent's own prompt. It is the largest part and the first
  candidate for trimming.

The repository in these runs had no records, so they do not include the
session status. In a governed repository with a current preflight, the
`sessionStart` hook adds the status line and the projected
`.github/isee/context.md`: the active decisions, Structure, gates and required
Evidence. Estimated from the projection's size rather than measured, that is
about 600 tokens plus about 250 per active decision, for example about 1,800
tokens with five decisions. It is added at session start and then carried in
every request.

The added context is identical on every request in a session, so the model
provider caches it after the first request. Beyond this, records enter the
context only when a command such as `isee preflight` prints them. The CLIs make
decisions without a model, so checks, gates and Evidence capture cost no
tokens.

The added share is relative to this baseline. Repositories with more
instructions, MCP servers or conversation history have larger requests, so the
same absolute overhead is a smaller percentage.

## Measure it yourself

In a Copilot CLI session, run `/context` to see context usage split into system
prompt, custom instructions, tools and messages. Compare a session with the
plugin and one without it (`COPILOT_PLUGIN_DIR_ONLY=true`).

A context profiler such as ContextSpy shows each request in detail, but it is a
TLS-intercepting proxy. Use it only in a throwaway repository without secrets,
keep aggregate counts rather than captured requests, and remove its certificate
afterwards. Its estimates also count deferred tool definitions that the model
does not receive, so use the provider's reported input tokens as the total.

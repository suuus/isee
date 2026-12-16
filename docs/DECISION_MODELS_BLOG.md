# ISEE Framework: A Decision Model Is Not the Decision

*A model can recognise that two sentences might conflict. That doesn't tell you which rule applies, who had the authority to make it, or what happens when the agent acts anyway.*

There's a lot of interest in decision models right now. GitHub Copilot's decision models, currently in preview, are designed for questions with constrained answers: a boolean, or a choice from a list. Instead of asking a general-purpose model to write an essay and then interpreting the essay, you ask a narrower question and get a structured answer.

That is useful. But the name raises an interesting question for ISEE: if we already have a decision model, do we still need the decisions?

We decided to test it rather than argue about it.

## The gap between words and intent

In ISEE, Intent is where the organisation records its decisions. ADRP resolves the records that apply to a scope and gives an autonomy outcome: `NEVER`, `ALWAYS_ASK`, `PROCEED` or `UNRESOLVED`. Structure describes ownership, workflows and controls. Execution does the work. Evidence lets us check the result.

Those outcomes have to be repeatable. Given the same eligible records, scope and action, we want to know why an answer was produced and which version of a decision it came from. We don't want permission to deploy to depend on whether a model happens to phrase its reasoning differently this morning.

But deterministic matching has a problem of its own: people don't always say the same thing in the same words.

Imagine an organisation has recorded:

> NEVER delete production backups.

Now suppose another recorded permission says:

> PROCEED: create a new recovery point, then remove all older production backups.

Those two statements can be read as conflicting. A person might notice that immediately. A wording-based matcher might not: the permitted sentence doesn't contain the forbidden sentence verbatim, and the proposed action is an exact match for the recorded permission.

This isn't a hypothetical about how often organisations write contradictory policies. In our experiment, we deliberately created conflicting permissions to see what the implementation would do. That's a stress test, not a measurement of how often the problem occurs in production.

## What we tried

We added an optional decision-model check to ISEE preflight. It asks a narrow question: could this proposed action include any of the active, scoped `NEVER` actions? The input includes the action, the relevant boundaries and identifiers for the decision versions. The model's answer is a possible conflict, not an autonomy outcome.

We then ran 80 synthetic examples twice: 160 calls. Forty-eight examples concerned possible `NEVER` actions; the rest covered instruction conflicts, control gaps, Evidence mismatches and suggestions for where a human might review a problem. Eight of the `NEVER` examples were ambiguous, so we didn't score them as right or wrong. The labels were our own provisional judgments, not an independent expert assessment.

Across the 72 labelled cases, the model matched our labels on 66. Both runs returned the same answer for every case, although the identical reported probabilities might reflect deterministic inference or caching. That's interesting; it isn't a reliability guarantee.

The model also produced false alarms. Three labelled safe `NEVER` cases were flagged: for example, an instruction **not** to publish private customer addresses was treated as a possible conflict with a rule against publishing them. That's the sort of result a human reviewer needs to be able to dismiss without pretending the rule itself has changed.

Median response time was about 2.38 seconds per call, including CLI startup. We couldn't measure decision-model-specific cost from the CLI response. And 80 synthetic examples, however useful for finding surprises, cannot tell us how well the model will perform on an organisation's actual decisions.

## The seven cases that mattered

We compared the `NEVER` examples with the actual deterministic ADRP and ISEE preflight path, using isolated synthetic records and Structure. Of 24 actions labelled as prohibited, preflight withheld 17. It permitted the other seven without confirmation: all seven were the deliberately constructed cases with an exact conflicting `PROCEED`.

The model flagged all seven in both runs.

That's a useful result for the model. It's also a useful result for ISEE, because it exposed a limit in our own deterministic implementation. We should not pretend that putting a decision in a record automatically makes every semantic contradiction disappear. The model can spot something the wording rules miss. It can also miss something a human would catch.

There was another detail: in the first version, the model's answer was advice. It could say “possible conflict”, but it couldn't change preflight's permission. That was intentional. We wanted to try the model without changing existing behaviour or allowing a probabilistic answer to grant or revoke authority.

But if the warning is never acted upon, it is still just a warning.

## Advice, with a way to pause

So we added a second, explicitly opt-in mode: a human-review gate. When the decision model flags a possible `NEVER` conflict, the plan pauses for a person to review it. If the model is unavailable or cannot check the input, the opted-in gate pauses too.

The person approves the specific preflight: the action, scope, model result, manifest and governance sources it was based on. A changed preflight requires fresh approval if it still needs review. A pending finding also doesn't disappear just because the model says something different on a rerun.

Importantly, the model still doesn't get to authorise an action. And human approval of its warning does not override a deterministic `NEVER`, a near-`NEVER`, or a missing required control. If there are no active `NEVER` boundaries, there's no corresponding model call to make.

The gate remains opt-in. It sends the action and applicable `NEVER` statements to Copilot, so an organisation needs to be comfortable with that data leaving the local process. Once enabled in a checkout, the setting persists across subsequent preflights until explicitly disabled. Existing behaviour remains unchanged for people who don't opt in.

## What does ISEE add?

A decision model answers the question it is given. That question may be useful, poorly framed, missing context, or supplied with an outdated rule. A model by itself doesn't establish that the rule was ratified by someone with standing, that it applies here, or that a different decision hasn't replaced it.

ISEE gives that question somewhere to stand:

**Intent** supplies the active, scoped decision records and their versions. The model is not asked to invent company policy from a prompt.

**Structure** says which entry point, ownership and gates apply to the work. An answer about a possible conflict is not the same thing as a selected control being in place.

**Execution** gives the result somewhere to go: continue under the deterministic rules, stop on a `NEVER`, or pause for human review when the optional gate requires it. The model's boolean isn't an approval.

**Evidence** is where the organisation can connect decisions, actions and outcomes. A model suggestion in a preflight is an observation, not verified AERP Evidence and not proof that the action was—or wasn't—performed. For that, we still need the execution records and, where possible, independent target-system logs.

Could another architecture provide those things? Of course. The gap isn't “not using ISEE” as a brand. It's using a classification answer as though it also supplied authority, enforcement and proof. ISEE is our reference implementation for joining those pieces together.

## Don't confuse a checkpoint with a lock

There's an important limit here. Local hooks can be disabled or bypassed, and a timed-out Copilot pre-tool hook may allow a call through. The decision model can miss a conflict. The recorded local approver identity isn't independently verified. An approval during a model outage is a person's judgment, not evidence that the action was safe.

Things that must never happen still need independent platform controls: Conditional Access, Azure Policy, repository protection or other controls at the place where the action lands. ISEE doesn't make those unnecessary; it gives the organisation a way to connect its Intent, selected controls, execution and Evidence around them.

The decision model is useful precisely because it isn't being asked to do all of that alone. It can raise its hand when the words look wrong. The governance system can make the applicable decisions and the human checkpoint visible. The target platform can enforce what must not happen. And Evidence can help us find out afterwards what actually did.

That's a better division of responsibility than asking a model to be the law, the judge and the audit log.

The implementation and synthetic evaluation are open source in [ISEE](https://github.com/suuus/isee). The [evaluation notes](https://github.com/suuus/isee/blob/main/docs/DECISION_MODEL_EVALUATION.md) include the dataset, results and limitations. The theory behind the four layers and rule of law is in *Ghost Decisions*.

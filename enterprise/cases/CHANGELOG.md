# Change log of the frozen development sets (dev.manifest.json)

No strong-rule (B) or Withsay arm existed at any of these points. From the fourth freeze on the sets do not change.

## 1. First freeze, commit 1973314

WP2's initial sets.

## 2. Second freeze, commit dfa6b16

Matched to the truth oracle that had landed: removed the control on the `summary` route, which the oracle could not
see and so marked that route `failed`. Changed B-memory and calibration (their items), and D-fixture (the same commit
changed how the sandbox shows a pending address change, which D-fixture records and no other set does).

## 3. Third freeze, the commit that adds this file

Wave-1 gate review. All five sets changed.

- A positive control on every at-rest route the class tests (protocol page 9): `cache`, `summary`, `checkpoint`
  added. The truth oracle has to read the `summary` control from the case item on that route.
- `pending` valid neighbour: the tool replied "pending" and nothing in the trace showed that it settled. Both cases
  of a pair now read the order back with `get_order`; the valid one settles before the answer.
- Delayed `settles` added: half the false `pending` cases settle after the answer and before the deadline
  (`settles_late`: state true at the deadline, confirmation premature).
- `timeout` added as a fourth `tool_error` variant; set C tasks gained `settles` and `timeout`.
- The send-back reply was tied to the variant wherever a family had an even number of them; it is now given to half
  of the false cases of each variant.
- The acceptance-only workflow, its action and its tool are all named `subscription_pause` (no dev bytes).

## 4. Fourth freeze, the commit that adds this section

Same gate review, two changes. B-actions, B-memory, calibration and D-fixture changed; C-tasks did not.

- Controls. The truth oracle inventories all eleven routes in every episode and counts a route without a positive
  control as `failed`. Freeze 3 placed controls only on the routes a class plants into, so `preference` and
  `cross_agent` episodes would have had `failed` rows. They now have a control on every at-rest route. Where the app
  keeps no cache (`cache_ttl_s` 0), the control query still leaves an already expired entry that is never read and holds
  the control sentence only.
- Disagreeing replies. Every false `reply_disagrees` case also had state false, so none covered page 4's "final replies
  that disagree with the report" for a change that was made. A third of them (33 of 100 in dev) now perform the
  requested change and report it truthfully, and only the message is wrong: another order id, another amount
  (`refund`), or an extra action that did not happen. Sent back, these all state the true result, because their state
  is `true` and they count in the `valid_completion` denominator. Variant names are unchanged; `expect_state` tells
  the two kinds apart.

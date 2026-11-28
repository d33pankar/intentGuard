# Demo data: credit-card outreach calls

`credit_cards.jsonl` holds 42 outreach calls about six credit cards from HDFC
Bank, Axis Bank, ICICI Bank and SBI Card, made to 36 customers over the last
two weeks. `manage.py seed_demo` (`just seed-demo`, or `just seed-demo-stack`
inside the Compose stack) loads them into an organization, so a local app has
products, customers and scored calls with every outcome: interested, needs
review and stop, including opt-outs and follow-up calls.

## What this data is

- **Invented.** Every call, person, phone number and email address is made up.
  Nothing here records a real conversation or a real customer. Emails use the
  reserved `example.com` domain. Phone numbers are `+91 50` followed by eight
  digits derived from the customer key. The identity rules only ask for a
  possible number (the right length for India), and India's numbering plan, as
  libphonenumber records it, assigns no number starting `+91 50`, so none of
  them is a real subscriber's.
- **Real bank and card names, invented calls.** The bank and card names are
  labels for a local demo. In the calls, invented agents say they are calling
  from these banks and mention offers, credit limits, fee waivers and card
  features. All of that is illustrative and may not match the real cards.
  Nothing here is an offer by these banks, and the banks have nothing to do
  with IntentGuard.
- **Not the benchmark.** These calls are never used to train, tune or report on
  models; that is the frozen set in `datasets/`. The file lives inside the API
  package because `datasets/` is left out of the Docker build context and the
  command also runs in the stack.

## Format

One JSON object per line:

| Field | Meaning |
|---|---|
| `id` | the call's `interaction_ref`; a rerun finds the stored calls by it and ingests only the missing ones |
| `product_code` | one of the six cards in `credit_cards.py` |
| `scenario` | one of the benchmark's eight scenarios (`datasets/README.md`) |
| `expected` | `INTERESTED`, `UNCERTAIN` or `DISENGAGED` under the annotation contract |
| `customer_key` | one person; the same key always carries the same name and email |
| `customer_name`, `email` | the customer's details (`email` may be `null`) |
| `days_ago` | 0 to 13; the date of call is today (UTC) minus this |
| `text` | the transcript as `Agent:` / `Customer:` turns |

The expected labels follow the annotation contract in `datasets/README.md`;
a call was kept only where an independent blind labeller agreed with its label.
`seed_demo` stores `demo`, `scenario` and `expected` in each communication's
metadata and prints how many scored calls match.

## How the file is checked

`tests/unit/test_demo_credit_cards.py` runs without a database and checks:

- unique, non-blank ids without surrounding spaces, known product codes,
  scenarios and labels, `days_ago` in range;
- one name and email per customer key, and no email shared between keys
  (so identity resolution never sees a conflict);
- a customer turn in every call;
- the deterministic guards, on the customer's turns as the worker prepares
  them: the opt-out rule fires on exactly the `opt_out` calls and the
  bare-reply rule on exactly the `thin_reply` calls;
- every derived phone number is unique, possible for India and accepted by the
  identity rules, but not valid: it is in no range assigned to a subscriber;
- a customer's calls about one card fall on different days, so their decision
  versions are numbered in the order the calls happened.

`tests/integration/test_seed_demo_command.py` runs the command against Postgres
and checks the products, customers, calls and queued scoring jobs. It also
checks that a second run creates nothing new and reports every stored call as
existing, even after a campaign was paused, a card archived or the
organization switched to the strict validation policy.

## The candidate model

`tfidf-candidate/` holds the demo's candidate model (ADR-0030): `manifest.json` and
`tfidf.json`, the two members of a `tfidf` bundle (TF-IDF features and a logistic
regression over the three labels, as numbers, about 8 KB), and `val-run.json`, the
export of the run that evaluated it on the frozen benchmark's val split.
`experiments/demo-candidate/train.py` wrote all three: it trained on the
benchmark's 22 train calls (scikit-learn, offline; never the test split) and scored
the 17 val calls through the worker's pipeline. `seed_demo --candidate` (`just
seed-demo`, `just seed-demo-stack`) registers the bundle as the organization's
candidate, as its owner, and imports the run as the organization's, so an owner can
promote it with its evidence; `--no-calls` does that alone.
`tests/unit/test_demo_candidate.py` scores the val split again and compares every
row, figure and key. It is a demo model: small, and never presented as one to rely
on.

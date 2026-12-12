# Observatory Protocol

Scarce instrument scheduling: one telescope, far more proposals than clear
sky. Telescope time is allocated in 15-minute blocks against seeing
conditions, weather losses, and target-of-opportunity (ToO) interrupts that
cannot wait.

**Live demo:** https://geltraxgt.github.io/observatory-protocol/
**Spec:** [SPEC.md](SPEC.md) (RFC-style, explicitly not IETF)

> Simulation. Every number here comes from a seeded model with invented
> constants — nothing is measured from a real telescope. Real queue-scheduled
> observatories already match targets to conditions; this is a small,
> inspectable model of why that beats a fixed roster, and where it doesn't.

![Demo](docs/screenshots/demo.png)
![A night under the observatory scheduler, with a ToO interrupt](docs/screenshots/night.gif)

## The four schedulers

All four face identical proposals and identical weather for a given seed.

- **classical** — fixed pre-assigned roster, no substitution. If the assigned
  target's conditions are unusable, the block is lost. ToOs are not in the
  plan, so they are never observed.
- **fifo** — queue order by arrival, head-of-line observes whenever the dome
  is open, regardless of seeing match.
- **priority** — strict priority, then arrival; still ignores seeing match.
- **observatory** — condition-matched queue: score by science value,
  priority, seeing fit (don't burn excellent seeing on lax targets, don't
  waste strict targets in poor seeing when a lax target fits), deadline
  urgency, and a per-PI fairness dampener. ToOs preempt; the interrupted
  proposal keeps its progress and resumes.

Science yield accrues per block as `science_value / blocks × quality`, where
quality is 1.0 when `seeing ≤ max_seeing` and degrades as
`max(0.1, (max_seeing / seeing)²)` above it.

## Benchmark (real run, `bench/results.json`)

Means over 6 seeds, 10 nights × 40 blocks. Weather-lost blocks are identical
across schedulers within a scenario (same sky); what differs is what each
scheduler does with the blocks that remain.

| scenario | scheduler | yield | completed | idle | Jain | ToO latency | excellent wasted |
|---|---|---:|---:|---:|---:|---:|---:|
| clear | classical | 3952 | 0.580 | 25.2 | 0.815 | n/a (0/5) | 27.2 |
| clear | fifo | 3527 | 0.685 | 0 | 0.811 | n/a (0/5) | 37.2 |
| clear | priority | 4624 | 0.732 | 0 | 0.831 | 3.32 | 21.7 |
| clear | **observatory** | **5073** | **0.763** | 0 | **0.852** | **0.03** | **14.0** |
| variable | classical | 2409 | 0.261 | 94.2 | 0.750 | n/a (0/5) | 9.8 |
| variable | fifo | 2421 | 0.608 | 0 | 0.760 | n/a (0/5) | 9.2 |
| variable | priority | 3032 | 0.624 | 0 | 0.779 | 3.63 | 10.8 |
| variable | **observatory** | **3940** | **0.671** | 0 | **0.853** | **0.17** | **0.5** |
| stormy | classical | 1259 | 0.056 | 79.2 | 0.734 | n/a (0/5) | 6.3 |
| stormy | fifo | 1348 | 0.383 | 0 | 0.685 | n/a (0/5) | 5.8 |
| stormy | priority | 1782 | 0.385 | 0 | 0.710 | 7.50 | 6.2 |
| stormy | **observatory** | **2877** | **0.453** | 0 | **0.880** | **3.13** | **0.2** |
| too_heavy | classical | 2397 | 0.236 | 91.5 | 0.787 | n/a (0/20) | 15.3 |
| too_heavy | fifo | 2567 | 0.537 | 0 | 0.785 | n/a (0/20) | 20.0 |
| too_heavy | priority | 4360 | 0.649 | 0 | 0.805 | 3.71 | 15.2 |
| too_heavy | **observatory** | **5460** | **0.698** | 0 | **0.877** | **0.50** | **1.0** |

Weather lost (mean blocks of 400): clear 5.2, variable 51.8, stormy 186.5,
too_heavy 44.3 — no scheduler fixes the sky.

### Honest reading

- Condition matching wins yield everywhere, and the margin grows as
  conditions worsen: +10% over priority in clear skies, +30% variable,
  +61% stormy. Classical scheduling collapses under variable weather
  (94 idle blocks, 26% completion) because the roster cannot substitute.
- **FIFO completes more proposals than classical but yields less in clear
  skies** (3527 vs 3952): finishing easy targets is not the same as doing
  the valuable science.
- **Classical and FIFO never complete a single ToO** — classical by
  construction (not in the plan), FIFO by starvation (deadlines expire
  behind the queue). That is the model's starkest result, and partly a
  modelling choice: a real classical night can be interrupted by a human.
- Fairness is not a clean sweep at every seed: in variable seed 42,
  priority's Jain (0.890) beats observatory's (0.866), even though
  observatory leads on mean fairness in every scenario.
- Excellent seeing still gets wasted in clear skies (14 blocks): once the
  strict targets are done, lax targets are all that remain.
- Even the winner completes only 76% of proposals in clear skies and 45%
  in stormy ones. Oversubscription is the premise, not a bug.

## Run it

```sh
git clone https://github.com/GeltraxGT/observatory-protocol.git
cd observatory-protocol
./bin/observatory demo          # all four schedulers, identical sky
./bin/observatory bench         # regenerate bench/results.json
./bin/observatory sim --help    # one simulation as JSON
python3 -m unittest discover -s tests -v
```

Python 3.10+ standard library only. Exit codes: 0 ok, 2 refusal/usage
(including "core missing" — the bench refuses rather than fabricate), 1 error.

## Layout

- `observatory/core.py` — proposals, weather, four schedulers, metrics
- `SPEC.md` — protocol shape, abuse cases (priority inflation, seeing
  gaming, ToO spam), honest limits
- `bench/bench.py` — benchmark; writes `bench/results.json`
- `bin/observatory` — CLI
- `web/` — in-browser simulation demo (mirrors the rules in miniature;
  bench numbers above are authoritative)

## Honest limits

Invented constants and a scalar science value; no slew time, instrument
changes, airmass, moon phase, calibration, or target visibility windows;
weather is a Markov toy; proposals never withdraw or renegotiate; fairness
is yield-share only, not time-share or career-stage equity. The demo is a
labelled simulation, not byte-identical to the Python core.

## Future work

Slew/instrument-change costs, visibility windows, completion bonuses for
nearly-done proposals, compensation time for preempted PIs, adversarial
proposal gaming, second implementation against SPEC.md.

MIT licensed.

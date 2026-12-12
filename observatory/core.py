"""Observatory Protocol core simulation (Slice A).

Scarce instrument scheduling: telescope time allocated against seeing
conditions, weather losses, and target-of-opportunity (ToO) interrupts.
This is a *simulation* with synthetic proposals and synthetic weather;
no real observatory data is used and no result here describes a real
facility.

Model summary
-------------
Time is divided into 15-minute blocks (``blocks_per_night`` per night).
Each proposal needs ``blocks`` observed blocks to complete. Science
yield accrues per observed block as::

    science_value / blocks * quality
    quality = 1.0                                  if seeing <= max_seeing
    quality = max(0.1, (max_seeing / seeing) ** 2) otherwise

so observing a strict-seeing target in poor seeing still returns
something, but quadratically less.

Schedulers
----------
``classical``
    Fixed pre-assigned sequence (priority, then arrival), partitioned
    into nights, built before the run. ToO proposals are not in the
    classical plan and are never observed. If the dome is closed the
    block is weather-lost; if seeing is unusable for the assigned
    target (``seeing > 1.5 * max_seeing``) or the assigned proposal
    has not arrived yet, the block is idle/lost -- no substitution.
``fifo``
    Queue order by arrival (then id). The head-of-line proposal
    observes whenever the dome is open, regardless of seeing match.
``priority``
    Strict priority (1 highest), then arrival. Observes regardless of
    seeing match when the dome is open. ToOs carry priority 1, so they
    jump lower-priority work but queue behind earlier priority-1 work.
``observatory``
    Condition-matched queue. ToOs preempt everything (earliest deadline
    first); the interrupted proposal keeps its progress and resumes
    later. Otherwise each eligible proposal is scored by
    value-per-block x quality x priority weight x seeing-fit x a mild
    per-PI fairness dampener. Seeing-fit rewards a small positive
    slack (``max_seeing - seeing``): excellent seeing is steered to
    strict targets instead of being burned on lax ones, and poor
    seeing is steered to lax targets that still fit. If every eligible
    target would return quality < 0.20 and at least 10% of the run
    remains, the observatory idles one block waiting for better seeing
    rather than burning a strict target.

ToO proposals arrive mid-run with a deadline. A ToO that has not
started by its deadline expires: it counts in ``too_total`` but can
never complete. A ToO that started in time may finish after its
deadline. Latency is blocks from arrival to first observation, averaged
over ToOs that started (``None`` if none did).

Determinism: proposals and weather use independent RNG streams seeded
from ``(seed, scenario)``, so every scheduler sees identical proposals
and identical weather for the same seed/scenario, and results are
deterministic per seed. Python standard library only.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

SCHEDULERS = ("classical", "fifo", "priority", "observatory")
SCENARIOS = ("clear", "variable", "stormy", "too_heavy")

_PI_COUNT = 12
_SEEING_CHOICES = (0.7, 0.9, 1.1, 1.4, 1.8, 2.2)
_SEEING_WEIGHTS = (2, 3, 4, 4, 3, 2)
_PRIORITY_WEIGHTS = {1: 1.3, 2: 1.0, 3: 0.75}

# Weather parameters per scenario:
#   (base seeing arcsec, seeing sigma, base cloud, cloud sigma,
#    p(close | open), p(open | closed))
_WEATHER = {
    "clear": (0.9, 0.12, 0.10, 0.08, 0.005, 0.50),
    "variable": (1.3, 0.28, 0.35, 0.15, 0.030, 0.25),
    "stormy": (1.7, 0.35, 0.60, 0.18, 0.080, 0.15),
    # too_heavy weather is variable weather; the scenario differs in
    # ToO arrival rate, not in the sky.
    "too_heavy": (1.3, 0.28, 0.35, 0.15, 0.030, 0.25),
}


@dataclass
class Proposal:
    id: str
    pi: str
    target: str
    science_value: float
    blocks: int  # 15-minute blocks needed
    max_seeing: float  # arcsec; quality degrades above it
    priority: int  # 1 = highest
    too: bool = False
    arrival_tick: int = 0
    deadline_tick: int | None = None


@dataclass
class Conditions:
    seeing: float  # arcsec
    cloud: float  # 0-1
    open: bool  # dome open / usable


def _check_scenario(scenario: str) -> None:
    if scenario not in SCENARIOS:
        raise ValueError(
            f"unknown scenario {scenario!r}; expected one of {SCENARIOS}"
        )


def generate_proposals(
    seed: int, scenario: str, total_blocks: int
) -> list[Proposal]:
    """Deterministic synthetic proposals for ``seed``/``scenario``.

    Independent of the weather RNG stream, so all schedulers face the
    identical proposal set for a given seed/scenario.
    """
    _check_scenario(scenario)
    if total_blocks <= 0:
        raise ValueError("total_blocks must be positive")
    rng = random.Random(f"observatory-proposals-{seed}-{scenario}")

    proposals: list[Proposal] = []
    # Demand deliberately exceeds supply: average proposal is ~8 blocks,
    # so total_blocks // 6 proposals ask for roughly 1.33x the time.
    n_regular = max(4, total_blocks // 6)
    for i in range(n_regular):
        priority = rng.choices((1, 2, 3), weights=(3, 4, 3))[0]
        max_seeing = rng.choices(_SEEING_CHOICES, weights=_SEEING_WEIGHTS)[0]
        base_value = {1: rng.uniform(80, 120),
                      2: rng.uniform(50, 90),
                      3: rng.uniform(20, 60)}[priority]
        # Strict-seeing science is worth more when it gets its seeing;
        # that is what makes condition matching pay.
        if max_seeing <= 0.9:
            base_value *= 1.3
        elif max_seeing <= 1.1:
            base_value *= 1.15
        arrival = 0 if rng.random() < 0.7 else rng.randrange(
            0, max(1, total_blocks // 2)
        )
        proposals.append(
            Proposal(
                id=f"P-{i + 1:03d}",
                pi=f"PI-{rng.randrange(_PI_COUNT) + 1:02d}",
                target=f"Target-{i + 1:03d}",
                science_value=round(base_value, 3),
                blocks=rng.randint(4, 12),
                max_seeing=max_seeing,
                priority=priority,
                too=False,
                arrival_tick=arrival,
                deadline_tick=None,
            )
        )

    if scenario == "too_heavy":
        n_too = max(4, total_blocks // 20)
        deadline_span = (16, 32)
    else:
        n_too = max(2, total_blocks // 80)
        deadline_span = (20, 40)
    for j in range(n_too):
        arrival = rng.randrange(
            max(1, total_blocks // 20), max(2, int(total_blocks * 0.9))
        )
        proposals.append(
            Proposal(
                id=f"TOO-{j + 1:03d}",
                pi=f"PI-{rng.randrange(_PI_COUNT) + 1:02d}",
                target=f"Transient-{j + 1:03d}",
                science_value=round(rng.uniform(100, 160), 3),
                blocks=rng.randint(2, 4),
                max_seeing=rng.choice((0.9, 1.1, 1.4, 1.6)),
                priority=1,
                too=True,
                arrival_tick=arrival,
                deadline_tick=arrival + rng.randint(*deadline_span),
            )
        )
    return proposals


def weather_series(
    seed: int, total_blocks: int, scenario: str
) -> list[Conditions]:
    """Deterministic Markov-ish weather for ``seed``/``scenario``.

    Seeing and cloud mean-revert to scenario bases with Gaussian noise;
    dome closure is a two-state Markov chain (storms persist), and very
    heavy cloud (> 0.9) also closes the dome. Independent of the
    proposal RNG stream.
    """
    _check_scenario(scenario)
    if total_blocks <= 0:
        raise ValueError("total_blocks must be positive")
    base_seeing, seeing_sigma, base_cloud, cloud_sigma, p_close, p_open = (
        _WEATHER[scenario]
    )
    rng = random.Random(f"observatory-weather-{seed}-{scenario}")

    series: list[Conditions] = []
    seeing = base_seeing
    cloud = base_cloud
    dome_open = True
    for _ in range(total_blocks):
        seeing += (base_seeing - seeing) * 0.15 + rng.gauss(0, seeing_sigma)
        seeing = min(3.0, max(0.5, seeing))
        cloud += (base_cloud - cloud) * 0.15 + rng.gauss(0, cloud_sigma)
        cloud = min(1.0, max(0.0, cloud))
        if dome_open:
            if rng.random() < p_close:
                dome_open = False
        elif rng.random() < p_open:
            dome_open = True
        series.append(
            Conditions(
                seeing=round(seeing, 4),
                cloud=round(cloud, 4),
                open=dome_open and cloud <= 0.9,
            )
        )
    return series


def _quality(seeing: float, max_seeing: float) -> float:
    if seeing <= max_seeing:
        return 1.0
    return max(0.1, (max_seeing / seeing) ** 2)


class _State:
    __slots__ = ("proposal", "remaining", "first_tick", "yield_")

    def __init__(self, proposal: Proposal) -> None:
        self.proposal = proposal
        self.remaining = proposal.blocks
        self.first_tick: int | None = None
        self.yield_ = 0.0

    @property
    def done(self) -> bool:
        return self.remaining <= 0

    def expired_unstarted(self, tick: int) -> bool:
        p = self.proposal
        return (
            p.too
            and self.first_tick is None
            and p.deadline_tick is not None
            and tick > p.deadline_tick
        )


def _eligible(states: list[_State], tick: int) -> list[_State]:
    return [
        s
        for s in states
        if not s.done
        and s.proposal.arrival_tick <= tick
        and not s.expired_unstarted(tick)
    ]


def _pick_fifo(states: list[_State], tick: int) -> _State | None:
    pool = _eligible(states, tick)
    if not pool:
        return None
    return min(pool, key=lambda s: (s.proposal.arrival_tick, s.proposal.id))


def _pick_priority(states: list[_State], tick: int) -> _State | None:
    pool = _eligible(states, tick)
    if not pool:
        return None
    return min(
        pool,
        key=lambda s: (
            s.proposal.priority,
            s.proposal.arrival_tick,
            s.proposal.id,
        ),
    )


def _pick_observatory(
    states: list[_State],
    tick: int,
    cond: Conditions,
    total_blocks: int,
    pi_yield: dict[str, float],
) -> _State | None:
    pool = _eligible(states, tick)
    if not pool:
        return None
    # ToOs preempt: earliest deadline first. Interrupted work keeps its
    # progress and resumes through normal scoring afterwards.
    toos = [s for s in pool if s.proposal.too]
    if toos:
        return min(
            toos,
            key=lambda s: (
                s.proposal.deadline_tick
                if s.proposal.deadline_tick is not None
                else total_blocks,
                s.proposal.arrival_tick,
                s.proposal.id,
            ),
        )
    # Do not burn strict targets in terrible seeing if time remains to
    # wait for the sky to improve.
    best_quality = max(_quality(cond.seeing, s.proposal.max_seeing)
                       for s in pool)
    if best_quality < 0.20 and tick < total_blocks * 0.9:
        return None

    def score(s: _State) -> tuple[float, str]:
        p = s.proposal
        slack = p.max_seeing - cond.seeing
        # Seeing fit: ideal slack is small and positive. Large positive
        # slack means excellent seeing spent on a lax target; negative
        # slack means a strict target in seeing it cannot use.
        fit = 1.0 - min(abs(slack), 1.5) * 0.18
        progress = 1.0 + 0.15 * (1.0 - s.remaining / p.blocks)
        fairness = 1.0 / (1.0 + pi_yield.get(p.pi, 0.0) / 250.0)
        value = (
            (p.science_value / p.blocks)
            * _quality(cond.seeing, p.max_seeing)
            * _PRIORITY_WEIGHTS.get(p.priority, 1.0)
            * fit
            * progress
            * fairness
        )
        # Deterministic tie-break on id (negated via min on -score).
        return (-value, p.id)

    return min(pool, key=score)


def _classical_assignment(
    states: list[_State], total_blocks: int
) -> list[_State | None]:
    """Fixed pre-assigned sequence; ToOs are not in the classical plan."""
    regular = sorted(
        (s for s in states if not s.proposal.too),
        key=lambda s: (s.proposal.priority, s.proposal.arrival_tick,
                       s.proposal.id),
    )
    assignment: list[_State | None] = []
    for s in regular:
        assignment.extend([s] * s.proposal.blocks)
        if len(assignment) >= total_blocks:
            break
    assignment = assignment[:total_blocks]
    assignment.extend([None] * (total_blocks - len(assignment)))
    return assignment


def simulate(
    scheduler: str,
    seed: int = 42,
    nights: int = 10,
    blocks_per_night: int = 40,
    scenario: str = "variable",
) -> dict:
    """Run one deterministic simulation and return summary metrics."""
    if scheduler not in SCHEDULERS:
        raise ValueError(
            f"unknown scheduler {scheduler!r}; expected one of {SCHEDULERS}"
        )
    _check_scenario(scenario)
    if nights <= 0 or blocks_per_night <= 0:
        raise ValueError("nights and blocks_per_night must be positive")

    total_blocks = nights * blocks_per_night
    proposals = generate_proposals(seed, scenario, total_blocks)
    weather = weather_series(seed, total_blocks, scenario)
    states = [_State(p) for p in proposals]
    assignment = (
        _classical_assignment(states, total_blocks)
        if scheduler == "classical"
        else None
    )

    observed = weather_lost = idle = 0
    excellent_wasted = 0
    pi_yield: dict[str, float] = {}

    for tick in range(total_blocks):
        cond = weather[tick]
        if not cond.open:
            weather_lost += 1
            continue

        chosen: _State | None
        if scheduler == "classical":
            assert assignment is not None
            chosen = assignment[tick]
            if (
                chosen is None
                or chosen.done
                or chosen.proposal.arrival_tick > tick
                or cond.seeing > 1.5 * chosen.proposal.max_seeing
            ):
                # Assigned block unusable: lost, no substitution.
                idle += 1
                continue
        elif scheduler == "fifo":
            chosen = _pick_fifo(states, tick)
        elif scheduler == "priority":
            chosen = _pick_priority(states, tick)
        else:
            chosen = _pick_observatory(
                states, tick, cond, total_blocks, pi_yield
            )

        if chosen is None:
            idle += 1
            continue

        p = chosen.proposal
        if chosen.first_tick is None:
            chosen.first_tick = tick
        gained = (p.science_value / p.blocks) * _quality(
            cond.seeing, p.max_seeing
        )
        chosen.yield_ += gained
        pi_yield[p.pi] = pi_yield.get(p.pi, 0.0) + gained
        chosen.remaining -= 1
        observed += 1
        if cond.seeing <= 0.8 and p.max_seeing >= 1.8:
            excellent_wasted += 1

    completed = sum(1 for s in states if s.done)
    science_yield = sum(s.yield_ for s in states)
    too_states = [s for s in states if s.proposal.too]
    too_completed = sum(1 for s in too_states if s.done)
    latencies = [
        s.first_tick - s.proposal.arrival_tick
        for s in too_states
        if s.first_tick is not None
    ]
    too_mean_latency = (
        sum(latencies) / len(latencies) if latencies else None
    )

    # Jain fairness over per-PI yield, including PIs that got nothing.
    all_pis = sorted({p.pi for p in proposals})
    yields = [pi_yield.get(pi, 0.0) for pi in all_pis]
    denom = len(yields) * sum(y * y for y in yields)
    fairness_jain = (sum(yields) ** 2 / denom) if denom > 0 else 1.0

    return {
        "scheduler": scheduler,
        "scenario": scenario,
        "seed": seed,
        "nights": nights,
        "total_blocks": total_blocks,
        "observed_blocks": observed,
        "weather_lost_blocks": weather_lost,
        "idle_blocks": idle,
        "proposals": len(proposals),
        "completed": completed,
        "completion_rate": completed / len(proposals) if proposals else 0.0,
        "science_yield": round(science_yield, 6),
        "too_total": len(too_states),
        "too_completed": too_completed,
        "too_mean_latency_blocks": (
            round(too_mean_latency, 6)
            if too_mean_latency is not None
            else None
        ),
        "fairness_jain": round(fairness_jain, 6),
        "excellent_seeing_wasted_blocks": excellent_wasted,
    }

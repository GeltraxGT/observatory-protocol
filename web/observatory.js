"use strict";
/*
 * Observatory Protocol — in-browser simulation (miniature of CONTRACT.md).
 *
 * Scarce telescope-time scheduling against seeing, weather closures and
 * target-of-opportunity (ToO) interrupts. Zero external resources.
 *
 * Rules mirrored from the contract:
 *  - identical proposals and weather across schedulers for a seed/scenario
 *    (independent RNG streams per generator);
 *  - yield per observed block = science_value / blocks * quality, quality
 *    1.0 when seeing <= max_seeing, else max(0.15, (max_seeing/seeing)^2);
 *  - classical: fixed pre-assigned roster, unusable block lost, no
 *    substitution; fifo: queue head regardless of seeing; priority: strict
 *    priority then arrival regardless of seeing; observatory: condition-
 *    matched score (science, priority, seeing fit, deadline urgency),
 *    ToO preempts and the interrupted proposal resumes with progress kept;
 *  - excellent seeing (<= 0.8") spent on lax targets (max_seeing >= 1.8")
 *    is counted as wasted; ToO latency = blocks from arrival to first
 *    observation; expired unstarted ToOs count in too_total, not completed.
 */

var SCHEDULERS = ["classical", "fifo", "priority", "observatory"];
var SCENARIOS = ["clear", "variable", "stormy", "too_heavy"];
var BLOCKS_PER_NIGHT = 40;
var LIVE_NIGHTS = 3;
var COMPARE_NIGHTS = 10;

var PIS = ["A. Rao", "M. Chen", "J. Okafor", "L. Garcia", "S. Novak",
           "P. Iyer", "H. Tanaka", "E. Murphy", "D. Kim", "R. Haddad"];
var TARGETS = ["NGC 891 disk", "Kepler-186f transit", "M87 jet knot",
               "Orion nebula core", "Pulsar B1919+21", "Andromeda halo field",
               "TRAPPIST-1e transit", "Crab nebula filaments",
               "Sagittarius A* flare watch", "Eta Carinae wind",
               "Whirlpool spiral arms", "LMC supernova remnant",
               "Quasar 3C 273", "Ring nebula shell", "Hyades cluster",
               "Comet tail spectroscopy", "Eclipsing binary V404",
               "Globular cluster M13", "Dark nebula Barnard 33",
               "Exoplanet WASP-12b"];

/* ---------------- deterministic RNG (mulberry32) ---------------- */
function makeRng(seed) {
  var a = (seed >>> 0) || 1;
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    var t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

/* ---------------- generators (independent streams) ---------------- */
function generateProposals(seed, scenario, totalBlocks) {
  if (SCENARIOS.indexOf(scenario) < 0) throw new Error("unknown scenario: " + scenario);
  var rng = makeRng(seed * 7919 + 11);
  var count = Math.max(14, Math.round(totalBlocks / 6));
  var tooShare = scenario === "too_heavy" ? 0.3 : 0.12;
  var proposals = [];
  for (var i = 0; i < count; i++) {
    var too = rng() < tooShare;
    var arrival = too ? Math.floor(rng() * totalBlocks * 0.8) : 0;
    proposals.push({
      id: "P" + (i + 1),
      seq: i,
      pi: PIS[Math.floor(rng() * PIS.length)],
      target: TARGETS[Math.floor(rng() * TARGETS.length)],
      scienceValue: Math.round((20 + rng() * 80) * 10) / 10,
      blocks: 3 + Math.floor(rng() * 7),               // 3..9 blocks
      maxSeeing: Math.round((0.7 + rng() * 1.5) * 10) / 10, // 0.7..2.2 arcsec
      priority: too ? 1 : 1 + Math.floor(rng() * 3),   // 1 = highest
      too: too,
      arrivalTick: arrival,
      deadlineTick: too ? arrival + 16 : null
    });
  }
  return proposals;
}

function weatherSeries(seed, totalBlocks, scenario) {
  if (SCENARIOS.indexOf(scenario) < 0) throw new Error("unknown scenario: " + scenario);
  var rng = makeRng(seed * 104729 + 7);
  var params = {
    clear:    { seeingBase: 0.9, cloudBase: 0.12, stormP: 0.004 },
    variable: { seeingBase: 1.3, cloudBase: 0.35, stormP: 0.02 },
    stormy:   { seeingBase: 1.7, cloudBase: 0.55, stormP: 0.06 },
    too_heavy:{ seeingBase: 1.25, cloudBase: 0.32, stormP: 0.02 }
  }[scenario];
  var seeing = params.seeingBase, cloud = params.cloudBase, storm = 0;
  var series = [];
  for (var t = 0; t < totalBlocks; t++) {
    // Markov-ish walk: drift back toward the scenario base, plus noise.
    seeing += (params.seeingBase - seeing) * 0.08 + (rng() - 0.5) * 0.45;
    cloud += (params.cloudBase - cloud) * 0.06 + (rng() - 0.5) * 0.22;
    if (storm > 0) storm -= 1;
    else if (rng() < params.stormP) storm = 3 + Math.floor(rng() * 6);
    seeing = clamp(seeing, 0.45, 2.8);
    cloud = clamp(cloud, 0, 1);
    var open = storm === 0 && cloud < 0.85;
    series.push({
      seeing: Math.round(seeing * 100) / 100,
      cloud: Math.round(cloud * 100) / 100,
      open: open
    });
  }
  return series;
}

function quality(seeing, maxSeeing) {
  if (seeing <= maxSeeing) return 1.0;
  var r = maxSeeing / seeing;
  return Math.max(0.15, r * r);
}

/* ---------------- one run (live or headless) ---------------- */
function createRun(scheduler, seed, scenario, totalBlocks) {
  if (SCHEDULERS.indexOf(scheduler) < 0) throw new Error("unknown scheduler: " + scheduler);
  var proposals = generateProposals(seed, scenario, totalBlocks).map(function (p) {
    return Object.assign({}, p, { done: 0, startedTick: null, completed: false, expired: false });
  });
  var weather = weatherSeries(seed, totalBlocks, scenario);
  // Classical roster: each proposal pre-assigned `blocks` consecutive slots
  // in roster order. The allocation is burned whether or not it is usable.
  var roster = [];
  proposals.forEach(function (p) {
    if (!p.too) for (var i = 0; i < p.blocks; i++) roster.push(p.id);
  });

  var run = {
    scheduler: scheduler, seed: seed, scenario: scenario,
    totalBlocks: totalBlocks, tick: 0, proposals: proposals, weather: weather,
    current: null, scienceYield: 0, observedBlocks: 0, weatherLostBlocks: 0,
    idleBlocks: 0, excellentWastedBlocks: 0, tooInjected: 0,
    perPiYield: {}, events: []
  };

  function byId(id) {
    for (var i = 0; i < proposals.length; i++) if (proposals[i].id === id) return proposals[i];
    return null;
  }
  function eligible(tick) {
    return proposals.filter(function (p) {
      return !p.completed && !p.expired && p.arrivalTick <= tick;
    });
  }
  function observatoryScore(p, cond, tick) {
    var perBlock = p.scienceValue / p.blocks;
    var score = perBlock * quality(cond.seeing, p.maxSeeing);
    score += (4 - p.priority) * 1.5;                       // priority
    if (cond.seeing <= 0.8 && p.maxSeeing >= 1.8) score -= 6; // don't burn excellent seeing on lax targets
    if (cond.seeing > p.maxSeeing) score -= (cond.seeing - p.maxSeeing) * 4; // don't waste strict targets in poor seeing
    if (cond.seeing <= p.maxSeeing) score += (1 - Math.abs(p.maxSeeing - cond.seeing) / 2) * 2; // snug fit
    if (p.deadlineTick !== null) {
      var slack = p.deadlineTick - tick;
      score += slack <= 4 ? 30 : slack <= 10 ? 12 : 4;     // deadline urgency
    }
    if (p.too) score += 40;                                // ToO preempts
    var piYield = run.perPiYield[p.pi] || 0;
    score += clamp(6 - piYield / 10, 0, 3);                // mild fairness nudge
    return score;
  }
  function pick(cond, tick) {
    var pool = eligible(tick);
    if (!pool.length) return null;
    if (scheduler === "fifo") {
      pool.sort(function (a, b) { return a.arrivalTick - b.arrivalTick || a.seq - b.seq; });
      return pool[0];
    }
    if (scheduler === "priority") {
      pool.sort(function (a, b) {
        return a.priority - b.priority || a.arrivalTick - b.arrivalTick || a.seq - b.seq;
      });
      return pool[0];
    }
    // observatory: condition-matched queue
    var best = null, bestScore = -Infinity;
    pool.forEach(function (p) {
      var s = observatoryScore(p, cond, tick);
      if (s > bestScore) { bestScore = s; best = p; }
    });
    return best;
  }

  run.injectToo = function () {
    run.tooInjected += 1;
    var p = {
      id: "ToO-" + run.tooInjected,
      seq: 100000 + run.tooInjected,
      pi: "ToO desk",
      target: "Gamma-ray burst afterglow " + run.tooInjected,
      scienceValue: 90, blocks: 3, maxSeeing: 1.4, priority: 1,
      too: true, arrivalTick: run.tick, deadlineTick: run.tick + 12,
      done: 0, startedTick: null, completed: false, expired: false
    };
    proposals.push(p);
    return p;
  };

  run.step = function () {
    if (run.tick >= totalBlocks) return null;
    var tick = run.tick;
    var cond = weather[tick];
    var event = { tick: tick, cond: cond, kind: "idle", proposal: null, message: "" };

    // Expire unstarted ToOs past deadline (count in too_total, not completed).
    proposals.forEach(function (p) {
      if (p.too && !p.completed && !p.expired && p.startedTick === null &&
          p.deadlineTick !== null && tick > p.deadlineTick) {
        p.expired = true;
        run.events.push({ tick: tick, kind: "expired",
          message: p.id + " (" + p.target + ") expired unstarted past its deadline." });
      }
    });
    // Announce ToO arrivals.
    proposals.forEach(function (p) {
      if (p.too && p.arrivalTick === tick && p.id.indexOf("ToO-") !== 0) {
        run.events.push({ tick: tick, kind: "too",
          message: "ToO " + p.id + " arrived: " + p.target + " (deadline block " + p.deadlineTick + ")." });
      }
    });

    if (!cond.open) {
      run.weatherLostBlocks += 1;
      event.kind = "weather";
      event.message = "Dome closed (cloud " + Math.round(cond.cloud * 100) + "%) — block weather-lost" +
        (scheduler === "classical" ? ", classical allocation burned." : ".");
      run.current = null;
    } else if (scheduler === "classical") {
      var assigned = tick < roster.length ? byId(roster[tick]) : null;
      if (!assigned || assigned.completed) {
        run.idleBlocks += 1;
        event.message = "Classical roster has no usable assignment this block — idle, no substitution.";
        run.current = null;
      } else if (cond.seeing > assigned.maxSeeing) {
        run.idleBlocks += 1;
        event.kind = "condition-lost";
        event.proposal = assigned;
        event.message = "Classical slot for " + assigned.id + " (" + assigned.target + ") needs seeing ≤ " +
          assigned.maxSeeing.toFixed(1) + "″, sky offers " + cond.seeing.toFixed(2) +
          "″ — block lost, no substitution.";
        run.current = null;
      } else {
        observe(assigned, cond, tick, event);
      }
    } else {
      var chosen = pick(cond, tick);
      if (!chosen) {
        run.idleBlocks += 1;
        event.message = "Queue empty — telescope idle this block.";
        run.current = null;
      } else {
        if (run.current && run.current !== chosen && !run.current.completed && chosen.too) {
          run.events.push({ tick: tick, kind: "preempt",
            message: "ToO " + chosen.id + " preempts " + run.current.id + " (" + run.current.target +
              ") — its " + run.current.done + "/" + run.current.blocks + " blocks of progress are kept for resumption." });
        }
        observe(chosen, cond, tick, event);
      }
    }

    run.tick += 1;
    return event;
  };

  function observe(p, cond, tick, event) {
    if (p.startedTick === null) p.startedTick = tick;
    p.done += 1;
    run.observedBlocks += 1;
    var gained = (p.scienceValue / p.blocks) * quality(cond.seeing, p.maxSeeing);
    run.scienceYield += gained;
    run.perPiYield[p.pi] = (run.perPiYield[p.pi] || 0) + gained;
    if (cond.seeing <= 0.8 && p.maxSeeing >= 1.8) run.excellentWastedBlocks += 1;
    run.current = p;
    event.kind = "observe";
    event.proposal = p;
    event.message = "Observing " + p.id + " " + p.target + " (" + p.done + "/" + p.blocks +
      ") at seeing " + cond.seeing.toFixed(2) + "″, quality " +
      quality(cond.seeing, p.maxSeeing).toFixed(2) + ", yield +" + gained.toFixed(1) + ".";
    if (p.done >= p.blocks) {
      p.completed = true;
      run.events.push({ tick: tick, kind: "complete",
        message: p.id + " (" + p.target + ") completed for " + p.pi + "." });
    }
  }

  run.metrics = function () {
    var completed = proposals.filter(function (p) { return p.completed; }).length;
    var toos = proposals.filter(function (p) { return p.too; });
    var started = toos.filter(function (p) { return p.startedTick !== null; });
    var yields = Object.keys(run.perPiYield).map(function (k) { return run.perPiYield[k]; });
    var sum = yields.reduce(function (a, b) { return a + b; }, 0);
    var sq = yields.reduce(function (a, b) { return a + b * b; }, 0);
    return {
      scheduler: scheduler, scenario: scenario, seed: seed,
      totalBlocks: totalBlocks,
      observedBlocks: run.observedBlocks,
      weatherLostBlocks: run.weatherLostBlocks,
      idleBlocks: run.idleBlocks,
      proposals: proposals.length,
      completed: completed,
      completionRate: proposals.length ? completed / proposals.length : 0,
      scienceYield: Math.round(run.scienceYield * 10) / 10,
      tooTotal: toos.length,
      tooCompleted: toos.filter(function (p) { return p.completed; }).length,
      tooMeanLatencyBlocks: started.length
        ? Math.round(started.reduce(function (a, p) { return a + (p.startedTick - p.arrivalTick); }, 0) / started.length * 10) / 10
        : null,
      fairnessJain: yields.length && sq > 0 ? Math.round((sum * sum) / (yields.length * sq) * 1000) / 1000 : 0,
      excellentSeeingWastedBlocks: run.excellentWastedBlocks
    };
  };
  return run;
}

function simulate(scheduler, seed, nights, scenario) {
  var run = createRun(scheduler, seed, scenario, nights * BLOCKS_PER_NIGHT);
  while (run.tick < run.totalBlocks) run.step();
  return run.metrics();
}

/* ---------------- browser UI ---------------- */
if (typeof document !== "undefined") {
  var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var els = {};
  ["sky", "loading", "scheduler-toggle", "scenario", "seed", "play", "step", "reset",
   "speed", "too", "ro-night", "ro-block", "ro-seeing", "ro-cloud", "ro-dome",
   "ro-now", "c-yield", "c-completed", "c-weather", "c-observed", "c-idle",
   "c-wasted", "status", "queue", "log", "compare-body"].forEach(function (id) {
    els[id] = document.getElementById(id);
  });

  var state = {
    scheduler: "observatory", scenario: "variable", seed: 42,
    run: null, playing: true, timer: null, lastEvent: null, domeOpenFrac: 1
  };

  /* --- sky canvas --- */
  var ctx = els.sky.getContext("2d");
  var starRng = makeRng(20261213);
  var stars = [];
  for (var i = 0; i < 220; i++) {
    stars.push({ x: starRng(), y: starRng() * 0.72, r: 0.5 + starRng() * 1.4,
                 phase: starRng() * Math.PI * 2, warm: starRng() < 0.25 });
  }
  var clouds = [];
  for (var j = 0; j < 9; j++) {
    clouds.push({ x: starRng(), y: 0.05 + starRng() * 0.4, w: 0.16 + starRng() * 0.22,
                  speed: 0.004 + starRng() * 0.01 });
  }

  function drawSky(now) {
    var W = els.sky.width, H = els.sky.height;
    var cond = state.run && state.run.tick > 0
      ? state.run.weather[Math.min(state.run.tick - 1, state.run.totalBlocks - 1)]
      : { seeing: 1.2, cloud: 0.2, open: true };
    // sky
    var grad = ctx.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0, "#070d1f"); grad.addColorStop(0.75, "#101a33"); grad.addColorStop(1, "#1a2340");
    ctx.fillStyle = grad; ctx.fillRect(0, 0, W, H);
    // moon
    ctx.fillStyle = "#e9e2cc";
    ctx.beginPath(); ctx.arc(W * 0.86, H * 0.14, 17, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#0a1226";
    ctx.beginPath(); ctx.arc(W * 0.86 + 9, H * 0.14 - 5, 15, 0, Math.PI * 2); ctx.fill();
    // stars: worse seeing = bigger, dimmer, blurrier discs; twinkle unless reduced motion
    var blur = 0.5 + cond.seeing * 0.9;
    stars.forEach(function (s) {
      var tw = reducedMotion ? 0.85 : 0.7 + 0.3 * Math.sin(now / 700 + s.phase);
      var alpha = clamp(tw * (1.25 - cond.seeing * 0.28) * (1 - cond.cloud * 0.85), 0.03, 1);
      ctx.fillStyle = s.warm ? "rgba(255,214,150," + alpha + ")" : "rgba(235,240,255," + alpha + ")";
      ctx.beginPath(); ctx.arc(s.x * W, s.y * H, s.r * blur, 0, Math.PI * 2); ctx.fill();
    });
    // target reticle on the current target
    if (state.run && state.run.current && cond.open) {
      var p = state.run.current;
      var hash = 0; for (var k = 0; k < p.id.length; k++) hash = (hash * 31 + p.id.charCodeAt(k)) % 997;
      var tx = W * (0.18 + (hash % 60) / 100), ty = H * (0.12 + (hash % 30) / 100);
      var pulse = reducedMotion ? 14 : 14 + 3 * Math.sin(now / 400);
      ctx.strokeStyle = "rgba(232,179,75,0.9)"; ctx.lineWidth = 1.6;
      ctx.beginPath(); ctx.arc(tx, ty, pulse, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(tx - pulse - 7, ty); ctx.lineTo(tx - pulse + 4, ty);
      ctx.moveTo(tx + pulse - 4, ty); ctx.lineTo(tx + pulse + 7, ty);
      ctx.moveTo(tx, ty - pulse - 7); ctx.lineTo(tx, ty - pulse + 4);
      ctx.moveTo(tx, ty + pulse - 4); ctx.lineTo(tx, ty + pulse + 7);
      ctx.stroke();
      ctx.fillStyle = "#e8b34b"; ctx.font = "13px ui-monospace, monospace";
      ctx.fillText(p.id + " " + p.target, tx + pulse + 10, ty + 4);
      // telescope sight line
      ctx.strokeStyle = "rgba(232,179,75,0.25)"; ctx.setLineDash([4, 6]);
      ctx.beginPath(); ctx.moveTo(W * 0.5, H * 0.72); ctx.lineTo(tx, ty); ctx.stroke();
      ctx.setLineDash([]);
    }
    // clouds drift (frozen under prefers-reduced-motion)
    var cloudAlpha = cond.cloud * 0.75 + (cond.open ? 0 : 0.25);
    clouds.forEach(function (c) {
      if (!reducedMotion) { c.x += c.speed / 60; if (c.x > 1.25) c.x = -0.25; }
      ctx.fillStyle = "rgba(38,48,74," + clamp(cloudAlpha, 0, 0.92) + ")";
      for (var b = 0; b < 4; b++) {
        ctx.beginPath();
        ctx.ellipse((c.x + b * 0.045) * W, (c.y + (b % 2) * 0.018) * H,
                    c.w * W * (0.55 - b * 0.07), 15 + b * 3, 0, 0, Math.PI * 2);
        ctx.fill();
      }
    });
    // horizon ridge
    ctx.fillStyle = "#0a0f1e";
    ctx.beginPath(); ctx.moveTo(0, H);
    ctx.lineTo(0, H * 0.88); ctx.lineTo(W * 0.22, H * 0.83); ctx.lineTo(W * 0.45, H * 0.875);
    ctx.lineTo(W * 0.7, H * 0.835); ctx.lineTo(W, H * 0.885); ctx.lineTo(W, H);
    ctx.closePath(); ctx.fill();
    // dome: slit opens/closes with the weather
    var targetFrac = cond.open ? 1 : 0;
    state.domeOpenFrac += reducedMotion ? (targetFrac - state.domeOpenFrac)
                                        : (targetFrac - state.domeOpenFrac) * 0.06;
    var cx = W * 0.5, baseY = H * 0.93, domeR = H * 0.21;
    ctx.fillStyle = "#232f4d";
    ctx.fillRect(cx - domeR, baseY - domeR * 0.25, domeR * 2, H - (baseY - domeR * 0.25));
    ctx.beginPath(); ctx.arc(cx, baseY - domeR * 0.25, domeR, Math.PI, 0); ctx.fill();
    ctx.strokeStyle = "#3b4a73"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(cx, baseY - domeR * 0.25, domeR, Math.PI, 0); ctx.stroke();
    // slit
    var slitW = domeR * 0.34 * state.domeOpenFrac;
    if (slitW > 2) {
      ctx.fillStyle = "#070d1f";
      ctx.fillRect(cx - slitW / 2, baseY - domeR * 1.22, slitW, domeR * 1.05);
      // telescope tube
      ctx.save();
      ctx.translate(cx, baseY - domeR * 0.3);
      ctx.rotate(-0.62);
      ctx.fillStyle = "#c8cede";
      ctx.fillRect(-7, -domeR * 0.95, 14, domeR * 0.95);
      ctx.fillStyle = "#e8b34b";
      ctx.fillRect(-7, -domeR * 0.95, 14, 7);
      ctx.restore();
    }
    // dome status light: amber observing, red closed
    ctx.fillStyle = cond.open ? "#e8b34b" : "#e07a5f";
    ctx.beginPath(); ctx.arc(cx + domeR * 0.82, baseY - domeR * 0.55, 5, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "rgba(236,229,211,0.85)"; ctx.font = "13px ui-monospace, monospace";
    ctx.fillText(cond.open ? "dome open" : "dome CLOSED — weather", cx + domeR * 0.82 + 10, baseY - domeR * 0.55 + 4);
    if (!reducedMotion) requestAnimationFrame(drawSky);
  }

  /* --- rendering state into words --- */
  function fmt(n, d) { return Number(n).toFixed(d === undefined ? 1 : d); }
  function render() {
    var run = state.run, m = run.metrics();
    var tick = Math.min(run.tick, run.totalBlocks);
    els["ro-night"].textContent = String(Math.min(LIVE_NIGHTS, Math.floor(tick / BLOCKS_PER_NIGHT) + 1));
    els["ro-block"].textContent = String(tick % BLOCKS_PER_NIGHT === 0 && tick > 0 ? BLOCKS_PER_NIGHT : tick % BLOCKS_PER_NIGHT);
    var cond = run.weather[Math.max(0, Math.min(tick - 1, run.totalBlocks - 1))];
    els["ro-seeing"].textContent = tick === 0 ? "—" : fmt(cond.seeing, 2);
    els["ro-cloud"].textContent = tick === 0 ? "—" : Math.round(cond.cloud * 100) + "%";
    els["ro-dome"].textContent = tick === 0 ? "—" : cond.open ? "open" : "CLOSED";
    els["ro-dome"].className = cond.open ? "open" : "closed";
    els["ro-now"].textContent = run.current && !run.current.completed
      ? run.current.id + " " + run.current.target : "—";
    els["c-yield"].textContent = fmt(m.scienceYield);
    els["c-completed"].textContent = m.completed + " / " + m.proposals;
    els["c-weather"].textContent = String(m.weatherLostBlocks);
    els["c-observed"].textContent = String(m.observedBlocks);
    els["c-idle"].textContent = String(m.idleBlocks);
    els["c-wasted"].textContent = String(m.excellentSeeingWastedBlocks);
    if (state.lastEvent) els.status.textContent = state.lastEvent.message;

    var items = run.proposals.slice().sort(function (a, b) {
      if (a.completed !== b.completed) return a.completed ? 1 : -1;
      return a.priority - b.priority || a.arrivalTick - b.arrivalTick;
    }).slice(0, 14);
    els.queue.innerHTML = items.map(function (p) {
      var pct = Math.round((p.done / p.blocks) * 100);
      var badges = (p.too ? ' <span class="badge">ToO</span>' : "") +
        (run.current === p && !p.completed ? ' <span class="badge now">observing</span>' : "") +
        (p.expired ? ' <span class="badge">expired</span>' : "") +
        (p.completed ? ' <span class="badge now">done</span>' : "");
      var when = p.arrivalTick > run.tick ? " · arrives block " + p.arrivalTick : "";
      var deadline = p.deadlineTick !== null ? " · deadline " + p.deadlineTick : "";
      return '<li class="' + (run.current === p && !p.completed ? "current" : p.completed ? "done" : "") + '">' +
        '<div class="row"><span class="target">' + p.id + " · " + p.target + badges + "</span>" +
        '<span class="meta">' + p.done + "/" + p.blocks + " blocks</span></div>" +
        '<div class="meta">PI ' + p.pi + " · priority " + p.priority +
        " · needs seeing ≤ " + fmt(p.maxSeeing) + "″ · value " + fmt(p.scienceValue, 0) + when + deadline + "</div>" +
        '<div class="bar" aria-hidden="true"><i style="width:' + pct + '%"></i></div></li>';
    }).join("");
    if (reducedMotion) drawSky(0);
  }

  function logEvent(tick, message) {
    var li = document.createElement("li");
    li.innerHTML = "<b>block " + tick + "</b> ";
    li.appendChild(document.createTextNode(message));
    els.log.insertBefore(li, els.log.firstChild);
    while (els.log.children.length > 30) els.log.removeChild(els.log.lastChild);
  }

  function renderComparison() {
    var rows = SCHEDULERS.map(function (s) {
      return simulate(s, state.seed, COMPARE_NIGHTS, state.scenario);
    });
    var maxYield = Math.max.apply(null, rows.map(function (r) { return r.scienceYield; }).concat([1]));
    els["compare-body"].innerHTML = rows.map(function (r) {
      return '<tr class="' + (r.scheduler === state.scheduler ? "active" : "") + '">' +
        "<td>" + r.scheduler + "</td>" +
        "<td>" + fmt(r.scienceYield) +
          '<span class="yieldbar" style="width:' + Math.round((r.scienceYield / maxYield) * 100) + '%"></span></td>' +
        "<td>" + r.completed + " / " + r.proposals + "</td>" +
        "<td>" + r.weatherLostBlocks + "</td>" +
        "<td>" + r.excellentSeeingWastedBlocks + "</td>" +
        "<td>" + (r.tooMeanLatencyBlocks === null ? "—" : fmt(r.tooMeanLatencyBlocks)) + "</td></tr>";
    }).join("");
  }

  /* --- run control --- */
  function stopTimer() { if (state.timer) { clearInterval(state.timer); state.timer = null; } }
  function startTimer() {
    stopTimer();
    if (state.playing) state.timer = setInterval(stepOnce, Number(els.speed.value));
  }
  function stepOnce() {
    if (state.run.tick >= state.run.totalBlocks) {
      state.playing = false; els.play.textContent = "Play"; stopTimer();
      var m = state.run.metrics();
      els.status.textContent = "Run complete (" + LIVE_NIGHTS + " nights): science yield " +
        fmt(m.scienceYield) + ", completed " + m.completed + " of " + m.proposals +
        " proposals, " + m.weatherLostBlocks + " weather-lost blocks. Reset or change seed/scheduler to run again.";
      logEvent(state.run.tick, "Run complete. Yield " + fmt(m.scienceYield) + ", completed " +
        m.completed + "/" + m.proposals + ".");
      render();
      return;
    }
    var before = state.run.events.length;
    var event = state.run.step();
    state.lastEvent = event;
    for (var i = before; i < state.run.events.length; i++) {
      logEvent(state.run.events[i].tick, state.run.events[i].message);
    }
    if (event.kind === "weather" || event.kind === "condition-lost") {
      logEvent(event.tick, event.message);
    }
    render();
  }
  function resetRun(keepLog) {
    state.run = createRun(state.scheduler, state.seed, state.scenario,
                          LIVE_NIGHTS * BLOCKS_PER_NIGHT);
    state.lastEvent = null;
    if (!keepLog) els.log.innerHTML = "";
    logEvent(0, "New " + state.scheduler + " run: seed " + state.seed + ", scenario " +
      state.scenario + ", " + LIVE_NIGHTS + " nights × " + BLOCKS_PER_NIGHT + " blocks. In-browser simulation.");
    els.status.textContent = "Ready — " + state.scheduler + " scheduler, " + state.scenario +
      " weather, seed " + state.seed + ".";
    renderComparison();
    render();
    startTimer();
  }
  function setScheduler(name) {
    state.scheduler = name;
    Array.prototype.forEach.call(els["scheduler-toggle"].querySelectorAll("button"), function (b) {
      b.setAttribute("aria-pressed", String(b.getAttribute("data-scheduler") === name));
    });
    resetRun(false);
  }

  els["scheduler-toggle"].addEventListener("click", function (e) {
    var name = e.target.getAttribute && e.target.getAttribute("data-scheduler");
    if (name) setScheduler(name);
  });
  els.scenario.addEventListener("change", function () {
    state.scenario = els.scenario.value; resetRun(false);
  });
  els.seed.addEventListener("change", function () {
    var v = parseInt(els.seed.value, 10);
    state.seed = isNaN(v) || v < 1 ? 42 : v;
    els.seed.value = String(state.seed);
    resetRun(false);
  });
  els.play.addEventListener("click", function () {
    state.playing = !state.playing;
    els.play.textContent = state.playing ? "Pause" : "Play";
    startTimer();
  });
  els.step.addEventListener("click", function () {
    state.playing = false; els.play.textContent = "Play"; stopTimer(); stepOnce();
  });
  els.reset.addEventListener("click", function () { resetRun(false); });
  els.speed.addEventListener("change", startTimer);
  els.too.addEventListener("click", triggerToo);
  function triggerToo() {
    if (state.run.tick >= state.run.totalBlocks) {
      els.status.textContent = "Run is complete — reset before triggering another ToO interrupt.";
      return;
    }
    var p = state.run.injectToo();
    logEvent(state.run.tick, "ToO interrupt triggered: " + p.id + " " + p.target +
      ", deadline block " + p.deadlineTick + "." +
      (state.scheduler === "observatory"
        ? " Observatory scheduler will preempt the current target."
        : " The " + state.scheduler + " scheduler gives it no special preemption."));
    els.status.textContent = "ToO interrupt: " + p.target + " must start by block " + p.deadlineTick + ".";
    render();
  }

  document.addEventListener("keydown", function (e) {
    if (e.target && (e.target.tagName === "INPUT" || e.target.tagName === "SELECT" ||
                     e.target.tagName === "TEXTAREA")) return;
    if (e.key === " ") { e.preventDefault(); els.play.click(); }
    else if (e.key === ".") els.step.click();
    else if (e.key === "t" || e.key === "T") triggerToo();
    else if (e.key === "r" || e.key === "R") resetRun(false);
    else if (["1", "2", "3", "4"].indexOf(e.key) >= 0) setScheduler(SCHEDULERS[Number(e.key) - 1]);
  });

  /* --- boot: loading state until first frame is on screen --- */
  resetRun(false);
  requestAnimationFrame(function () {
    drawSky(performance.now());
    els.loading.hidden = true;
    els.status.textContent = "Simulation running — " + state.scheduler + " scheduler, " +
      state.scenario + " weather, seed " + state.seed + ".";
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    SCHEDULERS: SCHEDULERS, SCENARIOS: SCENARIOS, quality: quality,
    generateProposals: generateProposals, weatherSeries: weatherSeries,
    createRun: createRun, simulate: simulate
  };
}

# TDEmbryo — Manual

TDEmbryo grows TouchDesigner networks by itself.

You give it a **vocabulary** of operator types. It writes a **genome** — a list of
numbers — and reads that genome as instructions: which operators to create, how
to wire them, what to set their parameters to, and which one becomes the picture.
Change one number and you get a different network. Change the master seed and you
get an entirely different one.

It is a port of *Embryo*, a Cartesian Genetic Programming addon originally written
for Grasshopper — <https://github.com/johnharding/Embryo>.

**Everything ends at one operator: `embryoOut`.** Whatever the genome grows — TOPs,
CHOPs, SOPs, POPs, DATs, materials — is resolved into that single TOP. One visual
output, always.

**Contents**

1. [Install](#1-install)
2. [The five-minute tour](#2-the-five-minute-tour)
3. [How it actually works](#3-how-it-actually-works)
4. [The Embryo tab — what gets grown](#4-the-embryo-tab--what-gets-grown)
5. [The Actions tab — what you do](#5-the-actions-tab--what-you-do)
6. [The Setup tab — paths and plumbing](#6-the-setup-tab--paths-and-plumbing)
7. [Combining settings — worked examples](#7-combining-settings--worked-examples)
8. [When something looks wrong](#8-when-something-looks-wrong)
9. [Driving it from Python](#9-driving-it-from-python)
10. [Reference](#10-reference) — every parameter on one page, every generated operator, glossary

**New in 3.0** — Bake, Back, Breed, background Evolve with Motionweight, Drivechop,
Outputres, Maxcookms, bridges (TOP as material, feedback), modulation styles, a GenePool
that keeps your settings, live Knobs, Sources, your own COMPs as genes, your own Evolve
score (Fitnesschop and weights), and bypass-to-disable in the pool. The full list, including what changed for old
genomes, is in [CHANGELOG.md](CHANGELOG.md).

---

## 1. Install

**You need:** TouchDesigner 2025.33070 or compatible, and this folder.

```
TDEmbryo/
├── embryo/                    the engine (11 Python modules)
├── EmbryoExt.py               the bridge between the COMP and the package
└── install_touchdesigner.py   builds the COMP for you
```

That is the complete requirement. Nothing else is needed to run it.

**Steps:**

1. Put the `TDEmbryo` folder anywhere on disk.
2. Open TouchDesigner.
3. Open the textport (`Alt+T` / `Option+T`) and run:

   ```python
   import sys; sys.path.insert(0, '/full/path/to/TDEmbryo')
   import install_touchdesigner as inst
   inst.install()
   ```

4. An `embryo` COMP appears in `/project1`. Select it and look at its parameters —
   four tabs: **Embryo**, **Actions**, **Setup**, **Knobs**.
5. On the **Actions** tab, click **Generate**.

**Setup** → **Embryopath** is filled in for you: the installer knows where it is on
disk and points it at its own folder. You only need to touch it if you move the
files afterwards.

You should see a network of operators appear, ending in `embryoOut`.

> **Re-running the installer is safe.** Existing parameters keep their values and a
> GenePool you have customised is left alone. Only `install(reset_pool=True)`
> restores the stock vocabulary.

---

## 2. The five-minute tour

**Generate** grows a network from **Seed**. Try a few seeds — 1, 2, 3 — and watch
`embryoOut` change completely each time. Each seed is a different creature.

**Randomseed** does the same with a seed picked for you. This is the fastest way to
see what your vocabulary is capable of.

**Mutate** keeps the current network and nudges it. Small change, family resemblance.
Press it repeatedly and you drift.

**Variants** grows a whole batch at once into a grid so you can compare them side by
side — `Variantcount` sets how many, from 1 to 25, nine by default — then **Pick** +
**Pickvariant** keeps the one you like.

**Breed** crosses two cells of the grid (`Pick` and `Pick2`) into one child.

**Back** undoes the last change of genome, up to 20 steps.

**Savedna** writes the current creature to a file so you can bring it back later.

**Bake** turns the current creature into a standalone `.tox` for a show file.

That is the whole tool. Everything below is detail; §7 shows how to combine it.

---

## 3. How it actually works

Understanding these five ideas makes every parameter make sense.

### The GenePool is your vocabulary

Inside the `embryo` COMP is a child COMP called **GenePool**. Whatever operators you
drop in there is what the engine is allowed to build with. A pool of three TOPs makes
small flat networks; a pool with SOPs and a light and a material makes rendered 3D.

Two things to know:

- **The pool nodes are never wired and never cook.** The engine reads each node's type
  — `noiseTOP` from a node called `noise1` — and what you set on it.
- **What you set by hand is kept.** Choose a movie in a `moviefileinTOP`, type a text
  in a `textTOP`, pick a colour: every node grown from it carries that setting, and the
  genome never mutates it — it varies the parameters you left alone. Copied: constant
  values that differ from a freshly created operator, and the text of docked companions
  (a `glslTOP`'s shader, a `rampTOP`'s colour keys). Not copied: expressions and
  references to other operators.

*Example:* drop a `moviefileinTOP` into the GenePool and choose `myclip.mov` on it. Every
`moviefileinTOP` the genome grows plays `myclip.mov`; its speed, crop and so on are still
the genome's to vary — unless you set those by hand too, in which case they are kept.

Duplicates are meaningful: three noiseTOPs in the pool make noise three times as
likely to be drawn — and two `moviefileinTOP`s with different clips are two different
genes, each keeping its own clip.

**Switch a gene off without deleting it:** bypass it in the GenePool. A bypassed pool
operator is left out of the vocabulary; un-bypass it to bring it back. Like any pool edit,
it changes what a saved genome builds (the pool warning says so).

**Your own COMPs are genes too.** Put a COMP in the GenePool with `in`/`out` operators
inside — a glitch, a feedback rig, a whole tool of yours — and every node grown from it
is a **copy with its contents**, wired like one operator:

- its family is its first `out` operator's (an `outTOP` makes it a TOP gene), and its
  `in` operators of that family are its inputs (one `inTOP` = a filter, two = a combiner,
  none = a generator);
- the genome tunes and animates its **custom parameters** only, never TouchDesigner's
  own COMP settings — and a custom parameter you moved off its default is kept, like any
  hand-set value;
- its gene is named `comp:<name>`, so renaming the COMP is a different gene.

*Example:* a `baseCOMP` called `glitch` with `inTOP` → `edgeTOP` → `outTOP` and a
custom float `Amount` driving the edge strength. Each build grows `glitch` copies into the
TOP chain, each with its own `Amount`, some of them animated.

Limits: one family per COMP (`in` operators of another family stay unwired); editing the
COMP's *insides* is not noticed by the pool warning; with `Chopdrive 0` time expressions
inside the COMP keep running. A COMP without an `out` operator (a camera, a light, an
empty base) builds as before: an operator of that type, nothing copied.

**Genomes travel between pools.** Each genome remembers the operator type of every
cell. Built against a changed pool, cells keep their type by name — tested: 23 of 24
cells kept theirs after a pool lost one type and gained another, against 11 of 24 by
index — and the log names any type the pool no longer has. Missing operators are not
added to your pool for you.

**A genome belongs to its pool.** The genes index the pool's operators, so a genome
built under a different pool — an operator added or removed, a setting changed — is a
different network. Every genome remembers a fingerprint of the pool it was last built
with, and when that no longer matches the log says so: *"This genome was grown with a
different GenePool … it builds, but not the network it was saved with."* Expect it
after editing the pool and pulsing Regenerate; it matters most when loading a file.

### The genome is six sets of genes

| genes | decide |
|---|---|
| **function** | which operator type each cell becomes |
| **topology** | where each cell draws its inputs from |
| **metric** | what its parameters are set to |
| **output** | which node becomes the result |
| **route** | how geometry reaches the picture (rendered, or converted) |
| **switches** (`bridge_genes`) | material bridge, modulation styles, feedback bridge — `0` is off |

A whole creature is one list of integers. That is why a single **Seed** reproduces a
network exactly, and why a genome can be saved as a small JSON file.

**The switches start off.** A seed always builds with all three off, so a seed or a
genome saved by 2.x looks exactly as it always did. Only a mutation can turn one on —
Mutate, Variants, Evolve or Breed — so new looks appear as you *breed*, not as you
*browse seeds*. Beside the genes, a genome also records its cells' operator type names
and a fingerprint of its pool (see above); neither is mutated.

### Dead genes are a feature

Not every cell reaches the output. The ones that do not are **neutral genes** — inert
now, but still there, and a later mutation can wire them back in. This is how the
search escapes a dead end: it wanders through changes that do nothing until one of
them suddenly matters.

`Outputmode` decides whether you have them at all (see §4).

### One output, whatever the family

A CHOP has no picture. A SOP has no pixels. TDEmbryo resolves every family into one
image:

- **SOPs and POPs** go through a renderer — a camera, a light, and a geometry COMP
  are created for you, and any **MAT** in the pool is assigned as their material.
- **DATs** are converted.
- **CHOPs** mostly do not become pictures. They become *motion* (below).
- Everything that ends as a TOP is composited together.

`Familymode` controls this (see §4).

### CHOPs animate the rest of the network

This is the part people miss. CHOPs are not there to be seen. The engine builds a
CHOP chain, ends it in a driver called `embryoDrive`, and then rewrites a share of
the network's parameters as *expressions* reading that driver.

So a `noiseTOP`'s period, a transform's rotation, a ramp's phase — all can be moving,
driven by the same CHOP. `Chopdrive` sets how much of the network is animated;
`Maxanimated` caps how many nodes.

If nothing moves, the usual cause is that no CHOP was drawn into the genome at all.
Put at least one CHOP in the pool, and see §8.

---

## 4. The Embryo tab — what gets grown

This tab describes the creature. Change anything here and press **Generate** or
**Regenerate** to see it.

### Seed · int · default 42 · 0–9999

The master seed. One integer determines the entire network. The same seed with the
same GenePool always rebuilds exactly the same thing.

*Use it:* step through seeds to survey what your pool can do.

### Nodecount · int · default 24 · 1–120

How many genome cells to grow, before repair and converge nodes are added. Roughly
"how big is the creature".

**One rule worth knowing:** the engine guarantees every distinct type in your pool
one slot. If `Nodecount` is lower than the number of distinct types, the leftovers
*never appear at all* — and if the one that misses out is your only CHOP, nothing
animates. The log warns you when this happens. Keep `Nodecount` at or above your
pool's distinct-type count.

*Small (6–12):* simple, readable results. *Large (30+):* dense and slow.

### Optionalinputs · float · default 0.75 · 0–1

The chance that a filter which *could* run with no input gets wired up anyway.
Higher means deeper chains; lower means more short, independent branches.

### Assignmetrics · toggle · default on

Whether metric genes are applied to operator parameters. Turn it **off** and every
operator keeps its factory defaults — useful to see the raw topology the genome
built, with no parameter noise on top.

### Debug · toggle · default on

Print build progress to the textport: what was created, wired, repaired, converged,
which parameters got animated. Turn it off for quiet operation — but turn it back on
the moment something looks wrong, because the warnings are genuinely informative.

### Genepool · string · default `GenePool`

Name of the child COMP holding your vocabulary. Change it only if you keep several
pools and want to switch between them.

### Levelsback · int · default 4 · 0–24

How far back along the genome a cell may reach for its inputs, counted in earlier cells
**of the same family**: at `1` a TOP takes its input from the nearest earlier TOP, however
many CHOPs or SOPs sit between them. This is the classic CGP *levels-back* parameter.

**`0` means unlimited, and that is worse, not better.** With no limit, early cells
get wired into everything and the tail of the genome is starved — measured, cell 0
had a fan-out of 79 while cells 22–23 had none. A small window spreads connections
evenly through the graph. Leave it around 4 unless you are experimenting.

### Chopdrive · float · default 0.35 · 0–1

The share of mutated parameters that become CHOP-driven **expressions** instead of
fixed values. This is how the CHOP branch animates the whole network.

- `0` — nothing animates; a still image.
- `0.35` — about a third of tuned parameters move.
- `1` — everything that can move, moves.

*Note:* `Evolve` holds the animation still while it scores, without touching this value
(see §5). A `Chopdrive 0` network is still — and so is a Bake of it.

#### Modulation styles

By default every animated parameter follows its channel in a straight line across its
whole range. Once a genome's **modulation-style** gene has been switched on by a mutation
(seeds and older genomes start with it off, so they keep their exact motion; `Bridgechance`
does not affect it), each animated parameter instead gets:

- **a shape** — linear, eased (slow then sudden), root (sudden then slow), stepped (jumps
  between 2–4 values), gate (snaps between two values at a threshold), inverted,
  rectified (bounces) or wrapped (keeps cycling round);
- **a depth** — mostly subtle (as little as 8% of its range), sometimes wide, centred on
  the value its metric gene tuned, and never outside the parameter's range;
- **a gesture** — the animated parameters share 1–3 channels, so they move *together*
  instead of each on its own.

The geometry's spin is styled the same way: a stepped turn, a gated flip or a gentle
sway instead of always a full ±180° rotation, on the gesture's own channels.

The converge combiners also get their own genes, so they no longer animate the same
parameter (`crossTOP` `tx`/`ty`) in every build.

### Drivechop · CHOP · default empty

Your own CHOP, merged into the drive: audio analysis, MIDI, an LFO bank. Its channels
are folded into −1…1 like the generated ones and take their share of the animated
parameters, so the whole network reacts to it. With a pool that has no CHOPs at all,
your CHOP drives the network on its own.

- Point it at a CHOP **outside** the Embryo COMP (a bare sibling name or a full path).
- It takes effect on the next build: pulse **Regenerate** after changing it.
- One value per channel is used. A 512-sample spectrum contributes one moving value, not
  512 bands — for per-band control, give it one channel per band (e.g. an analysis CHOP).
- It is a setting, not part of the genome: a saved genome does not remember it.
- If the CHOP is later deleted or renamed, the network keeps running (its channels read
  as 0) and TouchDesigner flags the broken path on `embryoDriveIn`.

**Audio recipe** (one channel per band): `audiofileinCHOP` (or `audiodeviceinCHOP`) →
three `audiofilterCHOP`s (lowpass 200 Hz, bandpass 1 kHz, highpass 4 kHz) → an
`analyzeCHOP` on `rmspower` after each → a `mathCHOP` gain per band so typical values
sit around 0.5 → a `selectCHOP` per band keeping `chan1` renamed to `low` / `mid` /
`high` → `mergeCHOP` → `nullCHOP`. Point Drivechop at that null. Values above 1 are
folded back by the drive, so a too-high gain reads as jitter rather than as a jump.

### Sources · string · default empty

Your own operators outside the Embryo COMP — a webcam, a render of your scene, a Kinect,
a text DAT — offered to the genome as **inputs** it may wire into the network, like any
generated node. Space-separated sibling names or full paths:

```
videodevin1 myscene_render ../audio/spectrum
```

- Each becomes an `embryoIn_N` select operator (TOP, CHOP, SOP, POP or DAT) inside the
  COMP; a wire cannot cross the COMP boundary.
- A Source is always within reach of the cells of its family, whatever `Levelsback`
  says — the classic CGP *program input* — so the genome uses it often.
- An unused Source stays out of the picture: it is not merged in as a loose end.
- It is a setting, not part of the genome: pulse **Regenerate** after changing it, and a
  saved genome does not remember it. Setting it changes which wires a seed draws.
- Do not feed `embryoOut` back into a Source: that is a cook loop.

### Knobcount, Knob1–Knob8 · Knobs tab · default 0 / 0.5 · 0–8 / 0–1

Live controls in the CHOP drive. `Knobcount 3` adds channels `knob1`…`knob3`
(`embryoKnobs`) to the drive, and they take their share of the animated parameters like
the generated CHOPs and `Drivechop` do. Turning a knob moves every parameter bound to it,
right away — 0 to 1 sweeps each one across its whole modulation range.

- Change `Knobcount`, then **Regenerate**. Moving a knob needs no rebuild.
- `0` (the default) adds nothing, so every genome builds as before.
- Map a MIDI controller to `Knob1`–`Knob8` for hands-on performance.
- A **Bake** keeps them: the baked COMP gets its own Knobs page.
- To see what a knob moves, look for parameter expressions reading `'knob1'` etc.

### Maxanimated · int · default 0 · 0–60

A cap on how many **nodes** may be animated — not parameters, nodes, so an animated
node moves properly rather than having one parameter of three twitching.

`0` means no cap. Genome cells are always given the budget before the engine's own
scaffolding, so a tight cap animates *your* operators.

The geometry's spin (`embryoGeo` `rx`/`ry`) is extra and not counted: at `Maxanimated 2`
you get two animated cells plus the spin. `Chopdrive 0` stops the spin too.

### Outputmode · menu · default `converge`

How the final image is chosen. This is the most consequential setting on the tab.

**`converge`** — every loose end is merged together. Nothing is wasted, the whole
genome contributes, and the picture is usually busy. Because everything is connected,
*any* mutation disturbs the whole merge tree, so small changes are not small.

**`select`** — an output gene *picks* one node per family and the rest are left as
neutral genes: inert, but reachable by a later mutation. Fewer live operators (~18
against ~38 in one measurement), cheaper to cook, and mutation becomes *controllable*
— a small mutation makes a small change, measured 57× quieter than converge.

Select mode skips output candidates that look blank, but it judges them **before**
the metric genes set their parameters. A chain that looked fine on defaults can still
end up flat, so expect the occasional empty result; one Mutate usually moves past it.

**Which to use:** converge for immediate visual richness, select for evolution and
for control. They want different mutation rates — see `Mutaterate` in §5.

### Removedead · toggle · default off

In select mode only: actually delete the neutral genes rather than leaving them
inert. **Leave this off** unless you want a clean network to read — deleting neutral
genes throws away the raw material that makes evolution work.

### Familymode · menu · default `render`

How non-TOP families reach the single output.

**`render`** — SOPs and POPs are sent through a real render pipeline: a geometry COMP,
a camera framed on the geometry, a light, and any MAT from the pool assigned as the
material (including textures, where the material accepts them). This is the one that
produces 3D-looking results.

**`convert`** — as above, but the genome may also choose to convert geometry straight
to a TOP instead of rendering it, bypassing the camera. More variety, less coherence.
The CHOP drive may also be drawn: its channels become bands screened over the picture
(lighten only), so they tint and animate it without ever covering it.

**`separate`** — leave other families as unconnected branches. They still exist and
still animate, they simply do not reach the picture. Useful for inspection.

### Maxcookms · float · default 0 (off) · 0–100

A watchdog for live work. Twenty frames after each build, any generated node that is
still cooking **every frame** and costs more than this many milliseconds of CPU is
bypassed, with a warning naming it; the pulsed Evolve never keeps such a genome.

- Only per-frame cost counts: a node that cooks once (a movie's first load, a static
  heavy noise) costs nothing per frame and is left alone.
- Cook time is inclusive — a node pulling a slow input reports the input's time too —
  so only the most upstream slow node in a chain is blamed.
- **CPU only.** TouchDesigner reports 0 GPU cook time here, so heavy GPU work is not seen.
- Off by default: a timing depends on the machine and its load, and the same seed
  should always build the same network.

### Bridgechance · float · default 0.5 · 0–1

Bridges connect families *before* the final composite. The first one: **a generated TOP
becomes the material of the rendered geometry.**

- If your GenePool has a MAT, that MAT is used, exactly as before — the pool comes first.
- If it has none, the engine may insert one (`embryoBridgeMat`: a phong, PBR or constant
  MAT) and put a generated TOP in its **colour map**, so the image is the surface.

The second bridge is **feedback**: the TOP chain runs through a damped loop
(`embryoFeedback` → fade → slight zoom/turn → `embryoTrail`, a lighten-*maximum* of the
new frame over the faded old one) for trails, smears and tunnels. Maximum can never
exceed its brightest input and every old frame fades, so it cannot white out; the loop
runs in 16-bit float so a fading ghost really reaches black.

Every genome starts with its bridges **off** — seeds and genomes saved by older versions
look exactly as they always did. Only a mutation (Mutate, Variants, Evolve, Breed) can
switch a bridge on, and then with probability `Bridgechance`. `0` never inserts one.

**How the two chances work together.** Each mutation re-rolls each bridge switch with
probability `Mutaterate` (or `Variantrate` for Variants). A switched gene carries a fixed
dice value, and at every build the bridge appears when that value is below
`Bridgechance`. So `Bridgechance` is a live knob on the *current* genome:

- `1` + **Regenerate** — shows every bridge the genome has switched on.
- `0` + **Regenerate** — hides them all; the genes are kept, nothing is lost.
- `0.5` — about half of the switched bridges appear.

The material bridge needs rendered geometry: a SOP or POP in the network, `Familymode`
`render` or `convert`, and no MAT in the pool. The feedback bridge needs only TOPs.

### Outputres · width × height · default 1280 × 720

The size of `embryoOut` and of the render feeding it: 1920 × 1080 for a show, 1080 × 1080
for a square post, 1080 × 1920 for vertical video. Pulse **Regenerate** after changing it.

The camera frames the geometry against whichever side of the frame is narrower, so a
very wide or very tall output does not clip it, and the variant thumbnails keep the same
shape. With a **Non-Commercial** TouchDesigner licence every TOP is capped at
1280 × 1280: a larger request still builds, TouchDesigner scales it down and warns.

### Metricrange · float · default 10 · 0.1–50

A symmetric bound on mutated parameter values: `-10 … +10` by default. The original
Grasshopper engine exposed exactly this as `Interval(-10, 10)`.

Each value is drawn within the parameter's own slider range, and Metricrange can only
**narrow** that range, never widen it. Most TouchDesigner sliders already end within ±10,
so values above 10 rarely change anything (measured: 10 and 50 gave identical networks).

Counts that must stay sane — how many copies, how many divisions — keep their own
hard limits regardless, so raising this will not produce a 500-segment sphere.

*Lower it* (0.5–2) for restraint; that is where this setting has a visible effect.

---

## 5. The Actions tab — what you do

Buttons that make something happen, and the settings that shape them.

### Generate · pulse

Grow a new network from **Seed**. Destroys the previous one first.

### Regenerate · pulse

Rebuild the **current genome** without changing it. Use this after editing the
GenePool, or after changing a parameter on the Embryo tab, to see the effect on the
creature you already have.

### Randomseed · pulse

Roll a new master **Seed** and grow it. The fastest way to survey your vocabulary.

### Mutate · pulse · rate = `Mutaterate`

Perturb the current genome and rebuild it. The parent genome is untouched; you get a
child.

The two kinds of gene behave differently, and this is deliberate:

- **Structural genes** (function, topology, output, route) are **replaced** outright.
  There is no "nearby" operator type — gene 41 and gene 42 may select completely
  unrelated nodes, so drifting them would be meaningless.
- **Metric genes** (parameter values) **drift** by a small amount and reflect at the
  boundaries. This is what makes tuning — and hill-climbing — possible at all.

Mutating an **output or route gene is the highest-leverage change available**: it can
swap in an entire sub-graph that was until then dead, without touching a single wire.

### Bake · pulse

Copies the current network into a standalone COMP next to the Embryo COMP — no engine,
no tags, no neutral genes, with an `out1` connector — and saves it as a `.tox` in a
`baked` folder beside the project. Drop that `.tox` into any show file.

- **A bake is the genome of that moment.** Generate or Mutate afterwards and the Embryo
  COMP shows something else; the bake keeps what you baked (its comment names it).
- **Same network, its own clock.** With the animation still (`Chopdrive 0`) the bake
  matches the original pixel for pixel. Animating, it is the same creature but not
  frame-locked: LFOs and lag CHOPs keep their own state and advance only when cooked.
  Bake resets them on both sides together two frames after copying, so they start in
  step; two copies that are not cooked the same way (one on screen, one not) drift
  apart in phase over time.
- **`Chopdrive 0` bakes a still image**, because it builds one.
- Floats are stored to 6 significant digits by TouchDesigner's copy.

### Back · pulse

Return to the genome before the current one, and again, up to 20 steps. Every change
of genome is a step — Generate, Randomseed, Mutate, Pickvariant, Breed, Loaddna — while
a batch counts as one: Evolve and RankSeeds add a single step, and Variants adds none,
since it ends where it started. Regenerating the same genome is not a step. The history
lives in `embryoHistory`, so it survives saving the project and reloading the code.

### Mutaterate · float · default 0.15 · 0–1

Per-gene probability of mutation. At `0.1`, roughly one gene in ten changes.

**Pair it with `Outputmode`** — measured over three seeds, 15 steps:

| Outputmode | rate | mean gain |
|---|---|---|
| converge | 0.10 | **+0.515** |
| select | 0.10 | +0.225 |
| select | 0.25 | +0.559 |
| select | 0.50 | +0.592 |

Converge climbs *faster* at the same rate, because most of select's mutations are
neutral and never reach the score. **Use converge around 0.1, or select at 0.3–0.5.**

### Evolve · pulse

Hill climbing. For `Evolvesteps` generations: mutate the current best, build it,
score the image, and keep the result only if it scored **better**.

**The pulse runs it one step every few frames**, so TouchDesigner keeps drawing — expect
the frame rate to dip while each candidate is built. Each step prints a line to the
textport; **pulse Evolve again to stop** and keep the best so far. Building something
yourself while it runs (Generate, Mutate…) stops it and keeps your build. From script,
`E.Evolve()` is the same search in one blocking call; `E.evolve_result` holds what the
last pulsed run did.

**Scoring** samples the output on a 16×16 grid and weighs contrast (0.35), detail
(0.30), entropy (0.20) and colour (0.15). Exposure *multiplies* that rather than
adding to it — so a black or blown-out frame collapses to nearly zero, while a flat
grey earns nothing for being "well exposed".

**It holds the animation still while it scores** (at `Motionweight` 0). With
`Chopdrive` at 0.35 the same network scores anywhere in 0.4330–0.4683 depending on
where the CHOP happens to be that frame; compare two genomes across that and the
animation's phase decides the winner as often as the genome does. Your `Chopdrive`
value is never changed — the engine treats it as 0 internally — and the winner is
built with your animation.

**The metric is not taste.** It rewards busy, contrasty, colourful images. Use it to
escape a dull region quickly, then go back to choosing by eye.

### Motionweight · float · default 0 · 0–1

How much the pulsed Evolve rewards **motion**. Above 0, each candidate is left
animating and sampled twice, ten frames apart; the score blends the still-image score
with how much the picture changed (`1` = motion only). Measured on one genome: 0.0
with the animation still, 0.53 animating. Only the pulse can do this — a scripted
`Evolve()` runs in one frame, where nothing moves.

### Evolvemode · menu · default `hillclimb` — and Population · int · default 8 · 2–32

How the pulsed Evolve searches.

**`hillclimb`** — one genome, improved step by step: mutate it, keep the child if it
scores better. Quick, but it follows the first good direction it finds and can settle on
one look.

**`population`** — Galapagos-style. `Population` genomes at a time, `Evolvesteps`
**generations** long:

1. Generation 1 is your genome plus `Population − 1` mutations of it (by `Mutaterate`;
   raise it for a more varied start).
2. Each genome is built and scored in turn — the same score as hill climb: the image,
   your `Fitnesschop`, plus motion with `Motionweight`.
3. The next generation keeps the best genome unchanged (so a run never ends worse than it
   started) and fills the rest with children: each child crosses two parents, each the
   winner of a three-way tournament, then mutates by `Mutaterate`.

Several different looks stay alive at once and crossover combines their parts, so it is
less tied to its starting direction. It is not guaranteed to score higher: measured on one
start genome with the same 21 builds, hill climb reached 0.364 and population 0.054; an
earlier population run reached 0.262 in 16 builds. Searches are random — compare a few
runs before judging.

- **Cost:** `Population × Evolvesteps` builds (the kept best is not rebuilt): 8 × 10 is
  about 72 builds, like a 72-step hill climb. TouchDesigner keeps drawing throughout.
- Pulse **Evolve** again to stop; the best so far is kept. **Back** returns to where you
  started in one step.
- The textport prints `gen 2/10 #3/8: score (best …)` per genome.
- Only the pulse has it; the scripted `E.Evolve()` is a hill climb.

### Fitnesschop · CHOP · default empty

**Your own score.** The pulsed Evolve reads the first channel of this CHOP after each
candidate builds and keeps the candidate if the value went **up**. Anything you can compute
can be the goal: brightness, the amount of red, motion in one region, how well the image
follows the music.

*Example — evolve towards a brighter picture:* `selectTOP` (Top: `embryo/embryoOut`) →
`monochromeTOP` → `analyzeTOP` (Operation: Average) → `toptoCHOP`. Point Fitnesschop at
the `toptoCHOP`. Only the **first** channel is read, and a `toptoCHOP` gives `r g b a`:
the monochrome step makes `r` the brightness. (Leave it out and you score the amount of
red instead — measured that way, Evolve climbed from 0.008 to 0.071 in 8 steps, and the
winner reproduced 0.071.)

- The CHOP is cooked on every frame while a candidate settles, so a `toptoCHOP` (which
  hands back the previous frame) has caught up when it is read.
- `Motionweight` still blends in motion on top of your score.
- Only the pulse uses it; the scripted `E.Evolve()`, Variants and RankSeeds score the
  image.
- Empty = the built-in image score.

### Wcontrast, Wdetail, Wentropy, Wcolour · float · 0.35 / 0.30 / 0.20 / 0.15 · 0–1

The weights of the built-in image score (Evolve, Variants, RankSeeds, `E.Score()`).
Only their proportions matter. `Wcolour 1` and the others 0 hunts for colour;
`Wdetail 1` for fine texture. The defaults are the score as it always was.

### Evolvesteps · int · default 20 · 1–200

How many hill-climbing steps — or, in `population` mode, how many generations. Each step builds and scores a whole network — roughly
100 ms of work. The pulse spreads the steps over frames, so you watch the search and can
stop it; the scripted `E.Evolve()` does them all in one frame, and 200 steps there is a
20–40 second freeze. **20–30 is a good start.**

### Variants · pulse

Grow `Variantcount` genomes and render each into one cell of a thumbnail grid.

The grid is the TOP named **`embryoVariants`**, inside the **`embryoBrowser`** COMP —
*not* `embryoOut`. Open it in a viewer, or float it in its own pane, and leave it
there. The `embryoBrowser` node tile also shows it, so you can find it without going
inside.

Cells are numbered **0, 1, 2 across the top row**, with the number on a dark strip
above each thumbnail.

### Variantcount · int · default 9 · 1–25

How many variants the grid shows, from 1 to 25. The grid is laid out as squarely as
the count allows: nine gives 3×3, six gives 3×2, four gives 2×2. A build costs about a
second per variant, so the count is also how long you wait.

### Variantrate · float · default 0.35 · 0–1

Where the variants come from.

- **Above 0** — each is a mutation of the **current genome**. This is *"more like
  this one"*, and it is what makes the browser a breeding tool.
- **`0`** — each is an independent random seed. This is *"show me something else
  entirely"*.

### Pick · int · default 0 · 0–24 · and Pickvariant · pulse

Set **Pick** to the number on the cell you want, then pulse **Pickvariant**. That
genome becomes the current one and is expressed immediately, so `embryoOut` shows it
full size.

**The loop:** pulse Variants → read the number on the cell you like → set Pick →
pulse Pickvariant → pulse Variants again. With `Variantrate` above zero the new batch
are children of what you just picked, so the grid walks toward what you keep choosing.

### Pick2 · int · default 1 · 0–24 · and Breed · pulse

Like two cells? Set **Pick** to one and **Pick2** to the other, then pulse **Breed**.
Each gene of the child comes from one parent or the other at random, so it mixes their
operators, wiring and parameters. The child becomes the current genome; pulse Variants
to see its children. Pick and Pick2 must name two different cells.

> The thumbnails are **still frames**. If you need to know whether a variant *moves*,
> pick it and watch `embryoOut`. (An animated grid was built and removed: capturing
> motion means letting each variant run while it is sampled, which at nine cells made
> a build take 45 seconds instead of 10.)

### Clearnet · pulse

Destroy every generated operator. The GenePool, the browser and your parameters are
left alone — only the creature is removed.

---

## 6. The Setup tab — paths and plumbing

Nothing here changes what gets grown.

### Embryopath · folder

The folder that **contains** the `embryo` package — the `TDEmbryo` folder itself, not
the `embryo` folder inside it. This is put on Python's path so the engine can be
imported.

**The installer fills this in**, using its own location on disk, so it is normally
already correct. Fix it by hand only if you move the files. Left empty it falls back
to `project.folder`, which is right only when your `.toe` sits beside the package.

### Dnafolder · folder

Where **Savedna** writes. Every save creates a **new** file here — this is a library,
not a single slot. Empty means a `dna` folder beside the project.

### Dnafile · file

The genome last saved or loaded. **Set for you** — you do not normally type in it.
Load DNA opens a browser rather than reading this.

### Savedna · pulse

Write the current genome to a new JSON file in `Dnafolder`. The name carries the time
and the genome's identity — its seed when it has one, or the operation that produced
it:

```
embryo_20260823-200523_seed3219.json
embryo_20260823-200443_mutate.json
embryo_20260823-200443_mutate-2.json      ← two saves in the same second
```

So the folder listing reads chronologically without opening anything.

### Loaddna · pulse

Open a file browser at your genome folder, filtered to `.json`. Pick a file and it is
expressed immediately. Cancelling changes nothing.

> A genome reproduces the same network only against the **same GenePool**. The
> function genes index that vocabulary, so a genome saved under a different pool
> gives you a valid but different network.

### Reloadcode · pulse

Re-import the `embryo` package after editing the Python on disk, without restarting
TouchDesigner. **You only need this if you are editing the engine's source.**

One quirk: a change to the *list of modules to reload* only takes effect on the
second pulse, because the package's `__init__` is reloaded last.

---

## 7. Combining settings — worked examples

The settings are simple one by one; the results come from how they combine. First the
pairs that depend on each other, then complete workflows you can follow step by step.

### Settings that work in pairs

| if you change… | also look at… | because |
|---|---|---|
| the GenePool | `Nodecount` | every distinct type needs a slot; fewer cells than types leaves some out |
| `Outputmode` | `Mutaterate` | converge climbs at ~0.1; select needs 0.3–0.5 (table in §5) |
| `Chopdrive` | `Maxanimated`, the CHOPs in the pool | Chopdrive picks *how many* parameters move; the CHOPs decide *how* they move; Maxanimated caps the nodes |
| `Drivechop` | `Chopdrive` | your CHOP only reaches the parameters Chopdrive animates; at 0 it drives nothing |
| `Motionweight` | `Chopdrive` | with nothing animated there is no motion to reward |
| `Bridgechance` | `Familymode`, MATs in the pool | the material bridge needs rendered geometry and a pool without MATs |
| `Variantrate` | Pick / Breed | above 0 the grid is children of the current genome; at 0 it is unrelated seeds |
| `Maxcookms` | Evolve | the pulsed Evolve never keeps a genome the watchdog had to cut |
| `Outputres` | frame rate, licence | every pixel is rendered; Non-Commercial caps TOPs at 1280 × 1280 |

### Example 1 — survey a new GenePool

You have filled the pool with eight TOPs, two SOPs and two CHOPs (12 distinct types).

| setting | value |
|---|---|
| `Nodecount` | 16 (≥ 12) |
| `Outputmode` | `converge` |
| `Variantrate` | `0` |

Pulse **Variants**: nine unrelated seeds side by side. Repeat a few times. If every cell
is dark or flat, the pool lacks generators — add a `noiseTOP` or `rampTOP`.

### Example 2 — breed by eye

The main loop of TDEmbryo.

1. `Variantrate 0.35`, `Variantcount 9`.
2. **Variants** → the cell you like is 4 → `Pick 4` → **Pickvariant**.
3. **Variants** again: nine children of cell 4.
4. Two good ones, 2 and 7? `Pick 2`, `Pick2 7` → **Breed**. The child mixes their genes.
5. Went wrong? **Back** returns to the previous genome, up to 20 steps.
6. **Savedna** when it is worth keeping.

As you breed, the switches start turning on: some children get trails, a texture on the
geometry, or styled motion. That is new in 3.0 and only happens through mutation.

### Example 3 — fine-tune without changing the structure

You like the operators and the wiring; only the values feel wrong.

| setting | value |
|---|---|
| `Outputmode` | `select` (small mutations make small changes) |

From the textport:

```python
E = op('/project1/embryo')
E.Mutate(0.2, mutate_function=False, mutate_topology=False, mutate_outputs=False)
```

Only the parameter values drift. Repeat, and use **Back** to undo a step you dislike.
`mutate_outputs=False` also keeps the bridge switches as they are.

### Example 4 — let the machine search for something that moves

| setting | value |
|---|---|
| `Outputmode` | `converge` |
| `Mutaterate` | `0.1` |
| `Chopdrive` | `0.35` or more |
| `Motionweight` | `0.4` |
| `Evolvesteps` | `30` |
| `Maxcookms` | `8` (optional: skip heavy candidates) |

Pulse **Evolve**. Each step prints a line; pulse **Evolve** again to stop early and keep
the best so far. Motionweight 0 would rank still images only; 1 ranks motion only.
The score rewards busy, colourful images — use it to escape a dull genome, then return to
Example 2.

### Example 5 — audio-reactive

1. Build the audio chain from §4 *Drivechop* (three bands → `low`, `mid`, `high` → null).
2. Set:

   | setting | value |
   |---|---|
   | `Drivechop` | the null, e.g. `audio_bands` |
   | `Chopdrive` | `0.5` |
   | `Maxanimated` | `8` (fewer, clearer movers) |

3. **Regenerate**. The textport lists which parameters got animated.
4. Too jittery? Mutate until the modulation-style switch turns on: depths become mostly
   subtle and parameters move in gestures. Or remove the CHOPs from the pool, so only
   your audio drives the network.

### Example 6 — use your own clip as the surface of 3D

1. In the GenePool: a `moviefileinTOP` with your clip, a `sphereSOP` or `boxSOP`, no MAT.
2. `Familymode render`, `Bridgechance 1`.
3. **Variants** and **Breed** until a child shows the clip on the geometry. The log says
   *"Bridge: inserted … so a generated TOP textures the geometry."*
4. `Bridgechance 0` + **Regenerate** compares the same genome without the bridge.

Which TOP lands in the colour map comes from the genome, so the clip is one candidate
among the generated TOPs, not a guarantee.

### Example 7 — vertical video for social

| setting | value |
|---|---|
| `Outputres` | `1080 × 1920` |

**Regenerate**. The camera frames against the narrow side and the thumbnails turn
portrait. For a square post use `1080 × 1080`.

### Example 8 — a still for print

| setting | value |
|---|---|
| `Chopdrive` | `0` |
| `Outputres` | as large as your licence allows |

**Regenerate**. Time expressions are frozen at zero, so the same genome always gives the
same picture. Save `embryoOut` from its viewer, or **Bake** it.

### Example 9 — from studio to show

1. Find the genome (Examples 2–5) and **Savedna**.
2. Set `Outputres` to the show size, and `Maxcookms 8` to cut any node that costs too
   much per frame. Regenerate and check the frame rate.
3. **Bake**. A `.tox` lands in `baked/` beside the project, and a COMP with an `out1`
   appears next to the Embryo COMP.
4. In the show file, drop in the `.tox` and wire `out1`. No engine, no Python needed.

A genome built with a `Drivechop` bakes its `embryoDriveIn` select CHOP too. Its CHOP
path is relative (`../audio_bands`), so in another file point its **CHOPs** parameter at
the show's audio CHOP.

### Example 10 — play it live with knobs and a camera

| setting | value |
|---|---|
| `Sources` | `videodevin1` (your camera TOP, next to the Embryo COMP) |
| `Knobcount` | `4` |
| `Chopdrive` | `0.5` |

**Regenerate**, then Variants and Breed until the camera shows up in the picture in a way
you like (`embryoIn_0`'s wires show where it goes). Map `Knob1`–`Knob4` to a MIDI
controller: each knob now moves its share of the network live. **Bake** when it is ready;
the bake has its own knobs.

### Example 11 — your own tool as a gene

1. In the GenePool, make a `baseCOMP` called `glitch`: `inTOP` → your effect → `outTOP`,
   with a custom parameter or two driving the effect.
2. **Regenerate** and Variants: `glitch` copies appear in the TOP chains, each with its
   own parameter values.
3. Too many? Duplicates weight the pool, so add more of the other operators — or bypass
   `glitch` in the pool to switch it off for a while.

### Quick moves

- **More motion:** raise `Chopdrive` and `Maxanimated`; add CHOP types to the pool.
- **Calmer motion:** mutate until the modulation-style switch is on, or lower `Maxanimated`.
- **Still:** `Chopdrive 0`.
- **New vocabulary, same creature:** edit the GenePool → **Regenerate**.
- **Undo:** **Back**.
- **Start over:** `Variantrate 0` → **Variants**.

---

## 8. When something looks wrong

**Nothing animates.**
Three causes, in order of likelihood. (1) No CHOP was drawn into the genome — check
that `Nodecount` is at least your pool's distinct-type count, and that a CHOP is in
the pool. (2) `Chopdrive` is 0. (3) `Maxanimated` is set very low.

**The output is black, or a flat colour.**
Often a genuine dead end for that seed — press **Randomseed**. If *every* seed is
flat, your pool is probably all filters and no generators: add a `noiseTOP`, a
`rampTOP`, a source.

**Red errors on the GenePool operators.**
Expected. Pool nodes are deliberately unwired, so filters complain about having no
input. They never cook and never affect the result. `allowCooking = False` on the
GenePool COMP silences the display if it bothers you.

**A generated operator is red.**
The engine runs a healing pass — it bypasses any generated node still reporting an
error, up to two passes, and says so in the log. Some operators simply cannot accept
what the genome fed them (a `booleanSOP` needs closed manifolds, for example). A
bypassed node passes its input through and the network survives.

**I put a movie in the GenePool and it plays the default.**
Fixed in 3.0: settings you change on a pool operator are copied (§3). Still seeing
`Banana.tif`? Pulse **Regenerate** after choosing the clip, and check the code is 3.0
(pulse **Reloadcode**, or re-run the installer).

**It stopped moving.**
Check `Chopdrive` first — at 0 the build is deliberately still. Then the causes under
*Nothing animates*. A Bake of a still network is still too.

**My Bake looks different from the Embryo COMP.**
Compare its comment (it names the seed) with the current genome: a bake keeps the
genome of the moment you pressed it. If the genome is the same, the difference is
animation *phase* — see Bake in §5.

**"This genome was grown with a different GenePool".**
You changed the pool since the genome was saved or last built. It still builds, but not
the same network. The warning shows once: that build adopts the new pool, and a Savedna
afterwards stores it. To get the original network back, restore the pool and load the
file again.

**The frame rate collapsed after a Generate.**
A grown node is heavy every frame (a big blur, a high-resolution noise, a dense SOP).
Set `Maxcookms` to 5–10 and Regenerate: the culprit is bypassed and named in the log.
GPU-heavy nodes are not seen by it — lower `Outputres` instead.

**A Source or a pool operator I just added does nothing.**
Sources are read at build time: pulse **Regenerate**. A bypassed pool operator is left out
on purpose. A COMP in the pool needs an `out` operator inside to be a gene of its own.

**Back does nothing.**
History holds changes of genome only. Regenerate and Variants are not steps, and after
20 steps the oldest is dropped.

**"Nodecount is N but the pool has M distinct types."**
Exactly what it says: `M − N` types can never appear. Raise `Nodecount`.

**I edited the Python and nothing changed.**
Pulse **Reloadcode**. If you changed which modules get reloaded, pulse it twice.

**Evolve seems to do nothing in select mode.**
Raise `Mutaterate` to 0.3–0.5. See the table in §5.

---

## 9. Driving it from Python

Everything on the tabs is available from the textport. The extension is promoted, so
`op('/project1/embryo').Method()` works directly.

```python
E = op('/project1/embryo')

E.GenerateNetwork(seed=42, node_count=24)
E.Regenerate()
E.Mutate(0.2)                        # keyword args pass through:
E.Mutate(0.2, mutate_topology=False) #   tune parameters, keep the wiring
E.Mutate(0.2, mutate_function=False, mutate_topology=False,
         mutate_metrics=True, mutate_outputs=False)  # values only, switches kept
E.Crossover(other_genome)            # breed two genomes (DNA, dict, JSON, DAT or path)
E.Resize(32)                         # grow/trim the genome, keeping its existing genes
E.Back()                             # the previous genome (same as the Back pulse)
E.ClearNetwork()

E.Score()                            # metrics dict for the current output
E.ScoreGenome(genome)                # build a genome, then score it
E.Evolve(generations=20, rate=0.3)   # blocking: returns start/best/history
E.StartEvolve()                      # the pulse: background; call again to stop
E.evolve_result                      # what the last background run did
E.RankSeeds(range(1, 50))            # score a range, express the winner

E.Variants(count=9, rate=0.35)       # returns [(index, score), ...]
E.PickVariant(4)
E.Breed(2, 5)                        # cross variants 2 and 5
E.VariantGrid                        # the embryoVariants TOP

E.SaveDNA()                          # new file in the library
E.SaveDNA(path='/tmp/one.json')      # one specific file
E.LoadDNA(path=...)                  # silent, scriptable
E.LoadDNAInteractive()               # opens the browser
E.DNALibrary()                       # saved genomes, newest first

E.Dna                                # the current genome object
E.Out                                # the embryoOut TOP
E.Stats                              # what the last build did
E.OutputResolution                   # (width, height) from Outputres

comp, path = E.Bake()                # standalone COMP + .tox in baked/
E.Bake(path='/tmp/show_piece.tox')   # or a .tox of your choosing
```

**A small script — rank 50 seeds, cross the best two, keep the child:**

```python
E = op('/project1/embryo')
ranked = E.RankSeeds(range(1, 51))      # [(seed, score, metrics), ...], best first
(s1, _, _), (s2, _, _) = ranked[:2]
second = E.GenerateNetwork(seed=s2)     # returns the genome
E.GenerateNetwork(seed=s1)
E.Crossover(second)                     # child of the two best seeds, now expressed
E.SaveDNA()
```

---

## 10. Reference

**Operators the engine creates.** All are tagged, so `Clearnet` removes exactly
them and nothing of yours.

| name | what it is |
|---|---|
| `embryoNode_*` | the genome cells — your vocabulary, instantiated |
| `embryoGen_*` | generators injected to feed starved inputs |
| `embryoConverge_*` | the merge tree that resolves loose ends |
| `embryoStage_*` | one per family, collecting that family's loose ends |
| `embryoDrive` | the CHOP that animates the network |
| `embryoGeo`, `embryoCam`, `embryoLight`, `embryoRender` | the render path for geometry |
| `embryoOut` | **the output** |
| `embryoBrowser` | the variant browser (not tagged — survives Clearnet) |
| `embryoDna` | the current genome, as JSON you can read |
| `embryoHistory` | the last 20 genomes, newest last, for **Back** |
| `embryoFeedback`, `embryoTrailFade`, `embryoTrailDrift`, `embryoTrail` | the feedback bridge (only when on) |
| `embryoBridgeMat` | the material bridge's MAT (only when on) |
| `embryoDriveIn`, `embryoDriveMerge` | your `Drivechop`, pulled in and merged into the drive (only when set) |
| `embryoKnobs` | `Knob1`…`KnobN` as drive channels (only when `Knobcount` > 0) |
| `embryoIn_N` | your `Sources`, pulled in as genome inputs (only when set) |

**Every parameter on one page.** Details in §4–§6.

| tab | parameter | type · default · range | in one line |
|---|---|---|---|
| Embryo | `Seed` | int · 42 · 0–9999 | the whole network from one number |
| Embryo | `Nodecount` | int · 24 · 1–120 | genome size; keep ≥ distinct pool types |
| Embryo | `Optionalinputs` | float · 0.75 · 0–1 | chance an optional input gets wired: deeper chains |
| Embryo | `Chopdrive` | float · 0.35 · 0–1 | share of tuned parameters that animate; 0 = still |
| Embryo | `Drivechop` | CHOP · empty | your CHOP merged into the drive |
| Embryo | `Sources` | string · empty | your operators as genome inputs |
| Embryo | `Maxcookms` | float · 0 (off) · 0–100 | bypass nodes costing more CPU ms per frame |
| Embryo | `Bridgechance` | float · 0.5 · 0–1 | how many switched-on bridges appear |
| Embryo | `Outputres` | W × H · 1280 × 720 | output and render size |
| Embryo | `Maxanimated` | int · 0 (no cap) · 0–60 | cap on animated nodes (geometry spin not counted) |
| Embryo | `Outputmode` | menu · converge | converge everything, or select one node per family |
| Embryo | `Familymode` | menu · render | render, convert, or separate non-TOP families |
| Embryo | `Removedead` | toggle · off | select mode: delete neutral genes |
| Embryo | `Levelsback` | int · 4 · 0–24 | how far back a cell may take inputs, in same-family cells |
| Embryo | `Assignmetrics` | toggle · on | apply parameter genes (off = factory defaults) |
| Embryo | `Metricrange` | float · 10 · 0.1–50 | narrows tuned values; below 10 is where it shows |
| Embryo | `Debug` | toggle · on | build log in the textport |
| Embryo | `Genepool` | string · GenePool | the vocabulary COMP |
| Actions | Generate · Regenerate · Randomseed · Mutate | pulses | grow from Seed · rebuild · new seed · mutate |
| Actions | Back · Bake · Clearnet | pulses | previous genome · standalone .tox · delete the network |
| Actions | `Mutaterate` | float · 0.15 · 0–1 | per-gene mutation chance |
| Actions | Evolve | pulse | background hill climb; pulse again to stop |
| Actions | `Evolvemode` | menu · hillclimb | hill climb, or a population with crossover |
| Actions | `Population` | int · 8 · 2–32 | genomes per generation (population mode) |
| Actions | `Motionweight` | float · 0 · 0–1 | how much Evolve rewards motion |
| Actions | `Fitnesschop` | CHOP · empty | your own score for Evolve; higher is better |
| Actions | `Wcontrast` `Wdetail` `Wentropy` `Wcolour` | float · 0.35 / 0.30 / 0.20 / 0.15 | weights of the image score |
| Knobs | `Knobcount` | int · 0 · 0–8 | how many knobs join the drive |
| Knobs | `Knob1`…`Knob8` | float · 0.5 · 0–1 | live controls |
| Actions | `Evolvesteps` | int · 20 · 1–200 | hill-climb steps, or generations |
| Actions | Variants | pulse | grow a grid of genomes |
| Actions | `Variantcount` | int · 9 · 1–25 | cells in the grid |
| Actions | `Variantrate` | float · 0.35 · 0–1 | children of the current genome; 0 = random seeds |
| Actions | `Pick` + Pickvariant | int · 0 · 0–24 | keep a cell |
| Actions | `Pick2` + Breed | int · 1 · 0–24 | cross Pick and Pick2 |
| Setup | `Embryopath` | folder | folder holding the `embryo` package |
| Setup | `Dnafolder` | folder | where Savedna writes (empty: `dna/` beside the project) |
| Setup | `Dnafile` | file | last saved/loaded genome (set for you) |
| Setup | Savedna · Loaddna · Reloadcode | pulses | save · load · re-import the code |

**Glossary.**

- **Genome / DNA** — the list of integers that describes one network.
- **Cell** — one slot of the genome; it becomes one operator.
- **Gene** — one integer in the genome: a type, a wire, a value, an output, a route or a switch.
- **GenePool** — the COMP whose operators are the vocabulary.
- **Neutral gene** — a cell that does not reach the output; inert until a mutation wires it in.
- **Mutation** — a random change to some genes; produces a child, the parent is kept.
- **Crossover / Breed** — a child taking each gene from one of two parents.
- **Drive** — `embryoDrive`, the CHOP whose channels animate parameters.
- **Bridge** — a connection between families before the final composite (TOP as material, feedback).
- **Switch** — a genome gene that turns a 3.0 feature on; 0 = off, and seeds start at 0.
- **Bake** — a frozen, engine-free copy of the current network, saved as a `.tox`.

**Files.** `embryo/` — the engine. `EmbryoExt.py` — the bridge, loaded into a DAT.
`install_touchdesigner.py` — the installer.

**Tested against** TouchDesigner 2025.33070 on macOS.

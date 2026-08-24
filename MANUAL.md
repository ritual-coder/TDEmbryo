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
   three tabs: **Embryo**, **Actions**, **Setup**.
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

**Savedna** writes the current creature to a file so you can bring it back later.

That is the whole tool. Everything below is detail.

---

## 3. How it actually works

Understanding these five ideas makes every parameter make sense.

### The GenePool is your vocabulary

Inside the `embryo` COMP is a child COMP called **GenePool**. Whatever operators you
drop in there is what the engine is allowed to build with. A pool of three TOPs makes
small flat networks; a pool with SOPs and a light and a material makes rendered 3D.

Two things surprise people:

- **The pool nodes are never wired and never cook.** They exist only to name *types*.
  The engine reads `noiseTOP` from a node called `noise1` and forgets the node.
- **Their parameters are ignored.** A `moviefileinTOP` in the pool with your movie
  selected still produces a *default* `moviefileinTOP` in the network. The pool
  carries types, not settings.

Duplicates are meaningful: three noiseTOPs in the pool make noise three times as
likely to be drawn.

### The genome is five sets of genes

| genes | decide |
|---|---|
| **function** | which operator type each cell becomes |
| **topology** | where each cell draws its inputs from |
| **metric** | what its parameters are set to |
| **output** | which node becomes the result |
| **route** | how geometry reaches the picture (rendered, or converted) |

A whole creature is one list of integers. That is why a single **Seed** reproduces a
network exactly, and why a genome can be saved as a small JSON file.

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
Put at least one CHOP in the pool, and see §7.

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

How far back along the genome a cell may reach for its inputs. This is the classic
CGP *levels-back* parameter.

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

*Note:* `Evolve` temporarily forces this to 0 while it runs, then restores it (see §5).

### Maxanimated · int · default 0 · 0–60

A cap on how many **nodes** may be animated — not parameters, nodes, so an animated
node moves properly rather than having one parameter of three twitching.

`0` means no cap. Genome cells are always given the budget before the engine's own
scaffolding, so a tight cap animates *your* operators.

### Outputmode · menu · default `converge`

How the final image is chosen. This is the most consequential setting on the tab.

**`converge`** — every loose end is merged together. Nothing is wasted, the whole
genome contributes, and the picture is usually busy. Because everything is connected,
*any* mutation disturbs the whole merge tree, so small changes are not small.

**`select`** — an output gene *picks* one node per family and the rest are left as
neutral genes: inert, but reachable by a later mutation. Fewer live operators (~18
against ~38 in one measurement), cheaper to cook, and mutation becomes *controllable*
— a small mutation makes a small change, measured 57× quieter than converge.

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

**`separate`** — leave other families as unconnected branches. They still exist and
still animate, they simply do not reach the picture. Useful for inspection.

### Metricrange · float · default 10 · 0.1–50

The symmetric bound on mutated parameter values: `-10 … +10` by default. The original
Grasshopper engine exposed exactly this as `Interval(-10, 10)`.

Counts that must stay sane — how many copies, how many divisions — keep their own
hard limits regardless, so raising this will not produce a 500-segment sphere.

*Raise it* for wilder parameter values, *lower it* for restraint.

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

**Scoring** samples the output on a 16×16 grid and weighs contrast (0.35), detail
(0.30), entropy (0.20) and colour (0.15). Exposure *multiplies* that rather than
adding to it — so a black or blown-out frame collapses to nearly zero, while a flat
grey earns nothing for being "well exposed".

**It freezes the animation while it runs.** With `Chopdrive` at 0.35 the same network
scores anywhere in 0.4330–0.4683 depending on where the CHOP happens to be that
frame. Compare two genomes across that and the animation's phase decides the winner
as often as the genome does. The drive is restored afterwards, and the winner is
re-expressed *after* the restore so what you are left looking at animates normally.

**The metric is not taste.** It rewards busy, contrasty, colourful images. Use it to
escape a dull region quickly, then go back to choosing by eye.

### Evolvesteps · int · default 20 · 1–200

How many hill-climbing steps. Each step builds and scores a whole network — roughly
100 ms — and nothing is shown until the run finishes. **20–30 is comfortable**; 200
is a 20–40 second freeze.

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

## 7. Recipes

**Survey what your pool can do**
`Nodecount` ≥ your distinct-type count → press **Randomseed** ten times.

**Find something you like, then refine it**
**Variants** (`Variantrate 0.35`) → read the number → **Pick** → **Pickvariant** →
**Variants** again. Repeat. Then **Savedna**.

**Start over completely**
`Variantrate 0` → **Variants**. A batch of unrelated seeds instead of relatives.

**Get out of a dull region fast**
**Evolve** with `Evolvesteps 20`. Then go back to picking by eye.

**Tune parameters without rewiring**
From the textport: `op('/project1/embryo').Mutate(0.2, mutate_topology=False)`.

**Make it move more**
Raise `Chopdrive`; raise `Maxanimated`; add more CHOP types to the pool. A drive with
one channel moves every parameter in lockstep — more CHOP types give independent
motion.

**Make it still**
`Chopdrive 0`.

**Change the vocabulary mid-session**
Edit the GenePool, then **Regenerate** — same genome, new vocabulary.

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
Expected, and a real limitation. The pool carries operator *types*, not their
settings — see §3. There is currently no way to pin a specific file to a pool entry.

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
E.Crossover(other_genome)            # breed two genomes
E.ClearNetwork()

E.Score()                            # metrics dict for the current output
E.Evolve(generations=20, rate=0.3)   # returns start/best/history
E.RankSeeds(range(1, 50))            # score a range, express the winner

E.Variants(count=9, rate=0.35)       # returns [(index, score), ...]
E.PickVariant(4)
E.VariantGrid                        # the embryoVariants TOP

E.SaveDNA()                          # new file in the library
E.SaveDNA(path='/tmp/one.json')      # one specific file
E.LoadDNA(path=...)                  # silent, scriptable
E.LoadDNAInteractive()               # opens the browser
E.DNALibrary()                       # saved genomes, newest first

E.Dna                                # the current genome object
E.Out                                # the embryoOut TOP
E.Stats                              # what the last build did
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

**Files.** `embryo/` — the engine. `EmbryoExt.py` — the bridge, loaded into a DAT.
`install_touchdesigner.py` — the installer.

**Tested against** TouchDesigner 2025.33070 on macOS.

# Changelog

## 3.0.0 "Symbiosis" — 2026-12-01

Your own operators, tools and controls now grow together with the generated network:
Sources, your COMPs as genes, live Knobs, your own Evolve score, a population Evolve, and
Bake to take the result into a show.

### Breaking

- **Removed API:** `Evolve(express_best=...)` (Evolve now always leaves the best genome
  expressed), `MetricAssigner(mutate_toggles=...)` and `DNA.random()`.
- **Some saved genomes look different:**
  - A GenePool holding a **bypassed** operator, or a COMP with an `out` operator inside,
    now reads differently (the first is left out, the second becomes a whole-COMP gene);
    the pool warning flags it. Pools with neither are unaffected.
  - `Familymode render` now always renders POPs. Before, a route gene could rasterise
    them straight to a TOP, which is meant to happen in `convert` mode only.
  - `Chopdrive 0` is now a true still image: no geometry spin, no forced CHOP
    timeslice, and stock time expressions (e.g. `noiseSOP`'s `tz = absTime.seconds`)
    are frozen at their time-zero value, so the same seed rebuilds identically.
- **Evolve no longer edits your `Chopdrive`** to hold the animation still; it uses an internal flag.
- **DNA format 5** (adds `bridge_genes`). Older genomes load unchanged, with bridges off;
  TDEmbryo 2.x cannot read format 5 files.
  - In `Outputmode select`, materials are no longer pruned as neutral genes, so the
    assigned MAT is live (not bypassed) and its parameters are tuned.
- **Re-installing rewrites the `parexec` DAT** with TDEmbryo's own pulse dispatcher.

### Fixed

- **The GenePool keeps your settings.** A `moviefileinTOP` with your clip used to come
  out as TD's default (`Banana.tif`). Every node grown from a pool operator now copies
  the constant values you changed on it (clip, text, colour, speed…) and the genome never
  mutates them. Two pool operators of one type with different settings stay two genes.
  A pool you never customised copies nothing, so its results are unchanged.
- `Familymode convert`: a drawn CHOP no longer blacks out the frame. It was a few
  pixels of data in a corner of an opaque 1280x720 image laid `over` the picture; it is
  now the drive, remapped to 0..0.5 and screened over the picture as bands. Rasterised
  POP and DAT layers are screened too, since their alpha is data, not coverage.
- Variants no longer replaces the current genome with the last variant.
- Evolve's animation freeze now really freezes (it used to keep the geometry spinning,
  so scores depended on the frame).
- No cook dependency loop when the pool holds operators that read another node through a
  parameter (`toptoCHOP`, `selectCHOP`, `selectTOP`, ...): the CHOP drive no longer
  animates nodes it depends on.
- Batch operations (Variants, Evolve, RankSeeds) no longer print every build's log.
- A variant that produces no image now blanks its grid cell instead of keeping the
  previous batch's thumbnail.
- Genome files with fewer output or route genes than expected now load.
- `LoadDNA()` with nothing to load says so instead of naming a file that never existed.
- A stale `Embryopath` (moved repo, shared `.toe`) falls back to the project folder.
- Reloadcode re-initialises every Embryo COMP in the project, not only its own; the others
  used to keep running the old engine on the new code and fail on their next build.
- The installer no longer depends on the wording of TouchDesigner's DAT template.

### Added

- **Population Evolve:** `Evolvemode population` breeds `Population` genomes per generation
  (best kept unchanged, tournament parents, crossover, mutation) for `Evolvesteps`
  generations, in the background like the hill climb. Hill climb stays the default.

- **Knobs:** `Knobcount` and `Knob1`–`Knob8` (new Knobs tab) join the CHOP drive as live
  controls: a knob moves every parameter bound to it, with no rebuild. Bakes keep them.
  Off at 0, the default.
- **Sources:** your own TOPs, CHOPs, SOPs, POPs and DATs outside the COMP become genome
  inputs (`embryoIn_N`), always within reach like CGP program inputs; unused ones stay
  out of the picture.
- **Your COMPs as genes:** a GenePool COMP with `in`/`out` operators inside grows as a copy
  with its contents (gene `comp:<name>`); the genome tunes its custom parameters only and
  keeps the ones you set. A COMP without an `out` operator builds as before.
- **Fitnesschop:** the pulsed Evolve can maximise any CHOP channel you build; it is cooked
  every frame while a candidate settles, so a one-frame-late `toptoCHOP` is not misread.
- **Score weights:** `Wcontrast`, `Wdetail`, `Wentropy`, `Wcolour` (defaults = the old score).
- **Bypass a GenePool operator** to leave it out of the vocabulary without deleting it.

- **Bake:** copy the current network into a standalone COMP (no engine, tags or neutral
  genes, with an `out1`) and save it as a `.tox` in `baked/`. Stateful operators (LFOs,
  lag, feedback) are reset on both sides two frames later so the copy starts in step.
- **Evolve runs in the background:** the pulse takes one step every few frames, so
  TouchDesigner keeps drawing; pulse again to stop. `E.Evolve()` stays the blocking
  scripted version.
- **Motionweight:** the pulsed Evolve can reward motion (each candidate sampled twice,
  ten frames apart).
- **Maxcookms:** an opt-in watchdog that bypasses nodes costing more than a CPU budget
  every frame (CPU only — GPU time is not reported).
- **Feedback bridge:** the TOP chain through a damped, float feedback loop for trails;
  off until a mutation switches it on, like the other bridges.
- **Portable genomes:** each genome records its cells' operator types and resolves them
  by name against a changed pool (23 of 24 cells kept, against 11 by index, in testing).
- **Docked companions are copied from the pool:** a `glslTOP` keeps your shader, a
  `rampTOP` your colour keys.
- **Back:** a pulse that returns to the previous genome, up to 20 steps (kept in
  `embryoHistory`, so it survives saves and reloads). Evolve and RankSeeds count as one
  step, Variants as none.
- **Pool warning:** every genome now records a fingerprint of its GenePool (types and
  hand-set settings). Building it against a different pool logs a warning instead of
  silently producing a different network.
- **Modulation styles:** once a mutation switches a genome's style gene on, each animated
  parameter gets a shape (linear, eased, root, stepped, gate, inverted, rectified,
  wrapped), a depth around its tuned value (mostly subtle, sometimes wide, never out of
  range) and joins a gesture of parameters sharing 1–3 channels; the geometry spin is
  styled too and turns on the gesture's channels. Seeds and older genomes
  keep their exact motion until then. Styled genomes also give each converge combiner its
  own gene — before, every one had 0.5 and so tuned/animated the same parameters
  (`crossTOP` `tx`/`ty`) in every build.
- **Bridges, starting with TOP as material:** when the pool has no MAT, a mutated genome
  may insert `embryoBridgeMat` with a generated TOP in its colour map, so the image
  becomes the surface of the geometry. Controlled by `Bridgechance` (default 0.5). Every
  genome starts with bridges off, so seeds and saved genomes keep their exact look until
  a mutation switches one on. A MAT in the pool still takes priority.
- **Outputres:** set the output size (default 1280 × 720, as before). The camera now
  frames against the narrower side of the frame (a ~5:1 output clipped the geometry in
  8 of 10 seeds before, 0 after), and variant thumbnails keep the output's aspect.
- **Drivechop:** point it at your own CHOP (audio analysis, MIDI, LFOs) and its channels
  are merged into the drive, animating the network alongside the generated CHOPs — or
  alone, if the pool has none. New nodes `embryoDriveIn` / `embryoDriveMerge`, only when set.
- Drive expressions read a missing channel as 0 (`(op('embryoDrive')['x'] or 0)`), so a
  deleted or renamed Drivechop no longer turns the network red with `None * float`.
- **Breed:** set `Pick` and `Pick2` to two variant cells and pulse `Breed` to cross
  them; the child becomes the current genome. Also `Embryo.Breed(a, b)` from script.
- Tests that run without TouchDesigner: `python3 -m unittest discover -s tests`.

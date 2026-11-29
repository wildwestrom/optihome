import Lean

open Lean.Parser.Command in
/-- `lemma` is `theorem` for plumbing: a step the next line needs, not a claim the spec makes. -/
macro (name := lemmaCmd) mods:declModifiers "lemma " id:declId sig:declSig val:declVal :
    command => `(command| $mods:declModifiers theorem $id $sig $val)

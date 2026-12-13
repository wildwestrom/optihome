import Spec.Lemma
import Spec.Outcome

/-- Default maximum number of ranked candidates checked against live listings during a single search. -/
def liveScanCap : Nat := 10

/-- The result of checking a single housing candidate against active live listings. -/
inductive LiveCheckStatus where
  /-- The candidate has at least one matching active live listing. -/
  | live
  /-- The candidate was confirmed to have zero matching active live listings. -/
  | noListings
  /-- The live-listing lookup failed due to a transient error, so listing availability could not be determined. -/
  | lookupFailed
  deriving BEq, DecidableEq, Repr

/-- The outcome of scanning ranked housing candidates against active live listings. -/
structure LiveVerificationResult where
  /-- Candidates checked and confirmed to have at least one matching active live listing, in ranked order. -/
  verified : List Candidate
  /-- Candidates whose live-listing lookup failed transiently and that remain in the pool without counting toward the verified minimum, in ranked order. -/
  unverified : List Candidate
  /-- Remaining candidates not checked because the scan reached the minimum verified target or the scan cap, in ranked order. -/
  unchecked : List Candidate
  /-- Total number of candidates checked against live listings during the scan, including transient lookup failures. -/
  scannedCount : Nat
  deriving BEq, DecidableEq, Repr

private def verifyLiveListingsLoop
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev : List Candidate)
    (unverifiedRev : List Candidate)
    (scanned : Nat) :
    List Candidate → LiveVerificationResult
  | [] =>
    { verified := verifiedRev.reverse
    , unverified := unverifiedRev.reverse
    , unchecked := []
    , scannedCount := scanned }
  | c :: rest =>
    if verifiedRev.length ≥ minC || scanned ≥ scanCap then
      { verified := verifiedRev.reverse
      , unverified := unverifiedRev.reverse
      , unchecked := c :: rest
      , scannedCount := scanned }
    else
      match checkLiveListing c with
      | .live =>
        verifyLiveListingsLoop checkLiveListing minC scanCap (c :: verifiedRev) unverifiedRev (scanned + 1) rest
      | .noListings =>
        verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev (scanned + 1) rest
      | .lookupFailed =>
        verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev (c :: unverifiedRev) (scanned + 1) rest

/-- Scans ranked candidates against active live listings up to a scan cap, stopping early once the minimum number of verified candidates is found, dropping confirmed empty candidates, and keeping transient lookup failures as unverified while still counting them toward the scan cap. The function `checkLiveListing` is a stand-in for the shell's live-listing lookup. -/
def verifyLiveListings
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) : LiveVerificationResult :=
  verifyLiveListingsLoop checkLiveListing minC scanCap [] [] 0 candidates

private lemma verifyLiveListingsLoop_scannedCount_le
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hscanned : scanned ≤ scanCap) :
    (verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev scanned candidates).scannedCount ≤ scanCap := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    simpa [verifyLiveListingsLoop] using hscanned
  | cons c rest ih =>
    unfold verifyLiveListingsLoop
    split
    · simpa using hscanned
    · rename_i hnot
      have hlt : scanned < scanCap := by
        simp only [Bool.or_eq_true, decide_eq_true_eq, not_or] at hnot
        omega
      cases checkLiveListing c with
      | live => exact ih (c :: verifiedRev) unverifiedRev (scanned + 1) (by omega)
      | noListings => exact ih verifiedRev unverifiedRev (scanned + 1) (by omega)
      | lookupFailed => exact ih verifiedRev (c :: unverifiedRev) (scanned + 1) (by omega)

theorem verifyLiveListings_neverExceedsScanCap
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) :
    (verifyLiveListings checkLiveListing minC scanCap candidates).scannedCount ≤ scanCap :=
  verifyLiveListingsLoop_scannedCount_le checkLiveListing minC scanCap [] [] 0 candidates (Nat.zero_le _)

private lemma verifyLiveListingsLoop_verified_length_le
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hlen : verifiedRev.length ≤ minC) :
    (verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev scanned candidates).verified.length ≤ minC := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    simpa [verifyLiveListingsLoop] using hlen
  | cons c rest ih =>
    unfold verifyLiveListingsLoop
    split
    · simpa using hlen
    · rename_i hnot
      have hlt : verifiedRev.length < minC := by
        simp only [Bool.or_eq_true, decide_eq_true_eq, not_or] at hnot
        omega
      cases checkLiveListing c with
      | live => exact ih (c :: verifiedRev) unverifiedRev (scanned + 1) (by simp; omega)
      | noListings => exact ih verifiedRev unverifiedRev (scanned + 1) hlen
      | lookupFailed => exact ih verifiedRev (c :: unverifiedRev) (scanned + 1) hlen

theorem verifyLiveListings_stopsAtMinCandidates
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) :
    (verifyLiveListings checkLiveListing minC scanCap candidates).verified.length ≤ minC :=
  verifyLiveListingsLoop_verified_length_le checkLiveListing minC scanCap [] [] 0 candidates (Nat.zero_le _)

private lemma verifyLiveListingsLoop_everyVerifiedIsLive
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hacc : ∀ c ∈ verifiedRev, checkLiveListing c = LiveCheckStatus.live) :
    ∀ c ∈ (verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev scanned candidates).verified,
      checkLiveListing c = LiveCheckStatus.live := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    intro c hc
    simp only [verifyLiveListingsLoop, List.mem_reverse] at hc
    exact hacc c hc
  | cons hd tl ih =>
    unfold verifyLiveListingsLoop
    split
    · intro c hc
      simp only [List.mem_reverse] at hc
      exact hacc c hc
    · cases hstatus : checkLiveListing hd with
      | live =>
        apply ih (hd :: verifiedRev) unverifiedRev (scanned + 1)
        intro c hc
        simp only [List.mem_cons] at hc
        rcases hc with rfl | htl
        · exact hstatus
        · exact hacc c htl
      | noListings => exact ih verifiedRev unverifiedRev (scanned + 1) hacc
      | lookupFailed => exact ih verifiedRev (hd :: unverifiedRev) (scanned + 1) hacc

theorem verifyLiveListings_everyVerifiedIsLive
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) :
    ∀ c ∈ (verifyLiveListings checkLiveListing minC scanCap candidates).verified,
      checkLiveListing c = LiveCheckStatus.live :=
  verifyLiveListingsLoop_everyVerifiedIsLive checkLiveListing minC scanCap [] [] 0 candidates
    (fun _ h => nomatch h)

private lemma verifyLiveListingsLoop_everyUnverifiedFailedLookup
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hacc : ∀ c ∈ unverifiedRev, checkLiveListing c = LiveCheckStatus.lookupFailed) :
    ∀ c ∈ (verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev scanned candidates).unverified,
      checkLiveListing c = LiveCheckStatus.lookupFailed := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    intro c hc
    simp only [verifyLiveListingsLoop, List.mem_reverse] at hc
    exact hacc c hc
  | cons hd tl ih =>
    unfold verifyLiveListingsLoop
    split
    · intro c hc
      simp only [List.mem_reverse] at hc
      exact hacc c hc
    · cases hstatus : checkLiveListing hd with
      | live => exact ih (hd :: verifiedRev) unverifiedRev (scanned + 1) hacc
      | noListings => exact ih verifiedRev unverifiedRev (scanned + 1) hacc
      | lookupFailed =>
        apply ih verifiedRev (hd :: unverifiedRev) (scanned + 1)
        intro c hc
        simp only [List.mem_cons] at hc
        rcases hc with rfl | htl
        · exact hstatus
        · exact hacc c htl

theorem verifyLiveListings_everyUnverifiedFailedLookup
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) :
    ∀ c ∈ (verifyLiveListings checkLiveListing minC scanCap candidates).unverified,
      checkLiveListing c = LiveCheckStatus.lookupFailed :=
  verifyLiveListingsLoop_everyUnverifiedFailedLookup checkLiveListing minC scanCap [] [] 0 candidates
    (fun _ h => nomatch h)

private lemma verifyLiveListingsLoop_shortfallOnlyAtCapOrExhaustion
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hscanned : scanned ≤ scanCap) :
    let res := verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev scanned candidates
    res.verified.length < minC → res.scannedCount = scanCap ∨ res.unchecked = [] := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    dsimp only [verifyLiveListingsLoop]
    intro _
    exact Or.inr rfl
  | cons c rest ih =>
    dsimp only [verifyLiveListingsLoop]
    split
    · rename_i hstop
      intro hlt
      simp only [List.length_reverse] at hlt
      simp only [Bool.or_eq_true, decide_eq_true_eq] at hstop
      rcases hstop with hmin | hcap
      · omega
      · exact Or.inl (by dsimp; omega)
    · rename_i hnot
      have hltCap : scanned < scanCap := by
        simp only [Bool.or_eq_true, decide_eq_true_eq, not_or] at hnot
        omega
      cases checkLiveListing c with
      | live => exact ih (c :: verifiedRev) unverifiedRev (scanned + 1) (by omega)
      | noListings => exact ih verifiedRev unverifiedRev (scanned + 1) (by omega)
      | lookupFailed => exact ih verifiedRev (c :: unverifiedRev) (scanned + 1) (by omega)

theorem verifyLiveListings_shortfallOnlyAtCapOrExhaustion
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListings checkLiveListing minC scanCap candidates
    res.verified.length < minC → res.scannedCount = scanCap ∨ res.unchecked = [] :=
  verifyLiveListingsLoop_shortfallOnlyAtCapOrExhaustion checkLiveListing minC scanCap [] [] 0 candidates
    (Nat.zero_le _)

private lemma verifyLiveListingsLoop_partitionCount
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev scanned candidates
    res.scannedCount + res.unchecked.length = scanned + candidates.length := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    simp [verifyLiveListingsLoop]
  | cons c rest ih =>
    dsimp only [verifyLiveListingsLoop]
    split
    · simp
    · cases checkLiveListing c with
      | live =>
        have h := ih (c :: verifiedRev) unverifiedRev (scanned + 1)
        dsimp at h
        simp only [List.length_cons]
        omega
      | noListings =>
        have h := ih verifiedRev unverifiedRev (scanned + 1)
        dsimp at h
        simp only [List.length_cons]
        omega
      | lookupFailed =>
        have h := ih verifiedRev (c :: unverifiedRev) (scanned + 1)
        dsimp at h
        simp only [List.length_cons]
        omega

theorem verifyLiveListings_preservesExactPartition
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListings checkLiveListing minC scanCap candidates
    res.scannedCount + res.unchecked.length = candidates.length := by
  simpa [verifyLiveListings] using
    verifyLiveListingsLoop_partitionCount checkLiveListing minC scanCap [] [] 0 candidates

private lemma verifyLiveListingsLoop_kept_le_scanned
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hle : verifiedRev.length + unverifiedRev.length ≤ scanned) :
    let res := verifyLiveListingsLoop checkLiveListing minC scanCap verifiedRev unverifiedRev scanned candidates
    res.verified.length + res.unverified.length ≤ res.scannedCount := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    simpa [verifyLiveListingsLoop] using hle
  | cons c rest ih =>
    dsimp only [verifyLiveListingsLoop]
    split
    · simpa using hle
    · cases checkLiveListing c with
      | live => exact ih (c :: verifiedRev) unverifiedRev (scanned + 1) (by simp; omega)
      | noListings => exact ih verifiedRev unverifiedRev (scanned + 1) (by omega)
      | lookupFailed => exact ih verifiedRev (c :: unverifiedRev) (scanned + 1) (by simp; omega)

theorem verifyLiveListings_remainingPoolNeverGrows
    (checkLiveListing : Candidate → LiveCheckStatus)
    (minC scanCap : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListings checkLiveListing minC scanCap candidates
    res.verified.length + res.unverified.length + res.unchecked.length ≤ candidates.length := by
  have hpart := verifyLiveListings_preservesExactPartition checkLiveListing minC scanCap candidates
  have hle := verifyLiveListingsLoop_kept_le_scanned checkLiveListing minC scanCap [] [] 0 candidates (Nat.zero_le _)
  dsimp [verifyLiveListings] at hpart hle ⊢
  omega

/-- Classifies a live-verification result into a search outcome using the verified count and remaining pool size. When fewer than the minimum verified candidates are found, the outcome is always too few even if unverified or unchecked candidates remain; otherwise the standard outcome bands apply to the remaining pool of verified, unverified, and unchecked candidates. -/
def classifyVerifiedOutcome (minC maxC : Nat) (result : LiveVerificationResult) : SearchOutcome :=
  if result.verified.length < minC then
    .tooFew
  else
    classifyOutcome minC maxC (result.verified.length + result.unverified.length + result.unchecked.length)

theorem classifyVerifiedOutcome_shortfallIsTooFew
    (minC maxC : Nat)
    (result : LiveVerificationResult)
    (hshort : result.verified.length < minC) :
    classifyVerifiedOutcome minC maxC result = SearchOutcome.tooFew := by
  simp [classifyVerifiedOutcome, hshort]

theorem classifyVerifiedOutcome_sufficientUsesRemainingPool
    (minC maxC : Nat)
    (result : LiveVerificationResult)
    (hsuff : result.verified.length ≥ minC) :
    classifyVerifiedOutcome minC maxC result =
      classifyOutcome minC maxC (result.verified.length + result.unverified.length + result.unchecked.length) := by
  have hnot : ¬ result.verified.length < minC := by omega
  simp [classifyVerifiedOutcome, hnot]

theorem classifyVerifiedOutcome_largeRemainingPoolIsTooMany
    (minC maxC : Nat)
    (result : LiveVerificationResult)
    (hbounds : minC ≤ maxC)
    (hsuff : result.verified.length ≥ minC)
    (hlarge : result.verified.length + result.unverified.length + result.unchecked.length > maxC) :
    classifyVerifiedOutcome minC maxC result = SearchOutcome.tooMany := by
  rw [classifyVerifiedOutcome_sufficientUsesRemainingPool minC maxC result hsuff]
  exact (classifyOutcome_partitionsAllCounts minC maxC _ hbounds).2.2.mpr hlarge

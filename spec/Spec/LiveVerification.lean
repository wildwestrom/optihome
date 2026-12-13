import Spec.Lemma
import Spec.Outcome

/-- Default maximum number of ranked candidates scanned in a background live-verification pass. -/
def liveScanCap : Nat := 50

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
  /-- Candidates whose live-listing lookup failed transiently and that remain in the pool without counting toward the verified target, in ranked order. -/
  unverified : List Candidate
  /-- Remaining candidates not checked because the scan reached the target verified count or the scan cap, in ranked order. -/
  unchecked : List Candidate
  /-- Total number of candidates checked against live listings during the scan, including transient lookup failures. -/
  scannedCount : Nat
  deriving BEq, DecidableEq, Repr

private def verifyLiveListingsLoop
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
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
    if verifiedRev.length ≥ targetVerified || scanned ≥ scanCap then
      { verified := verifiedRev.reverse
      , unverified := unverifiedRev.reverse
      , unchecked := c :: rest
      , scannedCount := scanned }
    else
      match checkLiveListing c with
      | .live =>
        verifyLiveListingsLoop checkLiveListing targetVerified scanCap (c :: verifiedRev) unverifiedRev (scanned + 1) rest
      | .noListings =>
        verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev (scanned + 1) rest
      | .lookupFailed =>
        verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev (c :: unverifiedRev) (scanned + 1) rest

/-- Scans ranked candidates against active live listings up to a scan cap, stopping early once the target number of confirmed live candidates (for example 10, distinct from the minimum threshold of 3) is found, dropping confirmed empty candidates, and keeping transient lookup failures as unverified while still counting them toward the scan cap. The function `checkLiveListing` is a stand-in for the shell's live-listing lookup; it applies `classifyLeaseTerm` (with `leaseMonths := none` and the shell's `hasShortTermKeyword` detector) and `classifyUnitScope` (with the shell's `hasPartialUnitKeyword` detector) so candidates whose only active live listings are `shortTerm` or `partialUnit` return `.noListings` when excluded. -/
def verifyLiveListings
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) : LiveVerificationResult :=
  verifyLiveListingsLoop checkLiveListing targetVerified scanCap [] [] 0 candidates

private lemma verifyLiveListingsLoop_scannedCount_le
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hscanned : scanned ≤ scanCap) :
    (verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev scanned candidates).scannedCount ≤ scanCap := by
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
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) :
    (verifyLiveListings checkLiveListing targetVerified scanCap candidates).scannedCount ≤ scanCap :=
  verifyLiveListingsLoop_scannedCount_le checkLiveListing targetVerified scanCap [] [] 0 candidates (Nat.zero_le _)

private lemma verifyLiveListingsLoop_verified_length_le
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hlen : verifiedRev.length ≤ targetVerified) :
    (verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev scanned candidates).verified.length ≤ targetVerified := by
  induction candidates generalizing verifiedRev unverifiedRev scanned with
  | nil =>
    simpa [verifyLiveListingsLoop] using hlen
  | cons c rest ih =>
    unfold verifyLiveListingsLoop
    split
    · simpa using hlen
    · rename_i hnot
      have hlt : verifiedRev.length < targetVerified := by
        simp only [Bool.or_eq_true, decide_eq_true_eq, not_or] at hnot
        omega
      cases checkLiveListing c with
      | live => exact ih (c :: verifiedRev) unverifiedRev (scanned + 1) (by simp; omega)
      | noListings => exact ih verifiedRev unverifiedRev (scanned + 1) hlen
      | lookupFailed => exact ih verifiedRev (c :: unverifiedRev) (scanned + 1) hlen

theorem verifyLiveListings_stopsAtTargetVerified
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) :
    (verifyLiveListings checkLiveListing targetVerified scanCap candidates).verified.length ≤ targetVerified :=
  verifyLiveListingsLoop_verified_length_le checkLiveListing targetVerified scanCap [] [] 0 candidates (Nat.zero_le _)

private lemma verifyLiveListingsLoop_everyVerifiedIsLive
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hacc : ∀ c ∈ verifiedRev, checkLiveListing c = LiveCheckStatus.live) :
    ∀ c ∈ (verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev scanned candidates).verified,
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
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) :
    ∀ c ∈ (verifyLiveListings checkLiveListing targetVerified scanCap candidates).verified,
      checkLiveListing c = LiveCheckStatus.live :=
  verifyLiveListingsLoop_everyVerifiedIsLive checkLiveListing targetVerified scanCap [] [] 0 candidates
    (fun _ h => nomatch h)

private lemma verifyLiveListingsLoop_everyUnverifiedFailedLookup
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hacc : ∀ c ∈ unverifiedRev, checkLiveListing c = LiveCheckStatus.lookupFailed) :
    ∀ c ∈ (verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev scanned candidates).unverified,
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
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) :
    ∀ c ∈ (verifyLiveListings checkLiveListing targetVerified scanCap candidates).unverified,
      checkLiveListing c = LiveCheckStatus.lookupFailed :=
  verifyLiveListingsLoop_everyUnverifiedFailedLookup checkLiveListing targetVerified scanCap [] [] 0 candidates
    (fun _ h => nomatch h)

private lemma verifyLiveListingsLoop_shortfallOnlyAtCapOrExhaustion
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hscanned : scanned ≤ scanCap) :
    let res := verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev scanned candidates
    res.verified.length < targetVerified → res.scannedCount = scanCap ∨ res.unchecked = [] := by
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
      rcases hstop with htarget | hcap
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
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListings checkLiveListing targetVerified scanCap candidates
    res.verified.length < targetVerified → res.scannedCount = scanCap ∨ res.unchecked = [] :=
  verifyLiveListingsLoop_shortfallOnlyAtCapOrExhaustion checkLiveListing targetVerified scanCap [] [] 0 candidates
    (Nat.zero_le _)

private lemma verifyLiveListingsLoop_partitionCount
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev scanned candidates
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
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListings checkLiveListing targetVerified scanCap candidates
    res.scannedCount + res.unchecked.length = candidates.length := by
  simpa [verifyLiveListings] using
    verifyLiveListingsLoop_partitionCount checkLiveListing targetVerified scanCap [] [] 0 candidates

private lemma verifyLiveListingsLoop_kept_le_scanned
    (checkLiveListing : Candidate → LiveCheckStatus)
    (targetVerified scanCap : Nat)
    (verifiedRev unverifiedRev : List Candidate)
    (scanned : Nat)
    (candidates : List Candidate)
    (hle : verifiedRev.length + unverifiedRev.length ≤ scanned) :
    let res := verifyLiveListingsLoop checkLiveListing targetVerified scanCap verifiedRev unverifiedRev scanned candidates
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
    (targetVerified scanCap : Nat)
    (candidates : List Candidate) :
    let res := verifyLiveListings checkLiveListing targetVerified scanCap candidates
    res.verified.length + res.unverified.length + res.unchecked.length ≤ candidates.length := by
  have hpart := verifyLiveListings_preservesExactPartition checkLiveListing targetVerified scanCap candidates
  have hle := verifyLiveListingsLoop_kept_le_scanned checkLiveListing targetVerified scanCap [] [] 0 candidates (Nat.zero_le _)
  dsimp [verifyLiveListings] at hpart hle ⊢
  omega

/-- Selects up to a display limit of ranked candidates to present from a live-verification snapshot. While a background scan is still running, only confirmed live candidates are streamed and unverified candidates are held back; once the scan completes, confirmed live candidates are prioritized in ranked order and unverified candidates backfill only if fewer than the display limit of live candidates were found. -/
def selectDisplayCandidates
    (displayLimit : Nat)
    (scanComplete : Bool)
    (result : LiveVerificationResult) : List Candidate :=
  if scanComplete then
    (result.verified ++ result.unverified).take displayLimit
  else
    result.verified.take displayLimit

theorem selectDisplayCandidates_length_le_displayLimit
    (displayLimit : Nat)
    (scanComplete : Bool)
    (result : LiveVerificationResult) :
    (selectDisplayCandidates displayLimit scanComplete result).length ≤ displayLimit := by
  cases scanComplete <;> simp [selectDisplayCandidates, List.length_take] <;> omega

theorem selectDisplayCandidates_whileScanning_onlyVerified
    (displayLimit : Nat)
    (result : LiveVerificationResult) :
    ∀ c ∈ selectDisplayCandidates displayLimit false result, c ∈ result.verified := by
  intro c hc
  simp only [selectDisplayCandidates, Bool.false_eq_true, ↓reduceIte] at hc
  exact List.mem_of_mem_take hc

theorem selectDisplayCandidates_whenCompleteWithEnoughVerified_onlyVerified
    (displayLimit : Nat)
    (result : LiveVerificationResult)
    (henough : result.verified.length ≥ displayLimit) :
    ∀ c ∈ selectDisplayCandidates displayLimit true result, c ∈ result.verified := by
  intro c hc
  simp only [selectDisplayCandidates, ↓reduceIte] at hc
  rw [List.take_append_of_le_length henough] at hc
  exact List.mem_of_mem_take hc

/-- Classifies a live-verification snapshot into a search outcome using the verified count, remaining pool size, and whether the scan has completed. Once the scan completes, fewer than the minimum verified candidates always classifies as too few even if unverified or unchecked candidates remain; while the scan is still in progress or once enough verified candidates are found, the standard outcome bands apply to the remaining pool so mid-scan snapshots do not prematurely trigger too few when enough candidates remain, while an already-sparse pool still classifies as too few immediately. -/
def classifyVerifiedOutcome
    (minC maxC : Nat)
    (scanComplete : Bool)
    (result : LiveVerificationResult) : SearchOutcome :=
  let remaining := result.verified.length + result.unverified.length + result.unchecked.length
  if scanComplete && result.verified.length < minC then
    .tooFew
  else
    classifyOutcome minC maxC remaining

theorem classifyVerifiedOutcome_completedShortfallIsTooFew
    (minC maxC : Nat)
    (result : LiveVerificationResult)
    (hshort : result.verified.length < minC) :
    classifyVerifiedOutcome minC maxC true result = SearchOutcome.tooFew := by
  simp [classifyVerifiedOutcome, hshort]

theorem classifyVerifiedOutcome_midScanNeverTooFewWhenPoolSufficient
    (minC maxC : Nat)
    (result : LiveVerificationResult)
    (hpool : result.verified.length + result.unverified.length + result.unchecked.length ≥ minC) :
    classifyVerifiedOutcome minC maxC false result ≠ SearchOutcome.tooFew := by
  unfold classifyVerifiedOutcome classifyOutcome
  have hnot : ¬ (result.verified.length + result.unverified.length + result.unchecked.length < minC) := by omega
  simp [hnot]
  split <;> decide

theorem classifyVerifiedOutcome_sufficientUsesRemainingPool
    (minC maxC : Nat)
    (scanComplete : Bool)
    (result : LiveVerificationResult)
    (hnotshort : scanComplete = false ∨ result.verified.length ≥ minC) :
    classifyVerifiedOutcome minC maxC scanComplete result =
      classifyOutcome minC maxC (result.verified.length + result.unverified.length + result.unchecked.length) := by
  unfold classifyVerifiedOutcome
  rcases hnotshort with rfl | hsuff
  · simp
  · have hnot : ¬ result.verified.length < minC := by omega
    simp [hnot]

theorem classifyVerifiedOutcome_largeRemainingPoolIsTooMany
    (minC maxC : Nat)
    (scanComplete : Bool)
    (result : LiveVerificationResult)
    (hbounds : minC ≤ maxC)
    (hnotshort : scanComplete = false ∨ result.verified.length ≥ minC)
    (hlarge : result.verified.length + result.unverified.length + result.unchecked.length > maxC) :
    classifyVerifiedOutcome minC maxC scanComplete result = SearchOutcome.tooMany := by
  rw [classifyVerifiedOutcome_sufficientUsesRemainingPool minC maxC scanComplete result hnotshort]
  exact (classifyOutcome_partitionsAllCounts minC maxC _ hbounds).2.2.mpr hlarge

/-- Folds a user-triggered on-demand live-listing check for a single candidate back into a live-verification result without consuming automated scan budget. Confirmed live candidates are ensured in verified and removed from unverified and unchecked; confirmed empty candidates are removed from all three pools; transient lookup failures keep or place the candidate in unverified unless it is already verified. -/
def applyOnDemandLiveCheck
    (candidate : Candidate)
    (status : LiveCheckStatus)
    (result : LiveVerificationResult) : LiveVerificationResult :=
  let remainingUnchecked := result.unchecked.filter (fun c => decide (c ≠ candidate))
  let remainingUnverified := result.unverified.filter (fun c => decide (c ≠ candidate))
  match status with
  | .live =>
    let verified :=
      if result.verified.any (fun c => decide (c = candidate)) then
        result.verified
      else
        result.verified ++ [candidate]
    { verified := verified
    , unverified := remainingUnverified
    , unchecked := remainingUnchecked
    , scannedCount := result.scannedCount }
  | .noListings =>
    { verified := result.verified.filter (fun c => decide (c ≠ candidate))
    , unverified := remainingUnverified
    , unchecked := remainingUnchecked
    , scannedCount := result.scannedCount }
  | .lookupFailed =>
    let unverified :=
      if result.verified.any (fun c => decide (c = candidate)) then
        remainingUnverified
      else if result.unverified.any (fun c => decide (c = candidate)) then
        result.unverified
      else
        result.unverified ++ [candidate]
    { verified := result.verified
    , unverified := unverified
    , unchecked := remainingUnchecked
    , scannedCount := result.scannedCount }

theorem applyOnDemandLiveCheck_preservesScannedCount
    (candidate : Candidate)
    (status : LiveCheckStatus)
    (result : LiveVerificationResult) :
    (applyOnDemandLiveCheck candidate status result).scannedCount = result.scannedCount := by
  cases status <;> rfl

theorem applyOnDemandLiveCheck_live_inVerified
    (candidate : Candidate)
    (result : LiveVerificationResult) :
    candidate ∈ (applyOnDemandLiveCheck candidate LiveCheckStatus.live result).verified := by
  unfold applyOnDemandLiveCheck
  dsimp only
  split
  · rename_i h
    rw [List.any_eq_true] at h
    rcases h with ⟨c, hc, heq⟩
    simp only [decide_eq_true_eq] at heq
    exact heq ▸ hc
  · simp

theorem applyOnDemandLiveCheck_noListings_removedEverywhere
    (candidate : Candidate)
    (result : LiveVerificationResult) :
    let res := applyOnDemandLiveCheck candidate LiveCheckStatus.noListings result
    candidate ∉ res.verified ∧ candidate ∉ res.unverified ∧ candidate ∉ res.unchecked := by
  unfold applyOnDemandLiveCheck
  dsimp only
  refine ⟨?_, ?_, ?_⟩ <;> simp

theorem applyOnDemandLiveCheck_lookupFailed_notInUnchecked
    (candidate : Candidate)
    (result : LiveVerificationResult) :
    candidate ∉ (applyOnDemandLiveCheck candidate LiveCheckStatus.lookupFailed result).unchecked := by
  unfold applyOnDemandLiveCheck
  dsimp only
  simp
